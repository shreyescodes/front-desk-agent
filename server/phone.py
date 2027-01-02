"""Joins one Desk to one Pipecat pipeline.

    caller -> speech to text -> turns -> [Gate] -> model -> [Mouth] -> text to speech -> caller's ear -> [Ear]

Gate shows each finished turn to the desk before the model sees it. Mouth throws away everything the
model writes and is the only thing that can speak. Ear reports which lines were really heard.
"""

import os
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from pipecat.frames.frames import (
    DataFrame,
    Frame,
    FunctionCallResultProperties,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    MetricsFrame,
    OutputAudioRawFrame,
    TextFrame,
    TTSSpeakFrame,
)
from pipecat.metrics.metrics import LLMUsageMetricsData, TTSUsageMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi import RTVIServerMessageFrame
from pipecat.services.llm_service import FunctionCallParams

from core.desk import ALARMS, Desk, Spoken
from core.names import spelled
from core.policy import State
from core.words import urgent
from server import vaani
from server.model import tools_for
from server.speech import LocalEars

# Told to the client once played. Tests wait for these: a yes before the read-back is over does not count.
REPORTED = {"read_back", "ask_again", "booked", "unconfirmed", "taken", "details", *ALARMS}
# While we ask these, a name is coming, and a turn that was heard in pieces is heard again as a whole. Not where a yes
# or a no is decided: that stays as it was first heard.
ASKING_WHO = {State.IDENTIFY, State.SPELL}
# People and machines need 0.05 to 0.08 seconds for a letter. Sound for less than this was not the whole line.
SECONDS_PER_LETTER = 0.04


@dataclass
class LineEnd(DataFrame):
    """Queued right behind a line's audio. It comes out the far end only once that audio has been played,
    and never comes out if the caller interrupts. That is what "they heard the read-back" means here."""

    line: Spoken = field(kw_only=True)


@dataclass
class AlarmStarts(DataFrame):
    """Queued right in front of an alarm. What comes out before it is played to nobody (see let_alarms_through)."""

    interruptible: bool = field(default=False, init=False)


class Gate(FrameProcessor):
    """Between the caller's words and the model."""

    def __init__(self, desk: Desk, ears: LocalEars | None = None) -> None:
        super().__init__()
        self._desk, self._ears = desk, ears
        self._indian_english = vaani.caller_language(os.environ) == "en-IN"

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InterruptionFrame):
            self._desk.caller_started()  # here, because the model is behind us and is about to be stopped
        if isinstance(frame, LLMContextFrame) and direction is FrameDirection.DOWNSTREAM:
            if not await self._desk.caller_said(await self._words(frame)):
                return  # the desk dealt with it: an emergency, or a call that is already decided
            frame.context.set_tools(tools_for(self._desk))
        await self.push_frame(frame, direction)

    async def _words(self, frame: LLMContextFrame) -> str:
        """The desk checks the original words, even when the model gets a clearer introduction."""
        pieces = last_words(frame)
        heard = pieces
        state = self._desk.policy.state
        if self._ears:
            if state not in ASKING_WHO or urgent(pieces):
                self._ears.forget()
            else:
                whole = await self._ears.whole_turn()
                # Keep explicit letters lost on the second pass. Alarms on either pass take priority.
                if whole and (urgent(whole) or not spelled(pieces) or spelled(whole)):
                    heard = whole
        model = vaani.for_model(heard, state) if self._indian_english else heard
        if model != pieces:
            users = [m for m in frame.context.messages if isinstance(m, dict) and m.get("role") == "user"]
            if users:
                users[-1]["content"] = model
        return heard


