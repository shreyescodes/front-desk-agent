"""Caller corrections, repeated consonants and pauses that split a spelling across turns."""

from datetime import date

import pytest

from core.names import spelled
from core.policy import State
from evals.stand_in import careful, name_in
from tests.phone import Phone
from tests.test_phone import gate_hears

INTRO = "My name is Amit Bhatt, born February sixth nineteen eighty four."
PERSON = {"full_name": "Amit Bhatt", "date_of_birth": "1984-02-06"}


@pytest.mark.parametrize(
    ("speech", "letters"),
    [
        ("B H A T T I said.", "bhatt"),
        ("I said B H A double T.", "bhatt"),
        ("B-H-A-T-T, I told you.", "bhatt"),
        ("B H A T as in Tiger, T as in Tiger.", "bhatt"),
        ("B H A T T I.", "bhatti"),
        ("B H A T T I, I said.", "bhatti"),
        ("P R I Y A I mean.", "priya"),
    ],
)
def test_spelling_ends_at_the_correction(speech: str, letters: str) -> None:
    assert spelled(speech) == [letters]


def test_a_first_name_then_a_spelled_surname() -> None:
    assert name_in(["Hi, uh I am Amit.", "But", "B H A T T I said."]) == "Amit Bhatt"
    assert name_in(["I am Amit Bhatt.", "B H A T D.", "B H A T T I said."]) == "Amit Bhatt"


async def test_replay_corrected_name_through_registration(phone: Phone) -> None:
    turns = []
    for words in (
        "I am Amit Bhatt.",
        "My date of birth is.",
        "Sixth February nineteen eighty four.",
        "Okay. B H A T D.",
        "B H A T T I said.",
    ):
        turns.append(words)
        tool, args = careful(turns, {"identify_patient": {}}, date(2027, 1, 11))
        await phone.tell(words, tool, **args)
        if words == "Okay. B H A T D.":
            assert phone.said()[-1] == "clarify_last"
            assert "double" in phone.queue[-1].text
        await phone.listen()
    assert phone.desk.policy.state is State.REGISTER
    assert phone.desk.policy.newcomer.last == "Bhatt"
    await phone.tell("Yes.")
    await phone.tell("A M I T")
    assert phone.said()[-1] == "need_phone"  # already spelled the surname
    for fragment in ("Yeah.", "Heck.", "Okay.", "D", "Deep."):
        await phone.tell(fragment)
    assert phone.desk.policy.state is State.PHONE
    assert not phone.clinic.registered
    await phone.tell("202 555 0123")
    assert [p.name for p in phone.clinic.registered] == ["Amit Bhatt"]
    assert phone.desk.policy.patient is None
    await phone.listen()
    await phone.tell("Yes, that's correct.")
    assert phone.desk.policy.patient.name == "Amit Bhatt"


async def surname(phone: Phone) -> None:
    for _ in range(2):
        await phone.tell(INTRO, "identify_patient", **PERSON)
    await phone.tell("Yes.")
    await phone.tell("A M I T")
    assert phone.said()[-1] == "spell_last"
    await phone.listen()


async def test_yeah_after_an_uncertain_spelling_cannot_supply_the_surname(phone: Phone) -> None:
    await surname(phone)
    await phone.tell_and_wait("B H A T D")
    assert phone.said()[-1] == "spell_last_again"
    for word in ["Yeah.", "Heck.", "Okay."]:
        await phone.tell(word)
        assert phone.desk.policy.state is State.SPELL
    await phone.tell("B H A double T.")
    assert phone.desk.policy.newcomer.last == "Bhatt"
    assert phone.said()[-1] == "need_phone"


async def test_single_letters_and_double_letters_across_pauses(phone: Phone) -> None:
    await surname(phone)
    for part in ("B.", "H", "A", "T"):
        await phone.tell(part)
        await phone.time.advance(0.3)
        assert phone.desk.policy.state is State.SPELL
    await phone.tell("T.")
    assert phone.desk.policy.newcomer.last == "Bhatt"
    assert phone.said() == ["need_phone"]


async def test_prefix_before_a_double_letter_is_not_the_complete_name(phone: Phone) -> None:
    await surname(phone)
    await phone.tell("B H A T")
    assert phone.desk.policy.state is State.SPELL
    await phone.tell("T.")
    assert phone.said() == ["need_phone"]
    assert phone.desk.policy.newcomer.last == "Bhatt"


