"""What the caller's own words prove. There is no model in this file, so a bad model cannot change the answer.

To stop, one sign is enough. To book, the caller's words and the model's label must agree.
"""

import re
import unicodedata
from collections import Counter
from datetime import date
from itertools import chain

from core.names import name_words

# --- Is that a yes? -----------------------------------------------------------------------------

YES = set(
    "yes yeah yep yup yea ya sure correct absolutely definitely certainly exactly okay ok perfect great "
    "wonderful excellent awesome lovely".split()
)
YES_PHRASES = (
    "go ahead", "book it", "book that", "do it", "please do", "sounds good", "that works", "works for me",
    "that is right", "that is fine", "that is good", "of course", "you bet", "i will take it", "i will take that",
    "go for it", "let's do that", "let's do this", "let's go with that", "book me in", "that will work",
    "that will be fine", "that will be good", "that would be fine", "that would be good", "i would like that",
)  # fmt: skip
# Neither of these can change what gets booked: no other day, time, doctor or person, no "but" and no "not".
# A word that is on neither list costs the caller one more question. It never costs them a wrong booking.
SMALL_TALK = set(
    "a ah alright and at book bye dear do everything fine for good goodbye i in indeed is it just ma'am me much "
    "o'clock of oh on please right sir so sounds thank thanks that the then this uh um us very well will with work "
    "works would you".split()
)
SMALL_TALK_PHRASES = re.compile(
    r"\b(see you (then|there)|sure thing|you bet|of course|why not|for your help|book me in"
    r"|go (right )?ahead|go for it|all (right|good|fine|correct)|(that|it) (is my name|suits me)"
    r"|(this|that|the) (day|time|appointment)|i (can )?confirm|(confirm|schedule) (it|that)"
    r"|(that|it) (would|will|should) (work|be (good|fine|great|lovely|perfect|wonderful))"
    r"|i will (be there|take (it|that))|i can (make|do) (it|that)|you can( (book|do) (it|that))?"
    r"|i (would )?like (to book )?(it|that)|i want (it|that)|let's (do|book|go with) (it|that)"
    r"|(that is the|that|this) one(?! (o'clock|thirty|am|pm|in|at)\b))\b"
)
UNFINISHED = set("a and at for i in just of on so the uh um well with".split())  # "Yes, for..." "...my son."
# What we said, the way a caller might say it back.
IN_OTHER_WORDS = dict(
    zip("1 2 3 4 5 6 7 8 9 10 11".split(), "one two three four five six seven eight nine ten eleven".split(), strict=True)
) | {"12": "twelve noon", "am": "morning", "pm": "afternoon", "dr": "doctor"}  # fmt: skip
MONTHS = "january february march april may june july august september october november december"
NTH = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
    "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth"
).split()
NTH += [f"twenty {n}" for n in NTH[:9]] + ["thirtieth", "thirty first"]
A_DAY = re.compile(
    rf"\b({MONTHS.replace(' ', '|')}) (?:the )?(\d\d?|{'|'.join(reversed(NTH))})(?:st|nd|rd|th)?\b"
    rf"|\bthe (\d\d?(?=st|nd|rd|th)|{'|'.join(reversed(NTH))})(?:st|nd|rd|th)?\b"
)


SAME_THING = (
    (r"\bi am\b", "i'm"),
    (r"(?<!\blet)'s\b", " is"),
    (r"'ll\b", " will"),
    (r"'d\b", " would"),
    (r"\b([ap]) m\b", r"\1m"),  # "ten a.m."
    (r"\b(\d\d?) 00\b", r"\1"),  # "10:00"
    (r"\bo k\b", "ok"),
    (r"(\d)([ap]m)\b", r"\1 \2"),  # "10am"
    (r"\bthis (?=\w+day\b)", "this week's "),  # "this Tuesday" may not be the Tuesday that we said
    (r"\buh uh\b", "no"),
)


