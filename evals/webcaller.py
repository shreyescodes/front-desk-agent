"""A caller without a browser: rings a running copy the way the page does, over WebRTC, and listens.

tools/check.py uses it on a copy on the internet, evals/load.py uses many of them at once.
"""

import asyncio
import json
import time
from fractions import Fraction
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import numpy as np
from aiortc import (
    MediaStreamTrack,
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)
from av import AudioFrame

RATE, PIECE = 48000, 960  # 20 ms
QUIET = 200  # out of 32,767. Below this, nobody hears anything


class Voice(MediaStreamTrack):
    """The caller's microphone: silence, until there is something to say."""

    kind = "audio"

    def __init__(self) -> None:
        super().__init__()
        self._rest = np.zeros(0, np.int16)
        self._at, self._began = 0, 0.0
        self.stopped_talking = 0.0

    def say(self, sound: np.ndarray) -> float:
        """Returns how many seconds it takes."""
        self._rest = np.concatenate([self._rest, sound])
        self.stopped_talking = 0.0
        return len(self._rest) / RATE

    async def recv(self) -> AudioFrame:
        self._began = self._began or time.monotonic()
        self._at += PIECE
        await asyncio.sleep(max(0.0, self._began + self._at / RATE - time.monotonic()))
        piece, self._rest = self._rest[:PIECE], self._rest[PIECE:]
        if len(piece) and not len(self._rest):
            self.stopped_talking = time.monotonic()
        frame = AudioFrame.from_ndarray(np.pad(piece, (0, PIECE - len(piece))).reshape(1, -1), layout="mono")
        frame.sample_rate, frame.pts, frame.time_base = RATE, self._at, Fraction(1, RATE)
        return frame


class WebCaller:
    def __init__(self, link: str) -> None:
        """link: what a visitor gets, with the key in it if there is one."""
        parts = urlsplit(link)
        self.key = parse_qs(parts.query).get("key", [""])[0]
        self.http = httpx.AsyncClient(
            base_url=f"{parts.scheme}://{parts.netloc}", timeout=30, follow_redirects=True
        )
        self.voice = Voice()
        self.said: list[str] = []  # the names of the agent's lines, in order
        self.heard: list[str] = []
        self.sound: list[tuple[float, bool]] = []  # when a piece of sound came, and whether it was loud
        self.call_id = ""
        self.me: dict[str, Any] = {}
        self._pc = RTCPeerConnection()
        self._listening: asyncio.Task[None] | None = None

    async def open(self) -> None:
        if self.key:
            (await self.http.get("/", params={"key": self.key})).raise_for_status()
            # A copy on this machine has no https, and sets the cookie for whoever asked: both are fine.
        self.me = (await self.http.get("/api/me")).raise_for_status().json()

    async def ring(self) -> httpx.Response:
        relays = (await self.http.get("/api/relays")).raise_for_status().json()
        servers = [
            RTCIceServer(urls=r["urls"], username=r.get("username"), credential=r.get("credential"))
            for r in relays
        ]
        self._pc = pc = RTCPeerConnection(RTCConfiguration(iceServers=servers))
        pc.addTrack(self.voice)
        wire = pc.createDataChannel("chat")

        @pc.on("track")
        def on_track(track: MediaStreamTrack) -> None:
            self._listening = asyncio.create_task(self._listen(track))

        @wire.on("open")
        def on_open() -> None:
            about = {"version": "2.5.0", "about": {"library": "webcaller"}}
            wire.send(json.dumps({"label": "rtvi-ai", "type": "client-ready", "id": "1", "data": about}))
            self._pinging = asyncio.create_task(self._ping(wire))

        @wire.on("message")
        def on_message(message: str) -> None:
            if not message.startswith("{"):
                return
            data = json.loads(message).get("data")
            if isinstance(data, dict):
                self.said += [data["said"]] if "said" in data else []
                self.heard += [data["heard"]] if "heard" in data else []

        await pc.setLocalDescription(await pc.createOffer())
        offer = {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
        reply = await self.http.post("/api/calls", json=offer)
        if reply.is_success:
            answer = reply.json()
            self.call_id = answer["call"]
            await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        return reply

    async def _ping(self, wire: Any) -> None:
        while wire.readyState == "open":
            wire.send("ping")
            await asyncio.sleep(1)

    async def _listen(self, track: MediaStreamTrack) -> None:
        while True:
            try:
                frame = await track.recv()
            except Exception:  # the line is dead
                return
            loud = int(np.abs(frame.to_ndarray()).max(initial=0)) > QUIET
            self.sound.append((time.monotonic(), loud))

    @property
    def connected(self) -> bool:
        return bool(self._pc.connectionState == "connected")

    @property
    def over(self) -> bool:
        return self._pc.connectionState in ("closed", "failed", "disconnected")

    def loud_seconds(self) -> float:
        return sum(0.02 for _, loud in self.sound if loud)

    async def until(self, what: Any, seconds: float) -> bool:
        """Wait for something to become true. False if it did not in time."""
        end = time.monotonic() + seconds
        while not what():
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.02)
        return True

    async def quiet(self, seconds: float = 0.8, at_most: float = 30) -> None:
        """Until the agent has stopped talking for this long."""

        def silent() -> bool:
            last = next((at for at, loud in reversed(self.sound) if loud), 0.0)
            return bool(last) and time.monotonic() - last > seconds

        await self.until(silent, at_most)

    async def hang_up(self) -> None:
        await self._pc.close()

    async def close(self) -> None:
        await self.hang_up()
        await self.http.aclose()
