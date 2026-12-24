"""Start everything on this machine, for a call in the browser. Ctrl-C stops all of it.

tools/serve.py is the same for a server on the internet, with keys, limits and restarts.

uv run python -m tools.up               the model and the speech in server/.env
uv run python -m tools.up --stand-in    no keys: a rule-based stand-in model, and speech on this machine
uv run python -m tools.up --hostile     the same, with the model that lies in every turn

SPEECH=whisper in front of any of these hears with Whisper. Apple Silicon only.
"""

import os
import signal
import socket
import subprocess
import sys
import time

from evals.stack import wait_for
from server import config, speech
from server.config import CLINIC_DB, FRONTDESK_DB
from server.door import PAGE
from tools.db import ensure


def main() -> int:
    env = os.environ | {"FRONTDESK_DB": FRONTDESK_DB, "CLINIC_DB": CLINIC_DB}
    stand_in = "hostile" if "--hostile" in sys.argv else "careful" if "--stand-in" in sys.argv else ""
    if stand_in:
        url = "http://127.0.0.1:8003/v1"
        ears = "whisper" if env.get("SPEECH") == "whisper" else "local"  # both on this machine, with no key
        env |= {"OPENAI_BASE_URL": url, "OPENAI_MODEL": stand_in, "OPENAI_API_KEY": "none", "SPEECH": ears}
    elif not env.get("OPENAI_API_KEY"):
        sys.exit("No OPENAI_API_KEY in server/.env. Fill it in, or run `make demo`, which needs no keys.")

    def web(app: str, port: int) -> list[str]:
        return [sys.executable, "-m", "uvicorn", app, "--port", str(port), "--log-level", "warning"]

    commands = {
        8001: web("clinic.app:app", 8001),
        7860: web("server.line:app", 7860),
        3000: web("server.backoffice:app", 3000),
    }
    if stand_in:
        commands[8003] = web("evals.stand_in:app", 8003)
    if not PAGE.exists():
        sys.exit("The page has not been built. Run `make setup` first.")
    if busy := [port for port in commands if in_use(port)]:
        sys.exit(f"Something is already using port {', '.join(map(str, busy))}. Stop it and try again.")
    for database in (FRONTDESK_DB, CLINIC_DB):
        ensure(database)

    if config.speech(env) in ("local", "whisper"):
        speech.fetch_models(whisper=config.speech(env) == "whisper")

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # `kill` cleans up as well as Ctrl-C does
    running = {
        port: subprocess.Popen(command, env=env, start_new_session=True) for port, command in commands.items()
    }
    try:
        for port in running:
            wait_for(f"http://127.0.0.1:{port}/", 90)
        print('\n  Open http://localhost:3000, put on headphones and press "Call the front desk".')
        print("  The page says who you are for this call.\n")
        while True:
            time.sleep(0.5)
            for port, process in running.items():
                if process.poll() is not None:
                    print(f"The service on port {port} stopped: {' '.join(process.args[2:])}")
                    return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for how in (signal.SIGTERM, signal.SIGKILL):  # the clinic may be holding a request on purpose
            for process in running.values():
                if process.poll() is None:
                    os.killpg(process.pid, how)
            until = time.time() + 3
            while time.time() < until and any(p.poll() is None for p in running.values()):
                time.sleep(0.05)


def in_use(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    sys.exit(main())