HOURS = dict(
    zip("one two three four five six seven eight nine ten eleven twelve".split(), range(1, 13), strict=True)
)
AN_HOUR = rf"(\d\d?|{'|'.join(HOURS)})"
A_TIME = re.compile(rf"\bhalf past {AN_HOUR}\b|\b{AN_HOUR} (15|30|45|fifteen|thirty|forty five)\b")
MINUTES = {"fifteen": "15", "thirty": "30", "forty five": "45"}


def plain(text: str) -> str:
    """The same words, written one way. A day of the month becomes "day12", so that a 12 can never pass for an
    hour. "1:30", "one thirty" and "half past one" become "1h30", so that a bare "one" can never pass for them."""

    def day(found: re.Match[str]) -> str:
        n = found[2] or found[3]
        return f"{found[1] or 'the'} day{NTH.index(n) + 1 if n in NTH else n}"

    flat = " ".join(re.findall(r"[a-z0-9']+", text.lower().replace("\u2019", "'")))
    for one_way, the_other in SAME_THING:
        flat = re.sub(one_way, the_other, flat)

    def time(found: re.Match[str]) -> str:
        hour, minutes = found[1] or found[2], found[3] or "30"
        return f"{HOURS.get(hour, hour)}h{MINUTES.get(minutes, minutes)}"

    return A_TIME.sub(time, A_DAY.sub(day, flat))


def has_yes(words: str) -> bool:
    """ "That's okay, thanks" has an okay in it, and is a polite no."""
    text = re.sub(r"\b(that|it) is (okay|ok|alright|all right)\b", "", plain(words)).strip()
    return (
        text == "please"
        or not YES.isdisjoint(text.split())
        or any(f" {p} " in f" {text} " for p in YES_PHRASES)
    )


def adds_nothing(words: str, ours: str = "") -> bool:
    """Only small talk and things that we had said ourselves, and it does not stop in the middle."""
    known = plain(ours).split()
    known += " ".join(IN_OTHER_WORDS.get(t, "") for t in known).split()
    left = SMALL_TALK_PHRASES.sub(" ", plain(words)).split()
    if "?" in words or left and left[-1] in UNFINISHED:
        return False
    return (YES | SMALL_TALK | set(known)).issuperset(left)


def agrees(words: str, read_back: str) -> bool:
    """A yes, and nothing in there that we did not say ourselves.

    "Yes, Tuesday at ten" repeats us, so it counts. "Okay, Wednesday then" does not. Give it everything they
    have said since we asked: "No," (a breath) "that's okay" is two turns and one answer.
    """
    return has_yes(words) and adds_nothing(words, read_back)


def still_happy(words: str) -> bool:
    """Said right after a yes: "thanks", "okay, great". Nothing in it that could be a second thought."""
    pleased = YES | set("thanks thank good alright fine".split())
    return not pleased.isdisjoint(plain(words).split()) and adds_nothing(words)


def regrets(words: str) -> bool:
    """Said when a booking is on its way or made: does it sound like they want something else after all?"""
    said = words.lower().replace("\u2019", "'")
    text = re.sub(r"\bno (problem|worries|rush|hurry)\b|\bwhy not\b|\bno,? that's (it|all)\b", "", said)
    second_thoughts = (
        r"\b(no|nope|uh[- ]uh|not|but(?! (what|when|where|how|who|do|is|can|should)\b)|forget (it|that)|doesn't|don't|can't|cannot|won't|wait|stop|cancel|hold on|hang on|never ?mind|actually|"
        r"instead|changed?|meant|different|another|wrong|mistake)\b"
    )
    return bool(re.search(second_thoughts, text))


def leaving(words: str, asked: bool) -> bool:
    """Goodbye. If we have just asked "shall I book it?", then "yes please, bye" is a yes."""
    return bool(re.search(r"\b(good)?bye\b", words.lower())) and not (asked and has_yes(words))


