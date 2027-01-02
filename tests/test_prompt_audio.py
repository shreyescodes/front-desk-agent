"""Only public phrases may be reused between callers."""

from unittest.mock import Mock

import numpy as np

from core import lines
from server import speech


def test_reuses_only_fixed_prompt_audio() -> None:
    engine = Mock()
    engine.create.return_value = (np.zeros(2400, dtype=np.float32), 24000)
    prompts = speech.PromptAudio(engine, "af_heart")
    for _ in range(2):
        prompts.render(lines.FIXED["found"])
        prompts.render("That's Dr. Patel, Tuesday, January 12 at 10 AM, for Demo Patient.")
    assert len(engine.create.call_args_list) == 3
    assert list(prompts.fixed) == [lines.FIXED["found"]]


async def test_apology_plays_before_dynamic_options_and_preserves_line_context() -> None:
    engine = Mock()
    engine.create.return_value = (np.zeros(2400, dtype=np.float32), 24000)
    prompts = speech.PromptAudio(engine, "af_heart")
    prompts.render(lines.UNAVAILABLE)
    stream = speech.LocalVoice(prompts).run_tts(
        lines.UNAVAILABLE + " Dr. Patel has Wednesday or Thursday.", "one"
    )
    first = await anext(stream)
    assert first.context_id == "one" and engine.create.call_count == 1
    later = [frame async for frame in stream]
    assert later and all(f.context_id == "one" for f in later)
    assert engine.create.call_args.args[0] == "Dr. Patel has Wednesday or Thursday."


async def test_long_alternatives_start_the_first_date_while_rendering_the_second() -> None:
    engine = Mock()
    engine.create.return_value = (np.zeros(2400, dtype=np.float32), 24000)
    prompts = speech.PromptAudio(engine, "af_heart")
    offer = (
        "Dr. Patel has Friday, January 15 at 10 AM, or Monday, January 18 at 10 AM. "
        "Which date works better for you?"
    )
    frames = [f async for f in speech.LocalVoice(prompts).run_tts(f"{lines.UNAVAILABLE} {offer}", "a")]
    assert len(frames) == 3
    assert all(f.context_id == "a" for f in frames)
    assert " ".join(c.args[0] for c in engine.create.call_args_list) == f"{lines.UNAVAILABLE} {offer}"
    assert list(prompts.fixed) == [lines.UNAVAILABLE]


async def test_waiting_to_play_is_not_caller_silence() -> None:
    from unittest.mock import AsyncMock

    from core.desk import Spoken
    from server.phone import Mouth

    mouth = Mouth()
    mouth.push_frame = AsyncMock()
    mouth.desk = AsyncMock()
    line = Spoken(1, "unconfirmed", lines.FIXED["unconfirmed"], True)
    await mouth.say(line)
    await mouth.idle()
    mouth.desk.silence.assert_not_awaited()
    await mouth.came_out(line, True)
    await mouth.idle()
    mouth.desk.silence.assert_awaited_once()


async def test_already_rendered_alarm_can_play_immediately_after_marker() -> None:
    """An entire cached alarm can reach the loudspeaker before Ear processes its marker."""
    from unittest.mock import AsyncMock

    from pipecat.frames.frames import OutputAudioRawFrame

    from server.phone import AlarmStarts, Mouth, let_alarms_through

    mouth = Mouth()
    mouth.hushed = True
    speaker = Mock()
    speaker.write_frame = AsyncMock(return_value=True)
    let_alarms_through(speaker, mouth)
    chunk = OutputAudioRawFrame(b"\1\1" * 320, 16000, 1)
    assert not await speaker.write_frame(chunk)
    await speaker.write_frame(AlarmStarts())
    assert await speaker.write_frame(chunk)


async def test_doctor_prompt_is_prepared_during_greeting_and_tracks_clinic_changes() -> None:
    from core.clinic import Doctor

    engine = Mock()
    engine.create.return_value = (np.zeros(2400, dtype=np.float32), 24000)
    prompts = speech.PromptAudio(engine, "af_heart")
    patel, shah = Doctor(1, "Dr. Patel"), Doctor(2, "Dr. Shah")
    for doctors in ([patel], [patel], [shah]):
        voice = speech.LocalVoice(prompts)
        await prompts.prepare_preference(doctors)
        calls = engine.create.call_count
        assert [f async for f in voice.run_tts(lines.need_preference(doctors), "p")]
        assert engine.create.call_count == calls
    assert engine.create.call_count == 2
    assert engine.create.call_args.args[0] == lines.need_preference([shah])


async def test_reply_time_excludes_the_greeting_even_when_the_caller_interrupts() -> None:
    import asyncio

    from pipecat.observers.user_bot_latency_observer import (
        LatencyBreakdown,
        MeasuredFrom,
        UserBotLatencyObserver,
    )

    from server.bot import track_replies

    desk = Mock(caller_has_spoken=True)
    observer = UserBotLatencyObserver()
    track_replies(observer, desk)
    since_connect = LatencyBreakdown(measured_from=MeasuredFrom.CLIENT_CONNECTED, total_secs=26.696)
    await observer._call_event_handler("on_latency_breakdown", since_connect)
    await asyncio.sleep(0)
    desk.note.assert_not_called()
    await observer._call_event_handler("on_latency_measured", 1.706)
    await observer._call_event_handler("on_latency_breakdown", since_connect)
    await asyncio.sleep(0)
    desk.note.assert_called_once_with("latency", seconds=1.706, parts=[])
