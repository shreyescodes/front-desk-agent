"""Whose name did they say, and how is it spelled?

Speech to text writes a name the way it sounds to it, and many names have no one spelling in English to begin with:
Gowda comes out as Gora, Hegde as Hegre, Lakshmi as Laxmi. So two names are compared by sound. Letters that ears mix up cost little, vowels cost less than consonants, and
whatever is left over is the distance. The costs are ordinary phonetics. The one number that was chosen from
measurements is SAME: evals/names.py shows what it finds and what it mixes up.
"""

import re
import unicodedata
from collections.abc import Sequence
from functools import cache

from core.clinic import Patient

SAME = 0.72  # how alike both the first and the last name have to sound
CLEARLY = 0.08  # and by how much one patient has to be ahead of the next

# One sound, many spellings. In this order: "ksh" before "sh", "sh" before a lone "h".
SPELLINGS = [
    (r"cksh|ksh|x", "ks"), (r"tch|chh|ch", "c"), (r"sh|sch", "S"), (r"ph", "f"), (r"ck|qu|q", "k"),
    (r"([bdgjkt])h", r"\1"), (r"w", "v"), (r"aa+", "a"), (r"ee+|ea|ii+|ie", "i"), (r"oo+|uu+", "u"),
    (r"a[iy]|e[iy]", "e"), (r"au|ou|o[vh](?![aeiou])|av(?![aeiou])", "o"), (r"y$", "i"), (r"(.)\1+", r"\1"),
    (r"r(?![aeiou])", "R"),  # Baker, Carter: much of the world does not say that one
]  # fmt: skip
VOWELS = "aeiou"
# Pairs that ears mix up, and what taking one for the other costs. Anything else costs 1.
MIXED_UP = {
    frozenset(pair): cost
    for cost, pairs in {
        0.1: "yi sz vu rR",
        0.2: "sS Sc jz vo",
        0.35: "td dr bv pf pb fv kg nm lr jc sc jg tr dl Rd Rl Rt",
    }.items()
    for pair in pairs.split()
}


@cache
def sound(name: str) -> str:
    """The same for "Laxmi" and "Lakshmi". A c is a k, unless it is part of "ch" or stands before an e or an i."""
    text = re.sub(r"c(?=[eiy])", "s", re.sub(r"c(?![hkeiy])", "k", _bare(name)))
    for ways, one in SPELLINGS:
        text = re.sub(ways, one, text)
    return text


def alike(one: str, other: str) -> float:
    """1.0 for the same sounds in the same order, 0.0 for nothing in common."""
    a, b = sound(one), sound(other)
    if not a or not b:
        return 0.0
    row = [0.0]
    for y in b:
        row.append(row[-1] + _alone(y))
    for x in a:
        above, row = row, [row[0] + _alone(x)]
        for j, y in enumerate(b, 1):
            row.append(min(above[j - 1] + _swap(x, y), above[j] + _alone(x), row[j - 1] + _alone(y)))
    return max(0.0, 1 - row[-1] / max(sum(map(_alone, text.lower())) for text in (a, b)))


def _alone(x: str) -> float:
    """What it costs to hear a sound that is not there, or to miss one that is."""
    return 0.4 if x in VOWELS else 0.3 if x in "hyR" else 0.9


def _swap(x: str, y: str) -> float:
    if x == y:
        return 0.0
    if x in VOWELS and y in VOWELS:
        return 0.2
    return MIXED_UP.get(frozenset(x + y), 1.0)


def heard(words: str, name: str) -> float:
    """How well the name fits the best place in what they said. A name may come out as two or three words."""
    return max((alike("".join(run), name) for run in _runs(words)), default=0.0)


def name_words(words: str, name: str) -> set[str]:
    """The words that were an attempt at this name."""
    parts = _runs(name)
    fits = [run for run in _runs(words) if any(alike("".join(run), "".join(part)) >= SAME for part in parts)]
    return {word.lower() for run in fits for word in run}


def _runs(words: str) -> list[list[str]]:
    said = re.findall(r"[^\W\d_]+", words)  # "Shreya's" is "Shreya", "s", and the two of them together
    return [said[i:j] for i in range(len(said)) for j in range(i + 1, min(len(said), i + 4) + 1)]