class Mouth(FrameProcessor):
    """The only way to be heard. The model's text stops here, whatever it says."""

    def __init__(self) -> None:
        super().__init__()
        self.desk: Desk | None = None
        self.dropped = 0
        self._waiting: dict[int, Spoken] = {}
        self._unsaid = ""  # what the model has written in this response
        self._called_a_tool = False
        self.hushed = False  # an alarm is on its way, and nothing else may be heard before it
        self.cut_short = False  # the line that was being played has just been cut off

    async def say(self, line: Spoken) -> None:
        if line.key in ALARMS and any(x.key not in ALARMS for x in self._waiting.values()):
            self.hushed = True
            await self._drop([x for x in self._waiting.values() if x.key not in ALARMS])
            await self.push_frame(AlarmStarts())
        self._waiting[line.id] = line
        speech, end = TTSSpeakFrame(line.text), LineEnd(line=line)
        speech.interruptible = end.interruptible = not line.must_finish
        await self.push_frame(
            RTVIServerMessageFrame(data={"said": line.key, "call": self.desk and self.desk.id})
        )
        await self.push_frame(speech)
        await self.push_frame(end)

    async def idle(self) -> None:
        """Silence while the voice is still preparing a reply is ours, not the caller's."""
        if not self._waiting and self.desk:
            await self.desk.silence()

    async def came_out(self, line: Spoken, with_sound: bool) -> None:
        """The far end of the pipeline has let go of this line."""
        if not self._waiting.pop(line.id, None) or not self.desk:
            return
        if not with_sound:  # the voice failed, or the network would not take it
            return await self.desk.never_spoken(line)
        if line.key in REPORTED:
            await self.push_frame(RTVIServerMessageFrame(data={"heard": line.key}))
        await self.desk.played(line, True)

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction is FrameDirection.UPSTREAM or self.desk is None:
            return await self.push_frame(frame, direction)
        if isinstance(frame, InterruptionFrame):
            await self._caller_cut_in()
        elif isinstance(frame, LLMFullResponseStartFrame):
            return
        elif isinstance(frame, FunctionCallsStartedFrame):
            self._called_a_tool = True  # a system frame: it can overtake the start of its own response
        elif isinstance(frame, LLMFullResponseEndFrame):
            wrote, called = await self._throw_away(), self._called_a_tool
            self._called_a_tool = False
            if not called:
                await (self.desk.model_did_nothing() if wrote else self.desk.model_failed())
            return
        elif isinstance(frame, (TextFrame, TTSSpeakFrame)):
            self._unsaid += frame.text
            return
        await self.push_frame(frame, direction)

    async def _throw_away(self) -> bool:
        """The trace shows what the model wanted to say. Nobody hears it."""
        text, self._unsaid = self._unsaid, ""
        if text and self.desk:
            self.dropped += 1
            await self.desk.unsaid(text)
        return bool(text)

    async def _caller_cut_in(self) -> None:
        assert self.desk
        await self._throw_away()
        self._called_a_tool = False
        playing = next(iter(self._waiting.values()), None)
        self.cut_short = playing is None or not playing.must_finish
        await self._drop([x for x in self._waiting.values() if not x.must_finish])

    async def _drop(self, lines: list[Spoken]) -> None:
        for line in lines:
            del self._waiting[line.id]
            if self.desk:
                await self.desk.played(line, False)


class Ear(FrameProcessor):
    """After the loudspeaker: reports which lines came out, and whether there was enough sound for all of it."""

    def __init__(self, mouth: Mouth, speed: float = 1.0) -> None:
        super().__init__()
        self._mouth = mouth
        self._per_letter = SECONDS_PER_LETTER / speed
        self._seconds = 0.0  # of sound since the last line ended

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LineEnd):
            seconds, self._seconds = self._seconds, 0.0
            return await self._mouth.came_out(frame.line, seconds >= self._per_letter * len(frame.line.text))
        if isinstance(frame, AlarmStarts):
            self._mouth.hushed, self._seconds = False, 0.0
            return
        if isinstance(frame, OutputAudioRawFrame):
            self._seconds += len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)
        elif isinstance(frame, InterruptionFrame) and self._mouth.cut_short:
            self._seconds, self._mouth.cut_short = 0.0, False
        await self.push_frame(frame, direction)


class Meter(BaseObserver):
    """Adds up what the model and the voice say they have used."""

    def __init__(self) -> None:
        super().__init__()
        self.used = {"tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "letters": 0}

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if not isinstance(frame, MetricsFrame) or not data.first_push:
            return
        for part in frame.data:
            if isinstance(part, LLMUsageMetricsData):
                self.used["tokens_in"] += part.value.prompt_tokens
                self.used["tokens_cached"] += part.value.cache_read_input_tokens or 0
                self.used["tokens_out"] += part.value.completion_tokens
            elif isinstance(part, TTSUsageMetricsData):
                self.used["letters"] += part.value


def let_alarms_through(loudspeaker: Any, mouth: Mouth) -> None:
    """Some lines finish whatever the caller says, but not ahead of "call 911". Pipecat cannot take back a line that
    may not be interrupted, so it is played at once and to nobody."""
    play = loudspeaker.write_frame

    async def write_frame(frame: Frame) -> bool:
        # The next audio may already be queued. Unmute at the marker in the playback
        # queue itself, without waiting for Ear's downstream task to see it.
        if isinstance(frame, AlarmStarts):
            mouth.hushed = False
        hushed = mouth.hushed and isinstance(frame, OutputAudioRawFrame)
        return not hushed and bool(await play(frame))  # False: not played, so not recorded either

    loudspeaker.write_frame = write_frame


def last_words(frame: LLMContextFrame) -> str:
    messages = [m for m in frame.context.messages if isinstance(m, dict) and m.get("role") == "user"]
    content = messages[-1].get("content") if messages else ""
    if isinstance(content, list):
        content = " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def tool_handler(desk: Desk):  # type: ignore[no-untyped-def]
    """One handler for every tool, including ones the model made up."""

    async def handle(params: FunctionCallParams) -> None:
        done = await desk.tool(params.function_name, dict(params.arguments))
        params.context.set_tools(tools_for(desk))
        # The desk speaks for itself, so the model does not run again on a result, except when the caller
        # may have packed two things into one sentence.
        properties = FunctionCallResultProperties(run_llm=done.again)
        await params.result_callback({"status": done.status}, properties=properties)

    return handle


def quiet_logs() -> None:
    """R9. At DEBUG, Pipecat logs every transcript, every prompt and every spoken line."""
    import logging
    import sys

    logger.remove()
    logger.add(sys.stderr, level="INFO", filter=lambda r: not str(r["name"]).startswith("pipecat.services"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(name)s - %(message)s")
    for noisy in ("httpx", "httpcore", "openai", "aiortc", "aioice", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
