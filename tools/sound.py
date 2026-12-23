"""Small helpers for call recordings: read them, find the stretches of speech, and write out what was said."""

import wave
from pathlib import Path

import numpy as np

Samples = np.ndarray


def read(path: Path) -> tuple[Samples, int]:
    """Samples as rows, one column per speaker: the caller first, then the agent."""
    with wave.open(str(path)) as file:
        raw = np.frombuffer(file.readframes(file.getnframes()), dtype=np.int16)
        return raw.reshape(-1, file.getnchannels()), file.getframerate()


def write(path: Path, samples: Samples, rate: int) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(samples.astype(np.int16).tobytes())


def at_16k(samples: Samples, rate: int) -> Samples:
    """What the bot's ears expect. Sent at any other rate, a voice comes out too slow or too fast."""
    return np.interp(np.arange(0, len(samples), rate / 16000), np.arange(len(samples)), samples)


def speech(samples: Samples, rate: int, gap: float = 0.5, loud: float = 300) -> list[tuple[int, int]]:
    """Where somebody is speaking, as (start, end) in samples. Pauses shorter than the gap do not split it."""
    step = rate // 50  # 20 ms
    frames = samples[: len(samples) // step * step].reshape(-1, step).astype(np.float32)
    active = np.flatnonzero(np.sqrt((frames**2).mean(axis=1)) > loud)
    if not len(active):
        return []
    breaks = np.flatnonzero(np.diff(active) > gap * 50) + 1
    return [(int(run[0]) * step, (int(run[-1]) + 1) * step) for run in np.split(active, breaks)]


def transcribe(samples: Samples, rate: int) -> str:
    """What a speech model hears, on this machine, with no key."""
    from server.speech import load_moonshine

    model, heard = load_moonshine(), []
    for start, end in speech(samples, rate):
        for at in range(start, end, rate * 20):  # it was trained on short clips
            stream = model.create_stream()
            stream.accept_waveform(16000, at_16k(samples[at : min(at + rate * 20, end)], rate) / 32768)
            model.decode_stream(stream)
            heard.append(str(stream.result.text).strip())
    return " ".join(heard)