def whose(words: str, patients: Sequence[Patient]) -> Patient | None:
    """Which of these patients is it? Nobody, if it could be two of them: twins share a birthday."""
    letters, fits = spelled(words), list[tuple[float, Patient]]()
    for patient in patients:
        in_two = [part for run in letters for part in cut(run, [patient.first_name, patient.last_name])]
        said = " ".join([words, *letters, *in_two])
        first, last = heard(said, patient.first_name), heard(said, patient.last_name)
        if min(first, last) >= SAME:
            fits.append((first + last, patient))
    fits.sort(key=lambda fit: -fit[0])
    if not fits or len(fits) > 1 and fits[0][0] - fits[1][0] < CLEARLY:
        return None
    return fits[0][1]


def may_be_the_same(one: str, other: str) -> bool:
    """Two names with the same birth date. A twin is a yes too: better one call back than the same person twice."""
    return alike(one.split()[-1], other.split()[-1]) >= SAME or alike(one, other) >= SAME


# --- Spelled out --------------------------------------------------------------------------------

# How speech to text writes a letter that it took for a word. These only count among real single letters.
LETTERS = {
    word: letter
    for letter, words in {
        "a": "ay eh", "b": "be bee", "c": "see sea cee", "d": "dee", "f": "ef eff", "g": "gee", "h": "aitch haitch",
        "i": "eye aye", "j": "jay", "k": "kay", "l": "el ell", "m": "em", "n": "en", "o": "oh", "p": "pea pee",
        "q": "cue queue", "r": "are ar arr arg", "s": "ess", "t": "tea tee", "u": "you", "v": "vee we", "x": "ex",
        "y": "why", "z": "zed zee",
    }.items()
    for word in words.split()
}  # fmt: skip
AS_IN = re.compile(r"(?<![a-z'])([a-z])[\s,.-]+(?:for|as in|is for|like|from)[\s,.-]+(?!double)[a-z]+", re.I)
BETWEEN = {"uh", "um", "and", "then", "er", "dash", "hyphen", "comma"}
SPACE = {"space", "gap"}
CORRECTION = re.compile(r"\bi\s+(?=said\b|told\b|mean\b|meant\b|repeat\b|spelled\b|spelt\b)", re.I)


def single_letter(words: str) -> bool:
    """A fragment during spelling, not enough on its own to make a name."""
    token = words.strip(" .,!?:-").lower()
    return bool(re.fullmatch("[a-z]", token)) or token in LETTERS


def missed_double(name: str, letters: str) -> bool:
    """The last of a doubled pair was lost or heard as a different letter."""
    expected = _bare(name)
    if len(expected) < 3 or expected[-1] != expected[-2] or letters.endswith(expected[-2:]):
        return False
    # The spoken name can differ by a silent letter. Compare the stems by sound,
    # but require the first of the pair explicitly before asking about the second.
    stem = letters if letters.endswith(expected[-1]) else letters[:-1]
    return (
        stem.endswith(expected[-1])
        and not stem.endswith(expected[-2:])
        and sound(stem) == sound(expected[:-1])
    )


def confirms_double(name: str, words: str) -> bool:
    """Only a reply about the doubled ending we just asked them to clarify."""
    match = re.fullmatch(r"double[ -]+([a-z]+)", words.strip(" .,!").lower())
    if not match:
        return False
    letter = LETTERS.get(match[1], match[1])
    return len(letter) == 1 and _bare(name).endswith(letter * 2)


def spelled(words: str) -> list[str]:
    """Each stretch of letters they said one by one: "S-H-R-E-Y-A-S", "g for goa, o, w, d, a", "double e".

    Speech to text may run them together in capitals. "Space" starts a new word in the same stretch."""
    text = AS_IN.sub(r"\1 ", words.replace("\u2019", "'"))
    # In "A N I, I said" the first I is a letter and the second is a pronoun.
    text = CORRECTION.sub("", text)
    text = re.sub(r"\bdouble[\s-]+(?:u|you)\b", "w", text, flags=re.I)
    runs, run, sure = list[str](), "", 0
    times = 1
    for word in [*re.findall(r"[^\W\d_](?:[^\W\d_]|')*", text), ""]:
        low = word.lower()
        capitals = len(word) > 1 and word.isupper() and low not in ("ok", "am", "pm")
        letters = low if len(low) == 1 or capitals else LETTERS.get(low, "")
        if letters:
            run += letters[0] * (times - 1) + letters
            sure += len(low) == 1 or 2 * capitals
            times = 1
        elif low == "double" and word:
            times = 2
        elif low in SPACE and run:
            run += " "
        elif low not in BETWEEN or not word:
            if sure >= 2:
                runs.append(run.strip())
            run, sure, times = "", 0, 1
    return runs


