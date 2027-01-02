"""Ears and voices to choose from. SPEECH picks one:

deepgram  hosted. Needs DEEPGRAM_API_KEY. DEEPGRAM_LANGUAGE=en-IN for callers from India.
local     free, on this machine, no key: Parakeet hears, Kokoro speaks. Downloads about 1.1 GB, once.
whisper   local, but Whisper hears. Apple Silicon only. Downloads 1.6 GB more, once.
          evals/names.py has how well each of them hears Indian names.
silent    no ears, and a voice that is only silence of the right length. For the text-mode tests.
"""

import asyncio
import os
import re
import tarfile
import tempfile
import threading
from collections.abc import AsyncGenerator, Sequence
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from pipecat.frames.frames import ErrorFrame, Frame, TranscriptionFrame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.time import time_now_iso8601

from core import lines
from core.clinic import Doctor
from server import vaani
from server.config import speech

Sound = np.ndarray[Any, np.dtype[np.float32]]

MODELS = Path(os.getenv("MODELS_DIR", Path(__file__).parent.parent / "models"))
PARAKEET = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
MOONSHINE = "sherpa-onnx-moonshine-base-en-int8"  # small, deaf to accents, and never hears what is not there
WHISPER = os.getenv("WHISPER_MODEL", "mlx-community/whisper-large-v3-turbo")
WHISPER_FOLDER = MODELS / WHISPER.rsplit("/", 1)[-1]
PIECES = 20  # the most that are kept to hear again, so that a noisy room cannot fill the memory


def talking_speed() -> float:
    """Times faster than a person. The silent voice is, so that the tests do not take all day."""
    return 10.0 if speech(os.environ) == "silent" else 1.0


def ears_and_voice() -> tuple[FrameProcessor | None, TTSService]:
    if speech(os.environ) == "silent":
        return None, Silence()
    if speech(os.environ) in ("local", "whisper"):
        hearing: LocalEars = WhisperEars() if speech(os.environ) == "whisper" else LocalEars()
        return hearing, LocalVoice(local_prompts())
    from pipecat.services.deepgram.stt import DeepgramSTTService
    from pipecat.services.deepgram.tts import DeepgramTTSService

    key = os.getenv("DEEPGRAM_API_KEY", "")
    url = (
        os.getenv("DEEPGRAM_URL") or "wss://api.deepgram.com"
    )  # evals/stand_in_speech.py, or their EU address
    aura = DeepgramTTSService.Settings(voice=os.getenv("DEEPGRAM_VOICE", "aura-2-helena-en"))
    language = vaani.caller_language(os.environ)
    # Vaani's Indian English transcription options on the existing streaming connection.
    english = DeepgramSTTService.Settings(language=language, smart_format=language == "en-IN", punctuate=True)
    ears = DeepgramSTTService(api_key=key, base_url=url, settings=english)
    return ears, DeepgramTTSService(api_key=key, base_url=url, settings=aura)


class LocalEars(SegmentedSTTService):
    """Parakeet, on the CPU. Hears each stretch of speech when it ends."""

    wants_wav_segments = False
    segment_sample_rate = 16000
    model = PARAKEET

    def __init__(self) -> None:
        super().__init__(settings=STTSettings(model=self.model, language=None))
        self._turn_sound = list[bytes]()  # the pieces of the turn that is going on
        self.ready()

    @staticmethod
    def ready() -> None:
        """Loaded once and shared by every call."""
        load_parakeet()
        load_moonshine()

    def _listen(self, sound: Sound) -> str:
        return listen(load_parakeet(), sound)

    def _hear(self, audio: bytes) -> str:
        """Two pairs of ears. A lone "yes" needs both, because it can book an appointment, and because Parakeet and
        Whisper hear one in a cough now and then. And where they hear nothing but a hum, Moonshine may have words."""
        sound = without_silence(np.frombuffer(audio, dtype=np.int16).astype(np.float32) / np.float32(32768))
        heard = self._listen(sound)
        if heard and not phantom(heard):
            return heard
        second = listen(load_moonshine(), sound)
        if (not heard or HUM.fullmatch(heard)) and not phantom(second):
            return second
        return heard if second else ""

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        self._turn_sound = [*self._turn_sound, audio][-PIECES:]
        if text := await asyncio.to_thread(self._hear, audio):
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601())

    async def whole_turn(self) -> str:
        """A turn is heard a piece at a time, cut wherever the caller drew breath, and half a name alone comes out as
        other words. This hears all of it at once. Nothing to say if there was only one piece."""
        pieces = self._turn_sound
        words = await asyncio.to_thread(self._hear, joined(pieces)) if len(pieces) > 1 else ""
        self._turn_sound = self._turn_sound[
            len(pieces) :
        ]  # not before: if we are cut off, they stay for next time
        return words

    def forget(self) -> None:
        self._turn_sound = []


