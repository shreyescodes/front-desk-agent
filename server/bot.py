"""The voice bot. One process, many calls. server/line.py puts it on the phone.

`python -m server.bot` runs it under the framework's own runner instead, for the evals.

The pipeline is the same whether the caller is a person, a recording or a test. Which model and which
voice it uses comes from the environment (see server/.env.example), so nothing in here knows it is
being tested.
"""

import asyncio
import os
import time
import wave
from functools import cache
from pathlib import Path

from loguru import logger
from pipecat.frames.frames import ErrorFrame
from pipecat.observers.user_bot_latency_observer import LatencyBreakdown, MeasuredFrom, UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
    UserTurnStoppedMessage,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.workers.runner import WorkerRunner

from core.booking import Bookings
from core.clinic import HttpClinic
from core.desk import Desk
from core.when import Clock
from server import config
from server.cost import dollars
from server.model import LanguageModel, instructions, tools_for
from server.phone import Ear, Gate, Meter, Mouth, let_alarms_through, quiet_logs, tool_handler
from server.records import Records
from server.speech import LocalEars, LocalVoice, ears_and_voice, ready_ears, share_small_models, talking_speed

RECORDINGS = os.getenv("RECORDINGS", "recordings")


@cache
def warm_speech() -> None:
    share_small_models()
    ready_ears()


class Office:
    """What all calls share. Bookings in flight live here, so they outlast the call that made them."""

    clock = Clock()
    clinic: HttpClinic
    store: Records
    bookings: Bookings
    _opening = asyncio.Lock()
    _open = False

    @classmethod
    async def open(cls) -> type["Office"]:
        async with cls._opening:
            if not cls._open:
                warm_speech()
                cls.clinic = HttpClinic(config.CLINIC_URL, config.CLINIC_TIMEOUT)
                cls.store = Records(config.FRONTDESK_DB)
                await cls.store.start()
                cls.bookings = Bookings(cls.clinic, cls.store, cls.clock)
                cls._open = True
        return cls


async def bot(args: RunnerArguments) -> None:
    quiet_logs()  # here, not at import: the runner turns full logging back on when it starts
    office, transport = await Office.open(), await create_transport(args)
    ears, voice = ears_and_voice()
    mouth = Mouth()

    async def hang_up() -> None:
        await worker.stop_when_done()

    desk = Desk(
        clinic=office.clinic, bookings=office.bookings, store=office.store, clock=office.clock,
        say=mouth.say, hang_up=hang_up, keep_words=config.KEEP_WORDS, call_id=(args.body or {}).get("call_id", ""),
    )  # fmt: skip
    mouth.desk = desk

    settings = LanguageModel.Settings(
        model=config.MODEL,
        system_instruction=instructions(office.clock.now()),
        extra={"reasoning_effort": config.REASONING} if config.REASONING else {},
    )
    model = LanguageModel(
        api_key=os.getenv("OPENAI_API_KEY", "none"),
        base_url=os.getenv("OPENAI_BASE_URL") or None,
        settings=settings,
    )
    model.register_function(None, tool_handler(desk))

    context = LLMContext(tools=tools_for(desk), tool_choice="required")
    # Silent for 8 s: ask if they are there. A cough is not a question for the model, so empty_user_turn is off.
    turns = LLMUserAggregatorParams(user_idle_timeout=8.0, empty_user_turn=None)
    users_side, our_side = LLMContextAggregatorPair(context, user_params=turns)
    tape = AudioBufferProcessor(num_channels=2)  # the caller on the left, the agent on the right

    loudspeaker = transport.output()
    let_alarms_through(loudspeaker, mouth)
    stages = [
        transport.input(),
        ears,
        users_side,
        Gate(desk, ears if isinstance(ears, LocalEars) else None),
        model,
        mouth,
        voice,
        loudspeaker,
    ]
    pipeline = Pipeline([*(s for s in stages if s), Ear(mouth, talking_speed()), tape, our_side])
    latency, meter, began = UserBotLatencyObserver(), Meter(), time.monotonic()
    worker = PipelineWorker(pipeline, params=PipelineParams(enable_metrics=True), observers=[latency, meter])
    runner = WorkerRunner(handle_sigint=args.handle_sigint)
    await runner.add_workers(worker)

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(_) -> None:  # type: ignore[no-untyped-def]
        if RECORDINGS and ears:
            await tape.start_recording()
        await desk.start()
        if isinstance(voice, LocalVoice):
            voice.create_task(voice.prompts.prepare_preference(desk.doctors))

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(*_) -> None:  # type: ignore[no-untyped-def]
        await runner.cancel()

    @users_side.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(_) -> None:  # type: ignore[no-untyped-def]
        await mouth.idle()

    @users_side.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(_, __, message: UserTurnStoppedMessage) -> None:  # type: ignore[no-untyped-def]
        if not (message.content or "").strip():
            if isinstance(ears, LocalEars):
                ears.forget()  # a noise is no part of what they say next
            await desk.caller_made_a_noise()

    track_replies(latency, desk)

    @worker.event_handler("on_pipeline_error")
    async def on_pipeline_error(_, frame: ErrorFrame) -> None:  # type: ignore[no-untyped-def]
        # Which service, and never what it said: that can hold the caller's words.
        desk.note("trouble", service=type(frame.processor).__name__ if frame.processor else "the pipeline")

    @tape.event_handler("on_audio_data")
    async def on_audio_data(_, audio: bytes, rate: int, channels: int) -> None:  # type: ignore[no-untyped-def]
        save(Path(RECORDINGS) / desk.id / "whole-call.wav", audio, rate, channels)

    try:
        await runner.run()
    finally:
        await desk.ended()
        used = meter.used | {"seconds": round(time.monotonic() - began)}
        cost = dollars(config.MODEL, used, config.speech(os.environ) == "deepgram")
        await office.bookings.keep(office.store.spent(desk.id, used, cost))
        logger.info(
            f"call {desk.id} ended: {desk.policy.state}, {mouth.dropped} pieces of model text not spoken"
        )


def track_replies(latency: UserBotLatencyObserver, desk: Desk) -> None:
    """Pipecat measures from the end of speech. An interruption can reset just the
    breakdown to the start of the call, counting the whole greeting in a reply."""
    elapsed: float | None = None

    @latency.event_handler("on_latency_measured")
    async def measured(_, seconds: float) -> None:  # type: ignore[no-untyped-def]
        nonlocal elapsed
        elapsed = seconds

    @latency.event_handler("on_latency_breakdown")
    async def breakdown(_, b: LatencyBreakdown) -> None:  # type: ignore[no-untyped-def]
        nonlocal elapsed
        seconds, elapsed = elapsed, None
        if seconds is None or not desk.caller_has_spoken:
            return
        spans = b.contributions if b.measured_from is MeasuredFrom.USER_SILENCE else []
        parts = [{"what": c.label, "seconds": round(c.duration_secs, 3)} for c in spans]
        desk.note("latency", seconds=round(seconds, 3), parts=parts)


def save(path: Path, audio: bytes, rate: int, channels: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(audio)


if __name__ == "__main__":
    from pipecat.runner.run import main

    # As on the browser line, don't accept the first call until the voice is ready.
    warm_speech()
    main()
