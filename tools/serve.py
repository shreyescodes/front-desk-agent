"""Runs the whole thing in one container: the clinic, the bot, and the back office, which is the only one on the network.

If the bot dies, it is started again, and the back office finishes what it left behind. If one of the others dies,
everything stops, and the host starts a new container. When the host asks us to stop, the bot goes first and may
finish its calls, so a deploy does not cut anybody off.
"""

import logging
import os
import signal
import subprocess
import sys
import time

from core.policy import LONGEST_CALL
from server import config
from server.cost import AT_WORST, dollars
from tools.db import ensure

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(name)s - %(message)s")
log = logging.getLogger("frontdesk.serve")
LAST_CALLS = (
    LONGEST_CALL + 60
)  # seconds for the bot to finish. Tell the host to wait a little longer than this


def web(app: str, host: str, port: int) -> list[str]:
    return [
        *(sys.executable, "-m", "uvicorn", app, "--host", host, "--port", str(port)),
        *("--log-level", "warning", "--no-access-log", "--no-server-header"),
    ]


def missing() -> list[str]:
    """What a public copy cannot do without. Better to say so now than on the first call."""
    needs = {
        "GUEST_KEY": "the key in the link for visitors, 16 characters or more",
        "OWNER_KEY": "the key in your own link, a different one",
        "DATABASE_URL": "a Postgres server",
    }
    if not os.getenv("OPENAI_BASE_URL"):
        needs["OPENAI_API_KEY"] = "the language model"
    if config.speech(os.environ) == "deepgram":
        needs["DEEPGRAM_API_KEY"] = "hearing and speaking"
    return [f"  {name}: {why}" for name, why in needs.items() if not os.getenv(name)]


def main() -> int:
    os.environ.setdefault("SPEECH", "deepgram")  # the models for local speech are not in the image
    os.environ.setdefault("RECORDINGS", "")
    os.environ.setdefault("REST", "1")
    if gaps := missing():
        print("This copy cannot start. Set these and try again:", *gaps, sep="\n", file=sys.stderr)
        return 1
    if dollars(config.MODEL, AT_WORST, True) is None:
        log.warning("no price for %s in server/cost.py: every call counts as a dollar", config.MODEL)
    if not config.TURN_KEY_ID:
        log.warning("no TURN_KEY_ID: calls will only work if the browser can reach this machine directly")
    for database in (config.FRONTDESK_DB, config.CLINIC_DB):
        ensure(database)

    env = os.environ | {"FRONTDESK_DB": config.FRONTDESK_DB, "CLINIC_DB": config.CLINIC_DB}
    commands = {
        "clinic": web("clinic.app:app", "127.0.0.1", 8001),
        "bot": web("server.line:app", "127.0.0.1", 7860),
        "office": web("server.backoffice:app", "0.0.0.0", int(os.getenv("PORT", "3000"))),
    }
    if os.getenv("OPENAI_BASE_URL", "").startswith(
        "http://127.0.0.1:8003"
    ):  # to try the image without any keys
        commands["model"] = web("evals.stand_in:app", "127.0.0.1", 8003)
    return Services(commands, env).run()


class Services:
    def __init__(self, commands: dict[str, list[str]], env: dict[str, str]) -> None:
        self._commands, self._env = commands, env
        self._running: dict[str, subprocess.Popen[bytes]] = {}
        self._bot_started: list[float] = []

    def run(self) -> int:
        stop = False

        def asked_to_stop(*_: object) -> None:
            nonlocal stop
            stop = True

        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, asked_to_stop)
        try:
            for name in self._commands:
                self._start(name)
            while not stop:
                time.sleep(0.5)
                for name, process in list(self._running.items()):
                    if process.poll() is not None and not stop and not self._recover(name):
                        return 1
            log.info("stopping: no new calls, and up to %d s for the ones that are on", LAST_CALLS)
            self._stop("bot", LAST_CALLS)
            return 0
        finally:
            for name in self._running:
                self._stop(name, 5)

    def _start(self, name: str) -> None:
        # Its own session, so that Ctrl-C reaches us and not everybody at once.
        self._running[name] = subprocess.Popen(self._commands[name], env=self._env, start_new_session=True)

    def _recover(self, name: str) -> bool:
        log.error("%s stopped with code %s", name, self._running[name].returncode)
        if name != "bot":
            return False
        now = time.monotonic()
        self._bot_started = [at for at in self._bot_started if now - at < 60] + [now]
        if len(self._bot_started) > 5:
            log.error("the bot does not stay up")
            return False
        self._start("bot")
        return True

    def _stop(self, name: str, seconds: float) -> None:
        process = self._running.get(name)
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(seconds)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    sys.exit(main())
