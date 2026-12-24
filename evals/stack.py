"""The whole system on spare ports with throwaway databases: clinic, back office, stand-in model, bot."""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import TracebackType
from typing import Any

import httpx
import psycopg
import yaml
from loguru import logger
from pipecat.evals.scenario import EvalScenarioFile
from pipecat.evals.script_session import EvalScriptSession
from pipecat.evals.session import EvalSessionParams

from server.config import PG, speech
from server.phone import REPORTED
from server.speech import fetch_models
from tools.db import drop, ensure

CLINIC, BACKOFFICE, MODEL = (f"http://127.0.0.1:{port}" for port in (8101, 8102, 8103))
BOT_PORT = "8104"
logger.remove()  # the framework's own chatter on the caller's side. What the bot says goes to reports/runs/
LOGS = Path("reports/runs")
NO_MODEL = "the language model did not answer"  # what the front desk is told. Why is in reports/runs/bot.log


class Stack:
    def __init__(self, model: str | None, speech: str = "silent", **env: str) -> None:
        """model: 'careful' or 'hostile' for a stand-in, None for the real one in server/.env."""
        if not model and not os.getenv("OPENAI_API_KEY"):
            sys.exit("No OPENAI_API_KEY in server/.env. Fill it in, or add --stand-in, which needs no keys.")
        self.databases = [f"{PG}/frontdesk_eval", f"{PG}/clinic_eval"]
        self.env = os.environ | {
            "FRONTDESK_DB": self.databases[0], "CLINIC_DB": self.databases[1], "CLINIC_URL": CLINIC,
            "RECONCILE_EVERY": "0.5", "SPEECH": speech, "RECORDINGS": "",
        } | env  # fmt: skip
        if model:
            self.env |= {
                "OPENAI_BASE_URL": f"{MODEL}/v1",
                "OPENAI_MODEL": model,
                "OPENAI_API_KEY": "none",
            }
        self.stand_in = bool(model)
        self.running: dict[str, subprocess.Popen[bytes]] = {}
        self.clinic = httpx.Client(base_url=CLINIC, timeout=10)
        self.backoffice = httpx.Client(base_url=f"{BACKOFFICE}/api", timeout=10)

    def __enter__(self) -> "Stack":
        if speech(self.env) in ("local", "whisper"):
            fetch_models(whisper=speech(self.env) == "whisper")
        LOGS.mkdir(parents=True, exist_ok=True)
        for old in LOGS.glob("*.log"):
            old.unlink()  # what we count and search in the logs must come from this run
        for url in self.databases:
            drop(url)
            ensure(url)
        self._start("clinic", "uvicorn", "clinic.app:app", "--port", "8101")
        self._start("backoffice", "uvicorn", "server.backoffice:app", "--port", "8102")
        if self.stand_in:
            self._start("model", "uvicorn", "evals.stand_in:app", "--port", "8103")
        wait_for(f"{CLINIC}/doctors")
        wait_for(f"{BACKOFFICE}/api/calls")
        self.start_bot()
        return self

    def __exit__(self, *_: type[BaseException] | BaseException | TracebackType | None) -> None:
        for process in self.running.values():
            process.kill()
            process.wait()

    def _start(self, name: str, module: str, *args: str) -> None:
        log = open(LOGS / f"{name}.log", "ab")
        command = [sys.executable, "-m", module, *args]
        self.running[name] = subprocess.Popen(command, env=self.env, stdout=log, stderr=log)

    def start_bot(self) -> None:
        self._start("bot", "server.bot", "--port", BOT_PORT)
        wait_for(f"http://127.0.0.1:{BOT_PORT}/", 60)

    def kill_bot(self) -> None:
        """kill -9: no goodbye, no cleanup."""
        self.running["bot"].kill()
        self.running["bot"].wait()

    async def talk(
        self, name: str, turns: list[dict[str, Any]], user: dict[str, Any] | None = None, **options: Any
    ) -> Any:
        """Run one conversation through Pipecat Evals, written as in a scenario file."""
        with tempfile.NamedTemporaryFile("w", suffix=".yaml") as file:
            yaml.safe_dump(
                {"name": "evals", "user": user or {}, "scenarios": [{"name": name, "turns": turns}]},
                file,
                sort_keys=False,
            )
            file.flush()
            [loaded] = EvalScenarioFile.load(file.name).scenarios
        return await self.play(loaded, **options)

    async def play(self, loaded: Any, timeout: float = 15, **handlers: Any) -> Any:
        params = EvalSessionParams(default_timeout_ms=int(timeout * 1000), function_call_report_level="full")
        session = EvalScriptSession.from_scenario(loaded, f"ws://127.0.0.1:{BOT_PORT}/ws", params=params)
        for event, handler in handlers.items():
            session.add_event_handler(event, handler)
        return await session.run()

    def forget(self) -> None:
        """A clean slate on our side, as /_reset is on the clinic's. For playing the same patient twice."""
        with psycopg.connect(self.databases[0], autocommit=True) as db:
            db.execute("DELETE FROM attempt")

    def appointments(self, patient_id: int) -> list[dict[str, Any]]:
        reply = self.clinic.get("/appointments", params={"patient_id": patient_id})
        return list(reply.raise_for_status().json())

    def latest_call(self) -> dict[str, Any]:
        newest = self.backoffice.get("/calls").json()[0]["id"]
        return dict(self.backoffice.get(f"/calls/{newest}").json())


def wait_for(url: str, seconds: float = 30) -> None:
    until = time.time() + seconds
    while time.time() < until:
        try:
            if httpx.get(url, timeout=1).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.15)
    raise RuntimeError(f"nothing answered at {url}. Look in {LOGS}/")


def said(*keys: str) -> list[dict[str, Any]]:
    """Expect these lines, in this order, and wait until the ones that matter have been heard to the end."""
    out = [{"event": "server_message", "text_contains": f'"said": "{key}",'} for key in keys]
    out += [
        {"event": "server_message", "text_contains": f'"heard": "{key}"'} for key in keys if key in REPORTED
    ]
    return out