class WhisperEars(LocalEars):
    """Whisper, on the graphics chip of an Apple Silicon Mac.

    Not the framework's own Whisper service: that one writes every word the caller says into the log (R9).
    """

    model = WHISPER
    _one_at_a_time = threading.Lock()  # one model for every call, and its graphics chip

    @staticmethod
    def ready() -> None:
        load_whisper()
        load_moonshine()

    def _listen(self, sound: Sound) -> str:
        import mlx_whisper  # type: ignore[import-untyped,import-not-found,unused-ignore]  # Apple Silicon only

        with self._one_at_a_time:
            result = mlx_whisper.transcribe(
                sound,
                path_or_hf_repo=str(WHISPER_FOLDER),
                language="en",
                temperature=0.0,  # no second, more inventive guess when the first one is unsure
                condition_on_previous_text=False,
            )
        return heard_in(result)


def joined(pieces: list[bytes]) -> bytes:
    """One stretch of speech, with a short breath where each piece ended."""
    sounds = [np.frombuffer(piece, dtype=np.int16).astype(np.float32) / np.float32(32768) for piece in pieces]
    return (np.concatenate([without_silence(s) for s in sounds]) * 32768).astype(np.int16).tobytes()


def without_silence(sound: Sound) -> Sound:
    """Between two silences a short "yes" or "five zero six" can come out as nothing at all. A fifth of a second stays."""
    loudness = np.abs(sound[: len(sound) // 320 * 320]).reshape(-1, 320).max(axis=1)  # 20 ms at a time
    loud = np.flatnonzero(loudness > 0.1 * loudness.max(initial=0.0))
    return sound[max(0, loud[0] - 10) * 320 : (loud[-1] + 11) * 320] if len(loud) else sound


def listen(model: Any, sound: Sound) -> str:
    stream = model.create_stream()
    stream.accept_waveform(16000, sound)
    model.decode_stream(stream)
    return str(stream.result.text).strip()


def heard_in(result: dict[str, Any]) -> str:
    """What Whisper heard, less what it marks as silence or says over and over.

    large-v3-turbo never marks anything as silence, so its inventions are caught by phantom() instead.
    """
    kept = [
        str(part["text"]).strip()
        for part in result.get("segments", [])
        if part["no_speech_prob"] < 0.6 and part["compression_ratio"] <= 2.4
    ]
    return " ".join(text for text in kept if text)


HUM = re.compile(r"(uh|um|m+-?h?m*)[.!,]?", re.IGNORECASE)
PHANTOMS = re.compile(
    r"(thank you( very much| for watching)?|thanks( for watching)?|you|bye"
    r"|yes|yeah|yep|yah|okay|ok|'?kay|sure|right)[.!,]?|" + HUM.pattern,
    re.IGNORECASE,
)


def phantom(words: str) -> bool:
    """All that Whisper or Parakeet heard is something that they also hear when nobody spoke. In 480 made-up noises
    Parakeet heard "yeah" or "okay" 22 times, and one of these books an appointment. So Moonshine is asked if there
    was anything to hear: it heard nothing in any of them. A "no" is taken as it is. To lose one is worse than to
    hear one too many."""
    return bool(PHANTOMS.fullmatch(words.strip()))


# This is an allowlist. Never use an unbounded text cache for names, phone numbers or appointments.
PUBLIC_PROMPTS = frozenset((*lines.FIXED.values(), lines.UNAVAILABLE))


class PromptAudio:
    """Share the local voice and reusable phrases. Each call has its own Pipecat service."""

    def __init__(self, engine: Any, voice: str) -> None:
        self.engine, self.voice = engine, voice
        self.fixed: dict[str, tuple[bytes, int]] = {}
        self.preference: tuple[str, tuple[bytes, int]] | None = None
        self._preparing = asyncio.Lock()

    async def prepare_preference(self, doctors: Sequence[Doctor]) -> None:
        """Keep just the current clinic's doctor question. It can change between calls."""
        text = lines.need_preference(doctors)
        async with self._preparing:
            if not self.preference or self.preference[0] != text:
                self.preference = text, await asyncio.to_thread(self.render, text)

    def render(self, text: str) -> tuple[bytes, int]:
        if text in self.fixed:
            return self.fixed[text]
        if self.preference and self.preference[0] == text:
            return self.preference[1]
        samples, rate = self.engine.create(text, voice=self.voice, lang="en-us")
        audio = (samples * 32767).astype(np.int16).tobytes(), int(rate)
        if text in PUBLIC_PROMPTS:
            self.fixed[text] = audio
        return audio


@cache
def local_prompts() -> PromptAudio:
    import onnxruntime as rt  # type: ignore[import-untyped]
    from kokoro_onnx import Kokoro
    from pipecat.services.kokoro.tts import KOKORO_CACHE_DIR

    # Leave CPU time for recognition, turn detection and the browser during synthesis.
    settings = rt.SessionOptions()
    settings.intra_op_num_threads = 3
    settings.inter_op_num_threads = 1
    settings.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model = rt.InferenceSession(str(KOKORO_CACHE_DIR / "kokoro-v1.0.onnx"), sess_options=settings)
    engine = Kokoro.from_session(model, str(KOKORO_CACHE_DIR / "voices-v1.0.bin"))
    return PromptAudio(engine, os.getenv("KOKORO_VOICE", "af_heart"))


class LocalVoice(TTSService):
    """Play fixed audio immediately. Keep one context and one playback boundary per desk line."""

    def __init__(self, prompts: PromptAudio) -> None:
        super().__init__(
            sample_rate=24000,
            push_start_frame=True,
            push_stop_frames=True,
            settings=TTSSettings(model="kokoro", voice=prompts.voice, language=None),
        )
        self.prompts = prompts

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        await self.start_tts_usage_metrics(text)
        # Start the apology while Kokoro renders the actual alternatives. Never split a
        # confirmation or read-back: a partial rendering must not count as a complete offer.
        prefix = lines.UNAVAILABLE + " "
        parts = [text]
        if text.startswith(prefix):
            first, between, second = text[len(prefix) :].partition(", or ")
            parts = (
                [lines.UNAVAILABLE, first + ",", "or " + second] if between else [lines.UNAVAILABLE, first]
            )
        try:
            for part in parts:
                sound = self.prompts.fixed.get(part) or await asyncio.to_thread(self.prompts.render, part)
                await self.stop_ttfb_metrics()
                yield TTSAudioRawFrame(sound[0], sound[1], 1, context_id=context_id)
        except Exception as exc:
            yield ErrorFrame(error=f"Local speech failed: {type(exc).__name__}")
        finally:
            await self.stop_ttfb_metrics()


class Silence(TTSService):
    """Takes as long as speaking would (scaled down), so timing rules are still exercised."""

    SECONDS_PER_WORD = 0.03

    def __init__(self) -> None:
        settings = TTSSettings(model=None, voice=None, language=None)
        super().__init__(sample_rate=16000, push_start_frame=True, push_stop_frames=True, settings=settings)

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        samples = int(16000 * self.SECONDS_PER_WORD * len(text.split()))
        yield TTSAudioRawFrame(b"\0\0" * samples, 16000, 1, context_id=context_id)


@cache
def share_small_models() -> None:
    """Every call loads its own copy of the two models that tell when somebody is speaking and when they are done. That
    is 40 MB a call, and the memory does not come back. They keep nothing about a call, so one copy each will do."""
    import onnxruntime

    onnxruntime.disable_telemetry_events()  # it would tell its makers about every model that is loaded
    load, loaded = onnxruntime.InferenceSession, dict[str, object]()

    def shared(path: object, *args: object, **kwargs: object) -> object:
        if str(path) not in loaded:
            loaded[str(path)] = load(path, *args, **kwargs)
        return loaded[str(path)]

    onnxruntime.InferenceSession = shared
    # Load them now, and not while the first caller waits.
    from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    LocalSmartTurnAnalyzerV3()
    SileroVADAnalyzer()


@cache
def share_kokoro() -> None:
    """The stock service loads its 300 MB model again for every call, and memory only goes up."""
    from pipecat.services.kokoro import tts

    tts.Kokoro = cache(tts.Kokoro)  # type: ignore[assignment,attr-defined]


def fetch_models(whisper: bool = False) -> None:
    """What SPEECH=local needs, once. Before the first call, because a 1 GB download during one is a dead line."""
    if whisper and not WHISPER_FOLDER.exists():
        print(f"Downloading Whisper (1.6 GB, once) to {MODELS} ...", flush=True)
        from huggingface_hub import snapshot_download

        MODELS.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=MODELS) as half:
            snapshot_download(repo_id=WHISPER, local_dir=Path(half) / WHISPER_FOLDER.name)
            (Path(half) / WHISPER_FOLDER.name).rename(WHISPER_FOLDER)  # only once all of it is there
    from pipecat.services.kokoro import tts

    voice = [tts.KOKORO_CACHE_DIR / file for file in ("kokoro-v1.0.onnx", "voices-v1.0.bin")]
    if not all(file.exists() for file in voice):
        print("Downloading the local voice (350 MB, once) ...", flush=True)
        tts._ensure_model_files(*voice)
    if not whisper:
        _fetch_ears(PARAKEET, "480 MB")
    _fetch_ears(MOONSHINE, "250 MB")


def _fetch_ears(name: str, size: str) -> None:
    if (MODELS / name).exists():
        return
    print(f"Downloading the local ears ({size}, once) to {MODELS} ...", flush=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{name}.tar.bz2"
    with tempfile.TemporaryDirectory(dir=MODELS) as half:
        archive = Path(half) / "archive"
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as reply:
            reply.raise_for_status()
            with open(archive, "wb") as file:
                for piece in reply.iter_bytes():
                    file.write(piece)
        with tarfile.open(archive) as tar:
            tar.extractall(half, filter="data")
        (Path(half) / name).rename(MODELS / name)  # only once all of it is there


@cache
def load_parakeet():  # type: ignore[no-untyped-def]
    import sherpa_onnx  # type: ignore[import-untyped]

    _fetch_ears(PARAKEET, "480 MB")
    names = {part: f"{part}.int8.onnx" for part in ("encoder", "decoder", "joiner")} | {
        "tokens": "tokens.txt"
    }
    paths = {part: str(MODELS / PARAKEET / file) for part, file in names.items()}
    return sherpa_onnx.OfflineRecognizer.from_transducer(**paths, num_threads=2, model_type="nemo_transducer")


@cache
def load_moonshine():  # type: ignore[no-untyped-def]
    import sherpa_onnx

    _fetch_ears(MOONSHINE, "250 MB")
    files = {
        "preprocessor": "preprocess.onnx",
        "encoder": "encode.int8.onnx",
        "uncached_decoder": "uncached_decode.int8.onnx",
        "cached_decoder": "cached_decode.int8.onnx",
        "tokens": "tokens.txt",
    }
    paths = {name: str(MODELS / MOONSHINE / file) for name, file in files.items()}
    return sherpa_onnx.OfflineRecognizer.from_moonshine(**paths, num_threads=2)


@cache
def load_whisper() -> None:
    """Loaded once and shared by every call. The first sound it hears is slow, so it hears a second of silence now."""
    import mlx_whisper  # type: ignore[import-untyped,import-not-found,unused-ignore]  # Apple Silicon only

    fetch_models(whisper=True)
    with WhisperEars._one_at_a_time:
        mlx_whisper.transcribe(
            np.zeros(16000, np.float32), path_or_hf_repo=str(WHISPER_FOLDER), language="en"
        )


def ready_ears() -> None:
    """Now, and not while the first caller waits."""
    if speech(os.environ) in ("local", "whisper"):
        (WhisperEars if speech(os.environ) == "whisper" else LocalEars).ready()
        # Synthesize these once on startup instead of while the first caller waits.
        prompts = local_prompts()
        for key in (
            "greeting", "found", "need_identity", "need_birth_date", "no_match", "clarify_last",
            "new_patient", "spell_first", "spell_first_again", "spell_last", "spell_last_again",
            "need_phone", "shall_i", "sending", "emergency", "crisis",
        ):  # fmt: skip
            prompts.render(lines.FIXED[key])
        prompts.render(lines.UNAVAILABLE)
