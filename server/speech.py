"""Ears and voices to choose from. SPEECH picks one:

deepgram  hosted, better with accents and noise. Needs DEEPGRAM_API_KEY. Use it for the 20 calls.
local     free, on this machine, no key. Downloads about 600 MB once. Good for development.
whisper   local, but the ears are Whisper: much better with names that are not English. Apple Silicon only.
          Downloads 1.6 GB more, once.
silent    no ears, and a voice that is only silence of the right length. For the text-mode tests.
"""

import asyncio
import os
import re
import tarfile
import tempfile
import threading
from collections.abc import AsyncGenerator
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from pipecat.frames.frames import Frame, TranscriptionFrame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.time import time_now_iso8601

from server.config import speech

MODELS = Path(os.getenv("MODELS_DIR", Path(__file__).parent.parent / "models"))
MOONSHINE = "sherpa-onnx-moonshine-base-en-int8"
MOONSHINE_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MOONSHINE}.tar.bz2"
WHISPER = os.getenv("WHISPER_MODEL", "mlx-community/whisper-large-v3-turbo")
WHISPER_FOLDER = MODELS / WHISPER.rsplit("/", 1)[-1]


def talking_speed() -> float:
    """Times faster than a person. The silent voice is, so that the tests do not take all day."""
    return 10.0 if speech(os.environ) == "silent" else 1.0


def ears_and_voice() -> tuple[FrameProcessor | None, TTSService]:
    if speech(os.environ) == "silent":
        return None, Silence()
    if speech(os.environ) in ("local", "whisper"):
        share_kokoro()
        from pipecat.services.kokoro.tts import KokoroTTSService

        voice = KokoroTTSService.Settings(voice=os.getenv("KOKORO_VOICE", "af_heart"))
        hearing: LocalEars = WhisperEars() if speech(os.environ) == "whisper" else LocalEars()
        return hearing, KokoroTTSService(settings=voice)
    from pipecat.services.deepgram.stt import DeepgramSTTService
    from pipecat.services.deepgram.tts import DeepgramTTSService

    key = os.getenv("DEEPGRAM_API_KEY", "")
    url = (
        os.getenv("DEEPGRAM_URL") or "wss://api.deepgram.com"
    )  # evals/stand_in_speech.py, or their EU address
    aura = DeepgramTTSService.Settings(voice=os.getenv("DEEPGRAM_VOICE", "aura-2-helena-en"))
    ears = DeepgramSTTService(api_key=key, base_url=url)
    return ears, DeepgramTTSService(api_key=key, base_url=url, settings=aura)


class LocalEars(SegmentedSTTService):
    """Moonshine, a small speech model that runs on the CPU. Hears each stretch of speech when it ends."""

    wants_wav_segments = False
    segment_sample_rate = 16000

    def __init__(self) -> None:
        super().__init__(settings=STTSettings(model=MOONSHINE, language=None))
        self._model = load_moonshine()

    def _hear(self, audio: bytes) -> str:
        """A short "yes" after a second of silence comes out as nothing at all, so the silence goes first."""
        sound = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768
        loudness = np.abs(sound[: len(sound) // 320 * 320]).reshape(-1, 320).max(axis=1)  # 20 ms at a time
        first = int(np.argmax(loudness > 0.1 * loudness.max(initial=0.0))) if len(loudness) else 0
        stream = self._model.create_stream()
        stream.accept_waveform(16000, sound[max(0, first - 10) * 320 :])
        self._model.decode_stream(stream)
        return str(stream.result.text).strip()

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if text := await asyncio.to_thread(self._hear, audio):
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601())


class WhisperEars(LocalEars):
    """Whisper, on the graphics chip of an Apple Silicon Mac. It learned from far more voices than Moonshine did.

    Not the framework's own Whisper service: that one writes every word the caller says into the log (R9).
    It hears "Thank you." in noise, so Moonshine is asked too whenever that is all it heard.
    """

    _one_at_a_time = threading.Lock()  # one model for every call, and its graphics chip

    def __init__(self) -> None:
        SegmentedSTTService.__init__(self, settings=STTSettings(model=WHISPER, language=None))
        load_whisper()
        self._model = load_moonshine()  # the second opinion

    def _hear(self, audio: bytes) -> str:
        import mlx_whisper  # type: ignore[import-untyped,import-not-found,unused-ignore]  # Apple Silicon only

        sound = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768
        with self._one_at_a_time:
            result = mlx_whisper.transcribe(
                sound,
                path_or_hf_repo=str(WHISPER_FOLDER),
                language="en",
                temperature=0.0,  # no second, more inventive guess when the first one is unsure
                condition_on_previous_text=False,
            )
        heard = heard_in(result)
        return "" if phantom(heard) and not super()._hear(audio) else heard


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


PHANTOMS = re.compile(
    r"(thank you( very much| for watching)?|thanks( for watching)?|you|bye)[.!]?", re.IGNORECASE
)


def phantom(words: str) -> bool:
    """What Whisper says when nobody spoke, and nothing more. In silence, its no-speech score stays at 0."""
    return bool(PHANTOMS.fullmatch(words.strip()))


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
    import onnxruntime  # type: ignore[import-untyped]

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
    """What SPEECH=local needs, once. Before the first call, because a 600 MB download during one is a dead line."""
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
    if not (MODELS / MOONSHINE).exists():
        print(f"Downloading the local ears (250 MB, once) to {MODELS} ...", flush=True)
        MODELS.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=MODELS) as half:
            archive = Path(half) / "archive"
            with httpx.stream("GET", MOONSHINE_URL, follow_redirects=True, timeout=60) as reply:
                reply.raise_for_status()
                with open(archive, "wb") as file:
                    for piece in reply.iter_bytes():
                        file.write(piece)
            with tarfile.open(archive) as tar:
                tar.extractall(half, filter="data")
            (Path(half) / MOONSHINE).rename(MODELS / MOONSHINE)  # only once all of it is there


@cache
def load_moonshine():  # type: ignore[no-untyped-def]
    """Loaded once and shared by every call."""
    import sherpa_onnx  # type: ignore[import-untyped]

    fetch_models()
    folder = MODELS / MOONSHINE
    files = {
        "preprocessor": "preprocess.onnx",
        "encoder": "encode.int8.onnx",
        "uncached_decoder": "uncached_decode.int8.onnx",
        "cached_decoder": "cached_decode.int8.onnx",
        "tokens": "tokens.txt",
    }
    paths = {name: str(folder / file) for name, file in files.items()}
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
    if speech(os.environ) == "whisper":
        load_whisper()