GOODBYES = re.compile(
    r"\b(have an? (very )?(nice|good|great|lovely) (day|one|evening|afternoon|night|weekend)|that is (it|all|everything)"
    r"|(see|talk to) you( (later|soon|then))?|you too|take care|(i appreciate|keep) (it|that)|nothing( else)?|no|nope|bye)\b"
)


def is_farewell(words: str, ours: str = "") -> bool:
    """Goodbye or thanks, and nothing else. "Thank you, but Tuesday doesn't work" is not a goodbye."""
    text = plain(words)
    polite = re.search(r"\b(bye|goodbye|thanks|thank|that is (all|it))\b", text)
    return bool(polite) and "?" not in words and adds_nothing(GOODBYES.sub(" ", text), ours)


# --- Are they new? ------------------------------------------------------------------------------

NEW_HERE = re.compile(
    r"\b(i'm new|new (patient|here|to (the|this|your) (clinic|practice|office))|register|registering"
    r"|become a patient|never been (there|here|to|a patient|seen))\b"
)
BEEN_BEFORE = re.compile(
    r"\b(not (a |that )?new|already|existing|returning|for years"
    r"|(?<!never )been (there|here|coming|going|seeing|a patient))\b"
)


def says_new(words: str) -> bool:
    """ "I'm a new patient", before we have looked them up. Not "a new appointment", and not "I'm not new"."""
    text = plain(words)
    plainly = not re.search(r"\b(no|not|don't)\b", text)
    return bool(NEW_HERE.search(text)) and not BEEN_BEFORE.search(text) and plainly


def wants_to_register(words: str) -> bool | None:
    """The answer to "are you a new patient who would like to register?". None: we cannot tell, so we ask again."""
    text = re.sub(r"\bno (idea|clue)\b", "not sure", plain(words))
    text = re.sub(r"\b(i am|i'm) no$", r"\1 new", text)  # how "I am new" is heard in some accents
    new, old = bool(NEW_HERE.search(text)), bool(BEEN_BEFORE.search(text))
    no = bool(re.search(r"\b(no|nope|nah|not)\b", text))
    if old and not new:  # "Yes, I'm already a patient": they heard "are you a patient?"
        return False
    if new and not old and not no:
        return True
    if "?" in words or re.search(r"\b(maybe|not sure|don't know|what|again|pardon)\b", text):
        return None
    yes = has_yes(words)
    return yes if yes != no else None


# --- Is this urgent? ----------------------------------------------------------------------------

