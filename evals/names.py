"""How often is a caller with an Indian name found, and how often is it somebody else?

evals/heard_names.json has 60 made-up names, each said and spelled by two synthetic voices, and what the speech models
wrote. The voices are Kokoro's four Hindi ones, with the name pronounced as in Hindi and the rest in English with
Indian sounds. They are not people, and the room was quiet: read this as "better or worse than before", and not as what
a phone line will do.

    uv run python -m evals.names
"""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from core.clinic import Patient
from core.names import spelled, whose

CALLERS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "heard_names.json").read_text(encoding="utf-8")
)
A_DAY = date(1980, 1, 1)  # everybody has the same birthday here, so only the name can tell them apart


def name_in(words: str) -> str:
    """What a model that changes nothing would pass on."""
    found = re.search(r"name is\s+(.+?)[.,]?\s+(?:date|jade|jate|jait|dave|born|day)\b", words, re.I)
    return found[1].strip(" .,") if found else re.sub(r"(?i)^my name is ", "", words)


def is_it(words: str, name: str, patient: str) -> bool:
    """Both keys, as in Desk._look_up: what the caller said, and the name that the model passed on."""
    first, last = patient.split()
    alone = [Patient(1, first, last, A_DAY)]
    return whose(words, alone) is not None and whose(name, alone) is not None


def measure(ears: str, strangers: int = 1000) -> dict[str, int]:
    names = sorted({caller["name"] for caller in CALLERS})
    count = dict.fromkeys(("exactly", "at_once", "after_spelling", "wrong", "checks", "letters"), 0)
    for caller in CALLERS:
        words, theirs = caller[ears]["who"], caller["name"]
        name = name_in(words)
        count["exactly"] += name.lower() == theirs.lower()
        if is_it(words, name, theirs):
            count["at_once"] += 1
            count["after_spelling"] += 1
        else:
            letters = spelled(caller[ears]["spell_last"]) or [name.split()[-1]]
            again = f"{name.split()[0]} {letters[-1]}"
            count["after_spelling"] += is_it(f"{words} {caller[ears]['spell_last']}", again, theirs)
        others = [other for other in names if other != theirs][:strangers]
        count["checks"] += len(others)
        count["wrong"] += sum(is_it(words, name, other) for other in others)
        for part, said in zip(theirs.lower().split(), ("spell_first", "spell_last"), strict=True):
            count["letters"] += "".join(spelled(caller[ears][said])).replace(" ", "") == part
    return count


def main() -> None:
    people = len(CALLERS)
    print("| Ears | Heard letter for letter | Found at once | After spelling the last name | Taken for somebody else "
          "| Spelled names without a mistake |\n|---|---|---|---|---|---|")  # fmt: skip
    for ears, note in (("moonshine", "Moonshine (before)"), ("parakeet", "Parakeet (`SPEECH=local`)")):
        n = measure(ears)
        print(f"| {note} | {n['exactly']} of {people} | {n['at_once']} of {people} | {n['after_spelling']} of {people} "
              f"| {n['wrong']} of {n['checks']:,} | {n['letters']} of {2 * people} |")  # fmt: skip


if __name__ == "__main__":
    main()
