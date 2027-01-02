"""Indian English through the same transcript gate as an audio or typed call."""

from datetime import date

import pytest

from core.policy import State
from evals.stand_in import careful, name_in
from server.speech import ears_and_voice
from tests.phone import TUESDAY, Phone
from tests.test_phone import gate_hears


@pytest.fixture(autouse=True)
def indian_english(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPEECH", "local")
    monkeypatch.delenv("CALLER_LANGUAGE", raising=False)
    monkeypatch.delenv("DEEPGRAM_LANGUAGE", raising=False)


@pytest.mark.parametrize(
    ("words", "name"),
    [
        ("Hi, myself Amit Bhatt, born 6 February 1984.", "Amit Bhatt"),
        ("My good name is Meera Joshi. 6 February 1984.", "Meera Joshi"),
        ("Mera naam Neha Shah hai, born 6 February 1984.", "Neha Shah"),
        ("Mera naam hai Anika R J, born 6 February 1984.", "Anika R J"),
        ("Suresh Hegde speaking. 6 February 1984.", "Suresh Hegde"),
        ("Call me Asha D'Souza. 6 February 1984.", "Asha D'Souza"),
    ],
)
async def test_introduction_preserves_the_callers_words(words: str, name: str) -> None:
    raw, model, _ = await gate_hears(State.IDENTIFY, words, "")
    assert raw == words
    assert careful([model], {"identify_patient": {}}, date(2027, 1, 11)) == (
        "identify_patient",
        {"full_name": name, "date_of_birth": "1984-02-06"},
    )


async def test_spelling_after_an_indian_introduction_wins() -> None:
    turns = []
    for words in ("Hello, myself Amit.", "B H A T D.", "B H A T T I said."):
        _, model, _ = await gate_hears(State.IDENTIFY, words, "")
        turns.append(model)
    assert name_in(turns) == "Amit Bhatt"


@pytest.mark.parametrize(
    ("words", "day", "time"),
    [
        ("Kal 10 baje with Dr. Patel", "2027-01-12", "10:00"),
        ("Kal Ten Beig with Dr. Patel.", "2027-01-12", "10:00"),
        ("Kal 10 beige with Dr. Patel.", "2027-01-12", "10:00"),
        ("Tomorrow around 4", "2027-01-12", "16:00"),
        ("Tomorrow about five", "2027-01-12", "17:00"),
        ("Parso four baje", "2027-01-13", "16:00"),
        ("Day after tomorrow at 11", "2027-01-13", "11:00"),
        ("aaj 3 baje", "2027-01-11", "15:00"),
    ],
)
async def test_appointment_day_and_hour(words: str, day: str, time: str) -> None:
    raw, model, _ = await gate_hears(State.CHOOSE, words, "")
    assert raw == words
    _, args = careful([model], {"find_slots": {}}, date(2027, 1, 11))
    assert (args["day_from"], args["day_to"], args["exact_time"]) == (day, day, time)


@pytest.mark.parametrize(
    ("stage", "words"),
    [
        (State.SPELL, "B H A T T I said."),
        (State.PHONE, "Myself Amit Bhatt 202 555 0123"),
        (State.DETAILS, "No, myself Amit Bhatt."),
        (State.IDENTIFY, "Myself Amit Bhatt, I have chest pain."),
        (State.IDENTIFY, "I want to book for myself tomorrow."),
        (State.IDENTIFY, "Myself a new patient."),
        (State.IDENTIFY, "Call me back tomorrow."),
        (State.READ_BACK, "Yes, actually no."),
        (State.CHOOSE, "Call me at 9988776655."),
        (State.CHOOSE, "Dr. Beig tomorrow."),
        (State.CHOOSE, "I asked about 10 appointments."),
        (State.CHOOSE, "Tomorrow at 10:30 with Dr. Beig."),
    ],
)
async def test_other_turns_are_unchanged(stage: State, words: str) -> None:
    raw, model, _ = await gate_hears(stage, words, "")
    assert raw == model == words


async def test_explicit_english_locale_opts_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CALLER_LANGUAGE", "en-GB")
    words = "Myself Meera Joshi."
    raw, model, _ = await gate_hears(State.IDENTIFY, words, "")
    assert raw == model == words


def test_indian_english_uses_vaani_speech_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPEECH", "deepgram")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "none")
    monkeypatch.setenv("DEEPGRAM_LANGUAGE", "en-GB")
    monkeypatch.setenv("CALLER_LANGUAGE", "en-IN")
    hearing, _ = ears_and_voice()
    assert str(hearing._settings.language) == "en-IN"
    assert hearing._settings.smart_format and hearing._settings.punctuate


async def test_doctor_names_are_not_relative_days() -> None:
    for words in ("Dr. Parson at 10", "Doctor Kal tomorrow"):
        raw, model, _ = await gate_hears(State.CHOOSE, words, "")
        assert raw == model == words


async def test_saying_only_the_intro_is_not_a_name() -> None:
    _, model, _ = await gate_hears(State.IDENTIFY, "Mera naam hai...", "")
    assert name_in([model]) is None


async def test_from_introduction_to_one_confirmed_visit(phone: Phone) -> None:
    turns = []
    for words, tool in (
        ("Namaste. Mera naam Priya Raman hai, 21 July 1990.", "identify_patient"),
        ("Kal 10 baje with Dr. Patel.", "find_slots"),
    ):
        raw, model, _ = await gate_hears(phone.desk.policy.state, words, "")
        turns.append(model)
        action, args = careful(turns, {tool: {}}, date(2027, 1, 11))
        await phone.tell(raw, action, **args)
        if tool == "identify_patient":
            assert phone.said() == ["found"]
            # A model's unsolicited guess cannot supply the date on the identity turn.
            await phone.desk.tool("find_slots", TUESDAY)
            assert phone.said() == ["need_preference"]
        await phone.listen()
    assert phone.said() == ["read_back", "shall_i"]
    assert not phone.clinic.booked
    await phone.yes()
    await phone.time.advance(5)
    assert phone.said() == ["sending", "booked"]
    [(patient, visit)] = phone.clinic.booked
    assert patient == 3
    assert visit.starts_at.isoformat() == "2027-01-12T10:00:00-05:00"