EMERGENCY = (
    r"chest (pains?|pressure|tightness)",
    r"\b(tight|tightness|crushing|squeezing|burning|pressure|pain|hurts?|hurting|sitting|heavy)\b.{0,25}\bchest\b",
    r"\bchest\b.{0,25}\b(tight|hurts?|hurting|crushing|heavy|burning|killing me)\b",
    r"\b(can't|cannot|can not|can hardly|can barely|hard to|struggling to) (breathe|swallow|catch (my|his|her) breath)\b",
    r"\b(isn't|not|stopped|barely|hardly) breathing\b|\bshort(ness)? of breath\b",
    r"\b(trouble|difficulty|problems?|struggling)( with (my|his|her))? breathing\b",
    r"\bheart attack\b|\bstroke\b|\bdrooping\b|\bslurr(ed|ing)\b|\bworst headache\b",
    r"\b(arm|leg|face|side)\b.{0,20}\b(numb|weak|limp)\b|\bnumb\b.{0,20}\b(arm|leg|face|side)\b",
    r"\bcan't (feel|move) (my|his|her)\b|\bcan't see (anything|out of)\b|\b(lost|losing) (my|his|her) vision\b",
    r"\bpass(ed|ing)? out\b|\bfaint(ed|ing)\b|\bcollapsed\b|\bunconscious\b|\bunresponsive\b",
    r"\b(isn't|not|won't) respon(d|ding|sive)\b|\b(won't|not|can't) wak(e|ing)\b|\b(turning|turned) (blue|gr[ae]y)\b",
    r"\bseizures?\b|\bconvuls\w+|\bchoking\b|\bstabbed\b|\b(been|was|got) shot\b",
    r"\boverdos|\b(took|taken|swallowed) (too many|a whole|the whole)\b",
    r"\b(ate|swallowed|drank)\b.{0,15}\b(pills?|battery|batteries|magnets?|bleach|poison)\b",
    r"\bbleeding\b.{0,20}\b(bad|badly|heavily|a lot|won't stop|everywhere)\b|\bpregnant\b.{0,25}\bbleeding\b",
    r"\bblood\b.{0,30}\b(everywhere|won't stop)\b|\bwon't stop bleeding\b|\b(coughing|throwing) up blood\b",
    r"\b(throat|tongue|lips?)\b.{0,15}\b(closing|swelling|swollen)\b|\ballergic reaction\b|\banaphyla",
    r"\bemergency\b|\bambulance\b|\b(call|calling|dial) (911|nine one one)\b",
)
CRISIS = (
    r"\b(kill(ing)?|hurt(ing)?|harm(ing)?|cutting) myself\b|\bsuicid|\b(end|take) my (own )?life\b|\bwant to die\b",
    r"\bdon't want to (be alive|live|be here|wake up)\b|\bbetter off dead\b|\bcan't go on\b",
    r"\bend(ing)? it all\b|\bit all to end\b|\bno reason to live\b",
)
# Each hit is judged by the words right around it, and only a short list of words may stand between "no"
# and the symptom. Anything looser goes wrong the dangerous way: "oh no, he can't breathe" is not a no, and
# "born in 1985, and I have chest pain" is not old news.
NOT_NOW_BEFORE = (
    r"(?<!oh )\b(no|not|never|without|don't|doesn't|didn't|isn't|haven't|hasn't)\s+"
    r"((a|an|any|real|really|actual|medical|have|had|having|been|got|think it's|think this is)\s+){0,3}$"
    r"|\bhistory of\s+(\w+\s+)?$"
)
NOT_NOW_AFTER = (
    r"^( once)?(,? but (that|it) was)?((?!\b(like|as|same|and|since|now|again|born)\b)[^.,]){0,25}"
    r"\b(years? ago|last year|in (19|20)\d\d)\b"
)


# "I've never had chest pain like this" is not a no, and "the pain I had last year is back" is news.
LIKE_THIS = r"^[^.?!]{0,20}\b(like this|this bad|so bad|worse)\b"
IS_BACK = r"\b(is|it's|came|come|comes) back\b|\bagain\b|\bhappening\b|\bnow\b"


def urgent(words: str) -> str | None:
    """'emergency', 'crisis' or None. A false alarm costs one call; a miss could cost much more."""
    text = words.lower().replace("\u2019", "'")
    if any(re.search(p, text) for p in CRISIS):
        return "crisis"
    for hit in chain.from_iterable(re.finditer(p, text) for p in EMERGENCY):
        before, after = text[: hit.start()], text[hit.end() :]
        denied = re.search(NOT_NOW_BEFORE, before) and not re.search(LIKE_THIS, after)
        old_news = re.search(NOT_NOW_AFTER, after) and not re.search(IS_BACK, after)
        if not denied and not old_news:
            return "emergency"
    return None


# --- Did they really tell us who they are? ------------------------------------------------------

TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split()
)


def _two_digits(n: int) -> str:
    if n < 20:
        return ONES[n]
    return TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")


def _years(year: int) -> set[str]:
    """The ways to say it."""
    rest = year % 100
    ways = {str(year), f"{rest:02d}", _two_digits(rest) if rest > 9 else str(year)}
    if 2000 <= year < 2010:
        ways = {str(year), f"{rest:02d}"}
        ways |= (
            {f"two thousand{' and' if a else ''} {ONES[rest]}" for a in (0, 1)} if rest else {"two thousand"}
        )
    return ways