async def test_an_interrupted_phone_prompt_does_not_lose_a_correction(phone: Phone) -> None:
    await surname(phone)
    await phone.tell("B H A T T")
    await phone.tell("No, I said B H A T T I.")
    assert phone.desk.policy.newcomer.last == "Bhatti"
    assert phone.desk.policy.state is State.PHONE
    await phone.tell("Okay.")
    await phone.tell("202 555 0123")
    assert [p.name for p in phone.clinic.registered] == ["Amit Bhatti"]


async def test_whole_turn_cannot_throw_away_a_clear_spelling() -> None:
    pieces = "B H A T T."
    assert await gate_hears(State.SPELL, pieces, "But.") == (pieces, pieces, 0)
    assert await gate_hears(State.IDENTIFY, pieces, "I have chest pain") == (
        "I have chest pain",
        "I have chest pain",
        0,
    )


async def test_a_clipped_reply_during_identification_is_not_a_second_miss(phone: Phone) -> None:
    await phone.tell(INTRO, "identify_patient", **PERSON)
    misheard = PERSON | {"full_name": "Amit Bhatd"}
    await phone.tell("B H A T D.", "identify_patient", **misheard)
    await phone.listen()
    await phone.tell("Yeah.", "identify_patient", **misheard)
    assert phone.desk.policy.state is State.IDENTIFY
    assert phone.said()[-1] == "clarify_last"
    await phone.tell("Double T.", "identify_patient", **misheard)
    assert phone.said()[-1] == "new_patient"
    await phone.tell("Yes.")
    await phone.tell("A M I T.")
    assert phone.desk.policy.newcomer.last == "Bhatt"
    assert phone.said()[-1] == "need_phone"


async def test_the_model_cannot_add_a_letter_to_a_confirmed_spelling(phone: Phone) -> None:
    await phone.tell(INTRO, "identify_patient", **PERSON)
    await phone.tell("B H A T D.", "identify_patient", **PERSON)
    await phone.tell("B H A T T I said.", "identify_patient", **PERSON | {"full_name": "Amit Bhatti"})
    assert phone.desk.policy.newcomer.last == "Bhatt"
    assert phone.desk.policy.newcomer.to_spell == ("first",)


async def test_a_conflicting_spelling_at_the_phone_prompt_reopens_the_surname(phone: Phone) -> None:
    await surname(phone)
    await phone.tell("B H A T T")
    await phone.tell("B H A T D")
    assert phone.desk.policy.state is State.SPELL
    assert phone.said()[-1] == "spell_last"
    await phone.tell("B H A double T")
    assert phone.said()[-1] == "need_phone"
    assert phone.desk.policy.newcomer.last == "Bhatt"


async def test_pauses_can_be_longer_than_a_second_between_letters(phone: Phone) -> None:
    await surname(phone)
    for part in ("B", "H", "A", "T"):
        await phone.tell(part)
        await phone.time.advance(1.3)
        await phone.listen()
        assert phone.desk.policy.state is State.SPELL
    await phone.tell("T")
    assert phone.said() == ["need_phone"]
    assert phone.desk.policy.newcomer.last == "Bhatt"


async def test_a_silent_h_does_not_hide_a_conflicting_last_letter(phone: Phone) -> None:
    await phone.tell(
        INTRO.replace("Bhatt", "Batt"), "identify_patient", **PERSON | {"full_name": "Amit Batt"}
    )
    await phone.tell("B H A T D", "identify_patient", **PERSON | {"full_name": "Amit Bhatd"})
    assert phone.said()[-1] == "clarify_last"
    await phone.tell("B H A T T", "identify_patient", **PERSON)
    assert phone.desk.policy.newcomer.last == "Bhatt"
    assert phone.said()[-1] == "new_patient"


def test_the_first_local_caller_does_not_wait_for_spelling_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from core import lines
    from server import speech

    render = Mock()
    monkeypatch.setenv("SPEECH", "local")
    monkeypatch.setattr(speech.LocalEars, "ready", lambda: None)
    monkeypatch.setattr(speech, "local_prompts", lambda: Mock(render=render))
    speech.ready_ears()
    for key in (
        "need_identity",
        "no_match",
        "clarify_last",
        "new_patient",
        "spell_first",
        "spell_last",
        "spell_last_again",
        "need_phone",
    ):
        render.assert_any_call(lines.FIXED[key])
    assert all(call.args[0] in speech.PUBLIC_PROMPTS for call in render.call_args_list)
