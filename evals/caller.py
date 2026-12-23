"""Two callers that phone the bot like anybody else, over its websocket.

Caller has a goal card: what to say when asked for something. It reacts to the line it hears, so the same
card works whichever way the conversation goes. A script with fixed turns breaks as soon as a model asks
one question more than the person who wrote it expected.

Tape plays a recording of a real caller: the same voice, the same pauses, the same reaction times.
"""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import numpy as np
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

BOT = "ws://127.0.0.1:8104/ws"
Card = Mapping[str, str | Sequence[str]]  # the line heard -> what to say, or what to say each time


def message(kind: str, data: dict[str, Any]) -> str:
    return json.dumps({"label": "rtvi-ai", "type": kind, "id": kind, "data": data})


@asynccontextmanager
async def dial() -> AsyncIterator[ClientConnection]:
    async with connect(BOT, max_size=None) as line:
        await line.send(message("client-message", {"t": "eval-connect", "d": {"skip_tts": False}}))
        await line.send(
            message("client-ready", {"version": "2.5.0", "about": {"library": "frontdesk-evals"}})
        )
        yield line


class Caller:
    def __init__(self, card: Card) -> None:
        self._card = {key: [says] if isinstance(says, str) else list(says) for key, says in card.items()}
        self.log: list[str] = []
        self.call_id = ""
        self.waits: list[float] = []  # seconds from the caller's last word to the start of the reply
        self.stuck = False

    async def call(self, patience: float = 20.0, one_reply: bool = False) -> None:
        """Talk until the agent hangs up, the card is used up, or nothing happens for a while.

        one_reply: say the first thing on the card, listen to the answer and hang up.
        """
        question, heard_it_all, asked_at = "", False, 0.0
        now = asyncio.get_running_loop().time
        try:
            async with dial() as line, asyncio.timeout(patience) as limit:
                async for raw in line:
                    got = json.loads(raw)
                    if got["type"] == "server-message" and (key := got["data"].get("said")):
                        self.log.append(f"agent: {key}")
                        self.call_id = got["data"]["call"]
                        limit.reschedule(now() + patience)
                        if asked_at:
                            self.waits.append(now() - asked_at)
                            asked_at = 0.0
                            if one_reply:
                                return
                        question = key if key in self._card else question
                        heard_it_all = heard_it_all and key != "read_back"
                    elif got["type"] == "server-message" and got["data"].get("heard") == "read_back":
                        heard_it_all = True
                    elif got["type"] == "bot-stopped-speaking" and question:
                        if question == "shall_i" and not heard_it_all:
                            continue
                        question, answer = "", self._answer(question)
                        if answer is None:
                            return
                        self.log.append(f"caller: {answer}")
                        await line.send(message("send-text", {"content": answer, "options": {"run_immediately": True}}))  # fmt: skip
                        asked_at = now()
        except TimeoutError:
            self.stuck = True
        except ConnectionClosed:
            pass

    def _answer(self, question: str) -> str | None:
        """The last thing on the list is repeated twice more before the caller gives up."""
        says = self._card[question]
        if len(says) > 1:
            return says.pop(0)
        given_up = sum(entry == f"caller: {says[0]}" for entry in self.log) > 2
        return None if given_up or not says[0] else says[0]


@dataclass
class Clip:
    samples: np.ndarray  # one channel, 16,000 a second
    wait: float  # how long they let the agent's silence last before they spoke
    over: float | None = None  # or: how far into the agent's line they started talking


class Tape:
    def __init__(self, clips: list[Clip]) -> None:
        self._clips = clips
        self._to_play: list[bytes] = []
        self.log: list[str] = []
        self.call_id = ""

    async def call(self, patience: float = 30.0) -> None:
        """Play every clip at its moment, then stay on the line until the agent has nothing more to say."""
        self._spoke, self._speaking, self._changed = False, False, 0.0
        try:
            async with dial() as line, asyncio.TaskGroup() as jobs:
                microphone = jobs.create_task(self._microphone(line))
                ears = jobs.create_task(self._ears(line))
                for clip in self._clips:
                    if clip.over is not None:
                        await self._until(
                            lambda c: self._speaking and self._since() >= (c.over or 0), clip, patience
                        )
                    else:
                        await self._until(
                            lambda c: self._spoke and not self._speaking and self._since() >= c.wait,
                            clip,
                            patience,
                        )
                    self._spoke = False
                    step = 640  # bytes in 20 ms
                    raw = clip.samples.astype(np.int16).tobytes()
                    self._to_play = [
                        raw[at : at + step].ljust(step, b"\0") for at in range(0, len(raw), step)
                    ]
                    while self._to_play:
                        await asyncio.sleep(0.02)
                await self._until(
                    lambda c: self._spoke and not self._speaking and self._since() >= 4,
                    self._clips[-1],
                    patience,
                )
                microphone.cancel()
                ears.cancel()
        except* ConnectionClosed:
            pass

    def _since(self) -> float:
        return asyncio.get_running_loop().time() - self._changed

    async def _until(self, ready: Any, clip: Clip, patience: float) -> None:
        for _ in range(int(patience / 0.02)):
            if ready(clip):
                return
            await asyncio.sleep(0.02)

    async def _microphone(self, line: ClientConnection) -> None:
        """A live microphone never stops: silence is sent too, or the bot could not tell that a turn is over."""
        silence, now = b"\0" * 640, asyncio.get_running_loop().time
        due = now()
        while True:
            chunk = self._to_play.pop(0) if self._to_play else silence
            data = {
                "base64Audio": base64.b64encode(chunk).decode(),
                "sampleRate": 16000,
                "numChannels": 1,
            }
            await line.send(message("raw-audio", data))
            due += 0.02
            await asyncio.sleep(max(0.0, due - now()))

    async def _ears(self, line: ClientConnection) -> None:
        async for raw in line:
            got = json.loads(raw)
            if got["type"] == "server-message" and (key := got["data"].get("said")):
                self.log.append(key)
                self.call_id = got["data"]["call"]
            elif got["type"] in ("bot-started-speaking", "bot-stopped-speaking"):
                self._speaking = got["type"] == "bot-started-speaking"
                self._spoke = self._spoke or self._speaking
                self._changed = asyncio.get_running_loop().time()
        raise ConnectionClosed(None, None)