def cut(letters: str, parts: list[str]) -> list[str]:
    """A name spelled in one go, cut where the name that we heard is cut."""
    if len(parts) < 2 or len(letters) < len(parts):
        return [letters]
    rest = "".join(parts[1:])
    at = max(range(1, len(letters)), key=lambda i: alike(letters[:i], parts[0]) + alike(letters[i:], rest))
    return [letters[:at], *cut(letters[at:], parts[1:])]


def spelled_in(turns: Sequence[str]) -> list[str]:
    """The letters of several turns. "V E N" and "K A T E S H" are two halves. "L O P E Z" and "L O B E Z" are the same
    name twice, and the last one counts."""
    runs = list[str]()
    # A pause can leave one letter on either side of a turn boundary. Join only those
    # fragments, so a complete spelling said twice still replaces the first attempt.
    groups: list[str] = []
    for turn in turns:
        if groups and (single_letter(turn) or single_letter(groups[-1])):
            groups[-1] += " " + turn
        else:
            groups.append(turn)
    for run in (run for turn in groups for run in spelled(turn)):
        if runs and alike(run, runs[-1]) >= SAME:
            runs[-1] = run
        elif alike(run, "".join(runs)) >= SAME:
            runs = [run]
        else:
            runs.append(run)
    return runs


def spelled_names(
    turns: Sequence[str], heard_as: tuple[str, str], asked: str = "", so_far: str = "", insist: bool = False
) -> dict[str, str]:
    """What they spelled, by the name it belongs to: {"first": "Shreyas"}. It has to sound like the name that we heard.

    asked: which one we asked for. Nothing, if they are putting us right: then it is the name it is closest to.
    so_far: the letters of the first name, when we have gone on to the last. People stop for breath halfway.
    insist: we have asked twice, so the letters are right, and it is the name that we misheard."""
    runs, by_name = spelled_in(turns), dict(zip(("first", "last"), heard_as, strict=True))
    if not runs:
        return {}
    first, *rest = cut("".join(runs).replace(" ", ""), list(heard_as))
    if rest and alike(first, heard_as[0]) >= SAME and alike(rest[0], heard_as[1]) >= SAME:
        return {"first": written(first, heard_as[0]), "last": written(rest[0], heard_as[1])}
    run = "".join(runs)
    closest = max(by_name, key=lambda half: (alike(run, by_name[half]), half == asked))
    whole = {
        half: (" " if " " in name else "").join(runs) for half, name in by_name.items()
    }  # a breath is no space
    # The phonetic comparison collapses doubled letters. Wait for a possible final
    # letter before moving on. A fresh spelling after the retry may override it.
    if asked and not insist and missed_double(by_name[asked], run):
        return {}
    if alike(run, by_name[closest]) >= SAME or not asked:
        return {closest: written(whole[closest], by_name[closest])}
    if so_far and alike(so_far + run, heard_as[0]) > max(SAME, alike(so_far, heard_as[0])):
        return {"first": written(so_far + run, heard_as[0])}
    return {asked: written(whole[asked], by_name[asked])} if insist else {}


def written(letters: str, name: str) -> str:
    """The letters, with the capitals, spaces and apostrophes of the name that we heard: O'Brien, Subramanian Iyer."""
    if _bare(letters) == _bare(name) and A_NAME.fullmatch(name):
        return name.title() if name.islower() else name
    parts, words = letters.split(), name.split()
    if (
        len(parts) == 1 and len(words) > 1
    ):  # "Subramanian Iyer" in one go. Only if each piece is one of its words
        pieces = cut(letters, words)
        if len(pieces) == len(words) and all(alike(p, w) >= SAME for p, w in zip(pieces, words, strict=True)):
            parts = pieces
    return " ".join(part.capitalize() for part in parts)


# What may be kept of the model's way to write it: O'Brien, Smith-Jones, R J. Not "S-m-i-t-h".
A_NAME = re.compile(r"[^\W\d_]+(?:['\u2019-][^\W\d_]{2,}| [^\W\d_]+)*")


def _bare(name: str) -> str:
    return re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", name.lower()))