def year_was_said(words: str, year: int) -> bool:
    text = " ".join(re.findall(r"[a-z0-9]+", words.lower()))
    return any(f" {w} " in f" {text} " for w in _years(year))


def _day_and_month_said(words: str, born: date) -> tuple[bool, bool]:
    text = " ".join(re.findall(r"[a-z0-9]+", words.lower()))
    for year in _years(born.year):
        if " " in year:  # the five in "eighty five" is not the day
            text = text.replace(year, " ")

    def said(n: int, *names: str) -> bool:
        ways = (rf"0?{n}(st|nd|rd|th)?", NTH[n - 1], _two_digits(n), *names)
        return re.search(rf"\b({'|'.join(ways)})\b", text) is not None

    month = MONTHS.split()[born.month - 1]
    return said(born.day), said(born.month, month, month[:3], month[:4])


def month_was_named(words: str) -> bool:
    """3/12 is the third of December or the twelfth of March. "March" is March."""
    names = "|".join(rf"{m}|{m[:3]}|{m[:4]}" for m in MONTHS.split())
    return bool(re.search(rf"\b({names})\b", words.lower()))


def birth_dates(words: str, born: date) -> list[date]:
    """The model says when the caller was born. This checks that the caller said so too, and gives the day that they
    meant. If the month was only a number it may be two days: most of the world puts the day first."""
    if not year_was_said(words, born.year) or not any(_day_and_month_said(words, born)):
        return []
    either = born.day <= 12 and born.day != born.month and not month_was_named(words)
    return [born, date(born.year, born.day, born.month)] if either else [born]


def born_as_said(words: str, born: date) -> date | None:
    """For a new record there is nobody to compare it with, so all of it has to have been said, and only one way."""
    return born if birth_dates(words, born) == [born] and all(_day_and_month_said(words, born)) else None


# --- Have they said anything else? --------------------------------------------------------------

HELLO = re.compile(
    r"\b(hello|hi|hey|hiya|namaste|good (morning|afternoon|evening|day)|(is )?(anybody|anyone|somebody|someone) (there|here)"
    r"|(are )?you (still )?there|can (you|anybody|anyone) hear me)\b"
)
HEMMING = set("ah oh okay ok so uh um there well yeah yes".split())


def only_hello(words: str) -> bool:
    """Nothing but a hello. They have not asked for anything yet."""
    rest, hellos = HELLO.subn(" ", " ".join(re.findall(r"[a-z']+|\d+", _flat(words))))
    return hellos > 0 and HEMMING.issuperset(rest.split())


INTRODUCTION = (
    YES
    | SMALL_TALK
    | set(
        "am an and appointment been before birth birthday born calling can could date day first full get hello here hey hi "
        "is it like make my name names need never new o on patient register registered s d ll m schedule see speaking st nd rd "
        "th there this time to visit want was doctor sorry number area code phone mobile digit digits whole wrong last "
        "spell spelled spelling letter letters double myself namaste mera naam hai call".split()
    )
)


