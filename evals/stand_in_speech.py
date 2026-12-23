"""A stand-in for Deepgram, so that the hosted ears and voice can be tested without a key.

It speaks the part of their protocol that Pipecat uses. The ears are the small local model. The voice is a hum of
the right length: nobody can understand it, and the bot cannot tell.

uvicorn evals.stand_in_speech:app --port 8005      and DEEPGRAM_URL=ws://127.0.0.1:8005 for the bot
"""

import asyncio
import json

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from server.speech import LocalEars, load_moonshine

app = FastAPI(title="Stand-in for Deepgram")
A_LETTER = 0.06  # seconds
PAUSE = 0.3  # seconds of silence that end a stretch of speech. Theirs is shorter, and ours only has to work
FIRST_SOUND = 0.2  # seconds until the voice begins, about what theirs takes
hearing = asyncio.Semaphore(1)  # one at a time, so that a busy machine is slow and not swamped


class Ears(LocalEars):
    def __init__(self) -> None:  # only the model, without the framework around it
        self._model = load_moonshine()


@app.websocket("/v1/listen")
async def listen(line: WebSocket) -> None:
    await line.accept()
    ears, rate = Ears(), int(line.query_params["sample_rate"])
    speech, quiet = bytearray(), 0.0

    async def write_down(finalize: bool) -> None:
        nonlocal quiet
        sound, quiet = bytes(speech), 0.0
        speech.clear()
        text = ""
        if len(sound) > rate // 5:
            async with hearing:
                text = await asyncio.to_thread(ears._hear, to_16k(sound, rate))
        if text or finalize:
            found = {"alternatives": [{"transcript": text, "confidence": 0.9, "words": []}]}
            reply = {"type": "Results", "is_final": True, "from_finalize": finalize, "channel": found}
            await line.send_text(json.dumps(reply))

    try:
        while True:
            message = await line.receive()
            if message["type"] == "websocket.disconnect":
                return
            if sound := message.get("bytes"):
                loud = np.abs(np.frombuffer(sound, np.int16)).max(initial=0) > 500
                quiet = 0.0 if loud else quiet + len(sound) / 2 / rate
                if loud or speech:
                    speech += sound
                if speech and quiet > PAUSE:
                    await write_down(False)
            elif text := message.get("text"):
                asked = json.loads(text)["type"]
                if asked == "Finalize":
                    await write_down(True)
                elif asked == "CloseStream":
                    return await line.close()
    except WebSocketDisconnect:
        return


def to_16k(sound: bytes, rate: int) -> bytes:
    samples = np.frombuffer(sound, np.int16)
    at = np.arange(0, len(samples), rate / 16000)
    return np.interp(at, np.arange(len(samples)), samples).astype(np.int16).tobytes()


@app.websocket("/v1/speak")
async def speak(line: WebSocket) -> None:
    await line.accept()
    rate, text = int(line.query_params["sample_rate"]), ""
    try:
        while True:
            message = json.loads(await line.receive_text())
            if message["type"] == "Speak":
                text += message["text"]
            elif message["type"] == "Clear":
                text = ""
                await line.send_text(json.dumps({"type": "Cleared", "sequence_id": 0}))
            elif message["type"] == "Flush":
                await asyncio.sleep(FIRST_SOUND)
                at = np.arange(int(len(text) * A_LETTER * rate)) / rate
                hum = (6000 * np.sin(2 * np.pi * 140 * at)).astype(np.int16).tobytes()
                for i in range(0, len(hum), rate // 5):  # a tenth of a second each, much faster than it plays
                    await line.send_bytes(hum[i : i + rate // 5])
                await line.send_text(json.dumps({"type": "Flushed", "sequence_id": 0}))
                text = ""
            elif message["type"] == "Close":
                return await line.close()
    except WebSocketDisconnect:
        return
