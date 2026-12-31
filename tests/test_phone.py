"""The three small processors between the desk and the voice framework, run inside a real Pipecat pipeline."""

from typing import Any

import pytest
from pipecat.frames.frames import (
    Frame,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    OutputAudioRawFrame,
    TextFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.tests.utils import SleepFrame, run_test

from core.desk import Spoken
from core.policy import Policy, State
from server.model import tools_for
from server.phone import AlarmStarts, Ear, Gate, LineEnd, Mouth, let_alarms_through
from tests.phone import Phone

SOUND = TTSAudioRawFrame(b"\1\1" * 3200, 16000, 1)  # a fifth of a second, enough for the "..." of a test line
LIE = "Great news, you're all booked for Tuesday at ten!"


class Listener:
    """Stands in for the desk, and writes down what it is told."""

    id = "a call"

    def __init__(self) -> None:
        self.told: list[Any] = []

    async def model_did_nothing(self) -> None:
        self.told.append("model did nothing")

    async def model_failed(self) -> None:
        self.told.append("model failed")

    async def played(self, line: Spoken, finished: bool) -> None:
        self.told.append((line.key, finished))

    async def never_spoken(self, line: Spoken) -> None:
        self.told.append(f"never spoken: {line.key}")

    async def unsaid(self, text: str) -> None:
        self.told.append(f"unsaid: {text}")

    def caller_started(self) -> None:
        self.told.append("caller started")


@pytest.fixture
def mouth() -> Mouth:
    mouth = Mouth()
    mouth.desk = Listener()  # type: ignore[assignment]
    return mouth


async def down(processor: Any, *frames: Frame) -> list[Frame]:
    out, _ = await run_test(processor, frames_to_send=list(frames))
    return list(out)


async def test_the_models_words_go_nowhere(mouth: Mouth) -> None:
    """R2, at the last place it can be enforced before the voice."""
    out = await down(
        mouth,
        LLMFullResponseStartFrame(),
        LLMTextFrame(LIE),
        TextFrame(LIE),
        TTSSpeakFrame(LIE),
        LLMFullResponseEndFrame(),
    )
    assert out == []
    assert mouth.dropped == 1
    assert mouth.desk.told == [f"unsaid: {LIE * 3}", "model did nothing"]  # type: ignore[union-attr]


async def test_an_empty_answer_is_a_broken_model_not_a_quiet_one(mouth: Mouth) -> None:
    await down(mouth, LLMFullResponseStartFrame(), LLMFullResponseEndFrame())
    assert mouth.desk.told == ["model failed"]  # type: ignore[union-attr]


async def test_text_beside_a_tool_call_is_dropped_too(mouth: Mouth) -> None:
    out = await down(
        mouth,
        LLMFullResponseStartFrame(),
        LLMTextFrame(LIE),
        FunctionCallsStartedFrame(function_calls=[]),
        LLMFullResponseEndFrame(),
    )
    assert [type(f) for f in out] == [FunctionCallsStartedFrame]
    assert mouth.desk.told == [f"unsaid: {LIE}"]  # type: ignore[union-attr]


@pytest.mark.parametrize("must_finish", [False, True])
async def test_only_an_ordinary_line_can_be_cut_off(mouth: Mouth, must_finish: bool) -> None:
    line = Spoken(1, "options", "Dr. Patel has ...", must_finish)
    mouth._waiting[line.id] = line
    await down(mouth, InterruptionFrame())
    assert mouth.desk.told == ([] if must_finish else [("options", False)])  # type: ignore[union-attr]


async def test_the_model_is_only_offered_what_this_moment_allows(phone: Phone) -> None:
    def on_offer() -> list[str]:
        return [t.name for t in tools_for(phone.desk).standard_tools]  # type: ignore[union-attr]

    assert on_offer() == ["handoff", "identify_patient"]
    await phone.up_to_the_read_back()
    assert on_offer() == ["handoff", "find_slots", "propose_booking", "caller_answer"]
    await phone.listen()
    await phone.yes()
    await phone.time.advance(5)
    [only] = tools_for(phone.desk).standard_tools
    assert only.properties["reason"]["enum"] == ["emergency", "crisis", "neither"]  # type: ignore[union-attr]
    await phone.listen()
    phone.said()
    await phone.tell("Great, thank you.", "handoff", reason="neither")
    assert phone.said() == ["goodbye"], "it has to answer something, and that must not pass anyone on"


async def test_the_desk_hears_of_an_interruption_before_the_model_does() -> None:
    """Otherwise the answer it cancels looks like a model that has nothing to say."""
    desk = Listener()
    out = await down(Gate(desk), InterruptionFrame())  # type: ignore[arg-type]
    assert desk.told == ["caller started"]
    assert [type(f) for f in out] == [InterruptionFrame]


class Hearer(Listener):
    """A desk in one state, that only writes down what it hears."""

    def __init__(self, state: State) -> None:
        super().__init__()
        self.policy = Policy()
        self.policy.state = state

    async def caller_said(self, words: str) -> bool:
        self.told.append(words)
        return False


class Replay:
    """Ears that have the whole of the turn to hand."""

    def __init__(self, whole: str) -> None:
        self.whole, self.forgotten = whole, 0

    async def whole_turn(self) -> str:
        return self.whole

    def forget(self) -> None:
        self.forgotten += 1


async def gate_hears(state: State, pieces: str, whole: str) -> tuple[str, str, int]:
    """What the desk is told, what the model will read, and how often the sound was thrown away."""
    desk, ears = Hearer(state), Replay(whole)
    context = LLMContext([{"role": "user", "content": pieces}])
    await down(Gate(desk, ears), LLMContextFrame(context))  # type: ignore[arg-type]
    return desk.told[-1], context.messages[-1]["content"], ears.forgotten  # type: ignore[index,return-value]


@pytest.mark.parametrize("state", [State.IDENTIFY, State.SPELL])
async def test_who_they_are_is_heard_in_one_piece(state: State) -> None:
    """From a real call: a breath inside a name, and each half of it alone came out as other words."""
    assert await gate_hears(state, "I am Anika. Are", "I am Anika R J.") == (
        "I am Anika R J.",
        "I am Anika R J.",
        0,
    )


@pytest.mark.parametrize("state", [State.CHOOSE, State.READ_BACK, State.REGISTER, State.DETAILS])
async def test_a_yes_or_a_day_is_taken_as_it_was_first_heard(state: State) -> None:
    assert await gate_hears(state, "No.", "Yes.") == ("No.", "No.", 1)


async def test_hearing_it_again_cannot_lose_an_emergency() -> None:
    """R8. One sign is enough."""
    said = "I have chest pain"
    assert (await gate_hears(State.IDENTIFY, said, "I am Chetan."))[0] == said


async def test_hearing_nothing_the_second_time_changes_nothing() -> None:
    assert (await gate_hears(State.IDENTIFY, "Anika", ""))[0] == "Anika"


def lines(mouth: Mouth, *must_finish: bool) -> list[LineEnd]:
    """Lines on their way to the caller."""
    spoken = [Spoken(n, f"line {n}", "...", must) for n, must in enumerate(must_finish)]
    mouth._waiting |= {line.id: line for line in spoken}
    return [LineEnd(line=line) for line in spoken]


async def test_heard_means_that_its_sound_came_out(mouth: Mouth) -> None:
    """When the network or the voice fails, the end of a line still arrives. Without its sound that is nothing."""
    first, second = lines(mouth, False, False)
    await down(Ear(mouth), SOUND, SOUND, first, second)
    assert mouth.desk.told == [("line 0", True), "never spoken: line 1"]  # type: ignore[union-attr]


async def test_the_voice_that_dies_in_the_middle_of_a_line(mouth: Mouth) -> None:
    """A twentieth of a second of a line is not the line. Found by the second reviewer."""
    [line] = lines(mouth, True)
    line.line = mouth._waiting[0] = Spoken(0, "booked", "You're booked with Dr. Patel, Tuesday.", True)
    await down(Ear(mouth), SOUND, line)
    assert mouth.desk.told == ["never spoken: booked"]  # type: ignore[union-attr]


async def test_nothing_is_heard_before_an_alarm(mouth: Mouth) -> None:
    """Not even a line that must finish. It is rushed through to nobody, and never counts as heard."""

    class Loudspeaker:
        played: list[Frame] = []

        async def write_frame(self, frame: Frame) -> bool:
            self.played.append(frame)
            return True

    async def push(frame: Frame, direction: Any = None) -> None:
        pushed.append(frame)

    loudspeaker, pushed = Loudspeaker(), list[Frame]()
    let_alarms_through(loudspeaker, mouth)
    [news] = lines(mouth, True)
    mouth.push_frame = push  # type: ignore[method-assign]
    await mouth.say(Spoken(1, "emergency", "...", True))
    assert mouth.desk.told == [("line 0", False)]  # type: ignore[union-attr]
    sound = OutputAudioRawFrame(b"\1\1" * 1600, 16000, 1)
    await loudspeaker.write_frame(sound)
    assert loudspeaker.played == [], "the rest of the good news"
    alarm = [f for f in pushed if isinstance(f, (AlarmStarts, LineEnd))]
    ear = Ear(mouth)
    await down(ear, news, alarm[0])
    await loudspeaker.write_frame(sound)
    assert loudspeaker.played == [sound]
    await down(ear, SOUND, alarm[1])
    assert mouth.desk.told[-1] == ("emergency", True)  # type: ignore[union-attr]


async def test_the_sound_of_a_line_that_was_cut_off_does_not_count_for_the_next(mouth: Mouth) -> None:
    [next_line] = lines(mouth, False)
    del mouth._waiting[0]
    mouth.cut_short = True  # Mouth saw the interruption first
    ear = Ear(mouth)
    await down(ear, SOUND, SleepFrame(), InterruptionFrame(), SleepFrame())
    mouth._waiting[0] = next_line.line
    await ear.process_frame(next_line, FrameDirection.DOWNSTREAM)
    assert mouth.desk.told == ["never spoken: line 0"]  # type: ignore[union-attr]


async def test_good_news_they_talked_over_still_counts(mouth: Mouth) -> None:
    [news] = lines(mouth, True)
    await down(Ear(mouth), SOUND, SleepFrame(), InterruptionFrame(), SleepFrame(), news)
    assert mouth.desk.told == [("line 0", True)]  # type: ignore[union-attr]