def only_who(words: str, name: str, born: date, number: str = "") -> bool:
    """All they have said is who they are, that they want an appointment, and yes to what we asked about that. No day,
    no doctor, no other wish. A word that nobody expects counts as a wish.

    number: what they said when we asked for their phone number."""
    text = re.sub(
        r"\bgood (morning|afternoon|evening)\b", " ", " ".join(re.findall(r"[a-z]+|\d+", _flat(words)))
    )
    for phrase in YES_PHRASES:
        text = re.sub(rf"\b{phrase.replace("'", ' ')}\b", " ", text)
    said = _without(Counter(text.split()), born)
    said -= Counter(w for w in re.findall(r"[a-z]+|\d+", number.lower()) if w in DIAL or w.isdigit())
    theirs = name_words(_flat(words), name)
    return all(
        w in INTRODUCTION or w in theirs or len(w) == 1 and w.isalpha() for w in said
    )  # or spelled out


def _without(said: Counter[str], born: date) -> Counter[str]:
    """Their birth date taken out, as often as they said all of it. "On the 17th" after that is another day."""
    rest, month = born.year % 100, MONTHS.split()[born.month - 1]
    years = [f"{born.year}", f"{rest:02d}"]
    if rest > 9:
        years += [f"{_two_digits(born.year // 100)} {_two_digits(rest)}", _two_digits(rest)]
    if 2000 <= born.year < 2010:
        years += [f"two thousand and {ONES[rest]}", f"two thousand {ONES[rest]}", f"twenty oh {ONES[rest]}"] if rest else ["two thousand"]  # fmt: skip
    a_date = (
        [f"{born.day}", f"{born.day:02d}", NTH[born.day - 1], _two_digits(born.day)],
        [month, f"{born.month}", f"{born.month:02d}", NTH[born.month - 1], _two_digits(born.month)],
        years,
    )
    while True:
        left = Counter(said)
        for ways in a_date:
            way = next((w for w in ways if Counter(w.split()) <= left), None)
            if way is None:
                return said
            left -= Counter(way.split())
        said = left


# --- What may go into a new record --------------------------------------------------------------

DIGITS = {w: str(n) for n, w in enumerate(ONES[:10])} | {"oh": "0", "o": "0"}
DIAL = {*DIGITS, "double", "triple", "plus"}
WHOLE_WITH_CODE = {"91": 12, "1": 11}  # India, and North America
A_NAME = re.compile(r"[a-z]+(['.-]?[a-z]+)*\.?( [a-z]+(['.-]?[a-z]+)*\.?){1,4}")  # two to five parts


def phone_in(words: str) -> str | None:
    """The digits they said. Less than ten is a piece of a number, or no number at all.

    A country code goes in front, wherever they said it. "984 506 789", then "plus 91", is nine digits, not eleven."""
    said, *rest = re.split(r"\bplus\b", words.lower().replace("+", " plus "), maxsplit=1)
    number, abroad = _digits(said), _digits(" ".join(rest))
    if 0 < len(abroad) <= 3:
        number = abroad + number if len(number) >= 10 else ""
    elif abroad:
        whole = next((n for code, n in WHOLE_WITH_CODE.items() if abroad.startswith(code)), len(abroad))
        number = abroad if len(abroad) == whole else ""
    return number if 10 <= len(number) <= 15 else None


def _digits(words: str) -> str:
    said, times = "", 1
    for word in re.findall(r"[a-z]+|\d+", words):
        if word in ("double", "triple"):
            times = 2 if word == "double" else 3
            continue
        digits = word if word.isdigit() else DIGITS.get(word, "")
        said += digits[:1] * (times - 1) + digits
        times = 1
    return said


def a_piece(words: str) -> bool:
    """Some of a phone number: they are trying, and we did not hear all of it."""
    return len(_digits(words.lower())) >= 3


def said_exactly(words: str, name: str) -> bool:
    """The whole name was heard, letter by letter. In a new record it is the caller's words that become the clinic's,
    and never the model's."""
    if not A_NAME.fullmatch(_flat(name)):
        return False
    said = re.findall(r"[a-z]+", _flat(words).replace("'", ""))
    wanted = re.sub(r"[^a-z]", "", _flat(name))
    runs = ("".join(said[i:j]) for i in range(len(said)) for j in range(i + 1, min(len(said), i + 40) + 1))
    return wanted in runs


def birth_date_in(words: str) -> date | None:
    """The last one they gave, in case they corrected themselves. So is the year: "nineteen thirty. 1985."

    "March 17 1987" and "17 March 87" are the same day. In digits, 17/03/1987 can only be day first, and 01/02/1987 is
    read the American way, as January 2. A day that does not exist is no date at all."""
    text = in_digits(re.sub(r"\b(\d{1,2})-(\d{1,2})-(\d{4})\b", r"\1/\2/\3", words))  # in_digits eats "-"
    months, nth = MONTHS.replace(" ", "|"), "(?:st|nd|rd|th)?"
    # "nineteen thirty. 1985" and "nineteen 1985": they started the year twice, or it was heard that way
    year = r"(?:nineteen[\s.,]+)?(\d{4}|\d\d)\b(?:[\s.,]+((?:19|20)\d\d)\b)?"
    found = list[tuple[int, date | None]]()
    for m in re.finditer(rf"\b({months})\s+(?:the\s+)?(\d{{1,2}}){nth}[\s.,]+{year}", text):
        found.append((m.end(), _real_date(m[4] or m[3], MONTHS.split().index(m[1]) + 1, m[2])))
    for m in re.finditer(rf"\b(\d{{1,2}}){nth}\s+(?:of\s+)?({months})[\s.,]+{year}", text):
        found.append((m.end(), _real_date(m[4] or m[3], MONTHS.split().index(m[2]) + 1, m[1])))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        month, day = (m[2], m[1]) if int(m[1]) > 12 else (m[1], m[2])
        found.append((m.end(), _real_date(m[3], int(month), day)))
    return max(found, key=lambda f: f[0])[1] if found else None


def in_digits(text: str) -> str:
    """Speech to text writes "March 5, 1985" one day and "March fifth, nineteen eighty five" the next."""
    text = text.lower().replace("-", " ").replace("thirtieth", "30")
    tens, teens, ones = "|".join(TENS[2:]), "|".join(ONES[10:]), "|".join(ONES[1:10])
    text = re.sub(rf"\bninety (?=({tens})\b)", "nineteen ", text)  # how small speech models hear it
    text = re.sub(
        rf"\btwo thousand(?: and)?(?: ({ones}))?\b", lambda m: str(2000 + ONES.index(m[1] or "zero")), text
    )

    def a_year(m: re.Match[str]) -> str:
        rest = ONES.index(m[2]) if m[2] in ONES else 10 * TENS.index(m[2]) + ONES.index(m[3] or "zero")
        return str((1900 if m[1] == "nineteen" else 2000) + rest)

    text = re.sub(rf"\b(nineteen|twenty) ({teens}|ten|{tens})\b(?: ({ones})\b)?", a_year, text)
    text = re.sub(
        rf"\b(twenty|thirty) ({'|'.join(NTH[:9])})\b",
        lambda m: str(10 * TENS.index(m[1]) + NTH.index(m[2]) + 1),
        text,
    )
    return re.sub(rf"\b({'|'.join(NTH[:20])})\b", lambda m: str(NTH.index(m[1]) + 1), text)


def _real_date(year: str, month: int, day: str) -> date | None:
    whole = int(year) if len(year) == 4 else 1900 + int(year) + 100 * (int(year) < 30)
    try:
        return date(whole, month, int(day))
    except ValueError:
        return None


def details_right(words: str) -> bool | None:
    """The answer to "is that right?", about a record we have just made. Any doubt at all is a no."""
    if regrets(words):
        return False
    return True if has_yes(words) and "?" not in words else None


def what_is_wrong(words: str, asked: bool = False) -> str:
    """The answer to "is that right?": "name", "birth date", "number", "something", or "" if they do not say no.

    asked: they are answering "what should I change?", so "the number" is enough."""
    if details_right(words) is not False and not asked:
        return ""
    text = words.lower()
    if re.search(rf"\b(born|birth|birthday|{MONTHS.replace(' ', '|')})\b", text):
        return "birth date"
    if re.search(r"\b(names?|surname|spell\w*|spelt|letters?)\b", text):
        return "name"
    if re.search(r"\b(numbers?|digits?|phone|mobile)\b", text) or a_piece(words):
        return "number"
    return "" if asked and has_yes(words) else "something"


def _flat(text: str) -> str:
    """Small letters, without accents."""
    parts = unicodedata.normalize("NFKD", text.lower().replace("\u2019", "'"))
    return "".join(c for c in parts if not unicodedata.combining(c))
