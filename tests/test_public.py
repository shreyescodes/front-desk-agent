"""The copy that strangers can reach: who gets in, what they see, what it may cost, and who hears when it breaks.

The back office under test is the real process, asked over HTTP. The bot, the relay service and the webhook are small
pretend ones in here, so that they can be made to fail.
"""

import asyncio
import base64
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import uvicorn
from fastapi import FastAPI, Request, Response
from psycopg.types.json import Jsonb

from core.store import MIGRATIONS, PgStore
from server import cost
from server.config import PG
from server.records import Limits, Records
from tests.conftest import wait_for
from tools import serve
from tools.db import drop, ensure

OFFICE, OUTSIDE = "http://127.0.0.1:8098", "http://127.0.0.1:8099"
GUEST, OWNER = "the-key-for-visitors", "the-key-for-the-owner"
DB = f"{PG}/frontdesk_public_test"
OFFER = {"sdp": "v=0", "type": "offer"}
NOW = datetime.now(UTC)


class Outside:
    """Everything the back office talks to that is not the clinic."""

    rang: list[dict[str, Any]] = []
    alerts: list[str] = []
    down: set[str] = set()


outside = FastAPI()


@outside.get("/bot/")
async def on_the_line(response: Response) -> list[str]:
    if "bot" in Outside.down:
        response.status_code = 500
    return [call["call_id"] for call in Outside.rang]


@outside.post("/bot/calls")
async def answer(request: Request, response: Response) -> dict[str, str]:
    if "bot cannot answer" in Outside.down:
        response.status_code = 500
    else:
        Outside.rang.append(await request.json())
    return {"sdp": "v=0", "type": "answer"}


@outside.post("/turn/a-key-id/credentials/generate-ice-servers")
async def relays(request: Request, response: Response) -> dict[str, Any]:
    assert request.headers["authorization"] == "Bearer a-token"
    if "turn" in Outside.down:
        response.status_code = 500
    return {
        "iceServers": [
            {"urls": ["turn:relay.example:3478?transport=udp"], "username": "u", "credential": "c"}
        ]
    }


@outside.post("/hook")
async def hook(request: Request, response: Response) -> None:
    if "hook" in Outside.down:
        response.status_code = 500
    else:
        Outside.alerts.append((await request.json())["text"])


def start_office(clinic_url: str, at: str, **env: str) -> "subprocess.Popen[bytes]":
    settings = {
        "FRONTDESK_DB": DB, "CLINIC_URL": clinic_url, "BOT_URL": f"{OUTSIDE}/bot", "ALERT_URL": f"{OUTSIDE}/hook",
        "GUEST_KEY": GUEST, "OWNER_KEY": OWNER, "RECONCILE_EVERY": "0.1", "OPENAI_MODEL": "gpt-6-luna",
        "TURN_API": f"{OUTSIDE}/turn", "TURN_KEY_ID": "a-key-id", "TURN_KEY_TOKEN": "a-token",
    }  # fmt: skip
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "server.backoffice:app",
        "--port",
        at[-4:],
        "--log-level",
        "error",
    ]
    process = subprocess.Popen(command, env=os.environ | settings | env)
    wait_for(f"{at}/health")
    return process


@pytest.fixture(scope="module")
def office(clinic_url: str) -> Iterator[None]:
    drop(DB)
    ensure(DB)
    server = uvicorn.Server(uvicorn.Config(outside, port=8099, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    process = start_office(clinic_url, OFFICE)
    yield
    process.kill()
    process.wait()
    server.should_exit = True


@pytest.fixture(autouse=True)
def clean(request: pytest.FixtureRequest) -> None:
    Outside.rang.clear()
    Outside.alerts.clear()
    Outside.down.clear()
    if "office" in request.fixturenames:
        request.getfixturevalue("office")
        sql("TRUNCATE call, attempt, staff_task, call_event, alert")


def sql(query: str, *args: Any, on: str = DB) -> list[Any]:
    with psycopg.connect(on, autocommit=True) as db:
        cursor = db.execute(query, args)
        return cursor.fetchall() if cursor.description else []


def come_in(key: str, at: str = OFFICE) -> httpx.Client:
    http = httpx.Client(base_url=at, follow_redirects=True, timeout=10)
    assert http.get("/", params={"key": key}).status_code in (200, 404)  # 404: the page is not built here
    http.get("/api/me").raise_for_status()
    return http


def ring(http: httpx.Client) -> str:
    return str(http.post("/api/calls", json=OFFER).raise_for_status().json()["call"])


def soon(what: Any, seconds: float = 5) -> bool:
    until = time.time() + seconds
    while time.time() < until:
        if what():
            return True
        time.sleep(0.05)
    return False


# --- the door ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("office")
class TestDoor:
    def test_nobody_gets_in_without_a_key(self) -> None:
        with httpx.Client(base_url=OFFICE) as http:
            for path in (
                "/",
                "/api/calls",
                "/api/numbers",
                "/?key=",
                "/?key=wrong",
                f"/api/calls?key={GUEST}x",
            ):
                assert http.get(path).status_code == 401, path
            assert http.post("/api/calls", json=OFFER).status_code == 401
            assert not http.cookies
        assert Outside.rang == []

    def test_the_key_leaves_the_address_bar(self) -> None:
        reply = httpx.get(f"{OFFICE}/", params={"key": GUEST})
        assert (reply.status_code, reply.headers["location"]) == (303, "/")
        assert GUEST not in reply.headers["set-cookie"]
        assert {"httponly", "samesite=lax"} <= set(reply.headers["set-cookie"].lower().split("; "))
        assert reply.headers["referrer-policy"] == "no-referrer"

    def test_the_cookie_is_only_sent_over_https_when_there_is_https(self) -> None:
        reply = httpx.get(f"{OFFICE}/", params={"key": GUEST}, headers={"X-Forwarded-Proto": "https"})
        assert "secure" in reply.headers["set-cookie"].lower()

    def test_a_visitor_cannot_make_themselves_the_owner(self) -> None:
        guest = come_in(GUEST)
        body, seal = guest.cookies["visitor"].split(".")
        mine = json.loads(base64.urlsafe_b64decode(body))
        forged = base64.urlsafe_b64encode(json.dumps(mine | {"owner": True, "id": "owner"}).encode()).decode()
        for cookie in (f"{forged}.{seal}", f"{forged}.", forged, "", "."):
            assert httpx.get(f"{OFFICE}/api/calls", cookies={"visitor": cookie}).status_code == 401
        assert guest.get("/api/calls").status_code == 200

    def test_opening_the_link_again_does_not_make_you_somebody_else(self) -> None:
        guest = come_in(GUEST)
        call, me = ring(guest), guest.get("/api/me").json()
        guest.get("/", params={"key": GUEST})
        assert guest.get("/api/me").json() == me
        assert [c["id"] for c in guest.get("/api/calls").json()] == [call]

    def test_a_cookie_from_another_version_is_a_stranger_and_not_a_crash(self) -> None:
        from server import door

        body = base64.urlsafe_b64encode(b'{"id": "x", "shoe_size": 44}').decode()
        assert door.read(f"{body}.{door._seal(body)}") is None

    def test_half_a_set_of_keys_does_not_start(self) -> None:
        for keys in ({"GUEST_KEY": GUEST}, {"GUEST_KEY": GUEST, "OWNER_KEY": GUEST}, {"GUEST_KEY": "a", "OWNER_KEY": "b"}):  # fmt: skip
            env = os.environ | {"GUEST_KEY": "", "OWNER_KEY": ""} | keys
            asked = [sys.executable, "-c", "import server.door"]
            assert subprocess.run(asked, env=env, capture_output=True).returncode != 0, keys

    def test_the_page_may_run_its_own_scripts_and_no_others(self) -> None:
        from server.door import policy

        page = Path("trace/out/index.html")
        if not page.exists():
            pytest.skip("the page is not built. `make setup` does that")
        inline = re.findall(r"<script(?![^>]*\ssrc=)", page.read_text())
        assert len(re.findall("'sha256-", policy(page))) == len(inline) > 0
        assert "unsafe-inline" not in policy(page).split("script-src")[1].split(";")[0]

    def test_every_page_may_run_its_own_scripts_too(self) -> None:
        """The sign-in pages and the dashboards are served under the same policy as the call page."""
        from server.door import policy

        pages = sorted(Path("trace/out").rglob("*.html"))
        if not pages:
            pytest.skip("the page is not built. `make setup` does that")
        allowed = policy(Path("trace/out"))
        for name in ("login", "welcome", "patient", "admin"):
            assert Path(f"trace/out/{name}/index.html") in pages, name
        for page in pages:
            for script in re.findall(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", page.read_text(), re.S):
                digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
                assert f"'sha256-{digest}'" in allowed, page


# --- what a visitor sees -------------------------------------------------------------------------


@pytest.mark.usefixtures("office")
class TestVisitors:
    def test_a_visitor_sees_their_own_calls_and_what_the_owner_shows(self) -> None:
        guest, other, owner = come_in(GUEST), come_in(GUEST), come_in(OWNER)
        mine, theirs = ring(guest), ring(other)
        sql("UPDATE call SET ended_at = now()")
        owners = ring(owner)

        def seen(http: httpx.Client) -> set[str]:
            return {c["id"] for c in http.get("/api/calls").json()}

        assert seen(guest) == {mine}
        assert seen(owner) == {mine, theirs, owners}
        assert guest.get(f"/api/calls/{theirs}").status_code == 404
        assert guest.get(f"/api/calls/{owners}").status_code == 404
        assert guest.put(f"/api/calls/{owners}/shown?on=true").status_code == 403
        owner.put(f"/api/calls/{owners}/shown?on=true").raise_for_status()
        assert seen(guest) == {mine, owners}
        assert guest.get(f"/api/calls/{owners}").json()["mine"] is False
        assert "visitor" not in guest.get(f"/api/calls/{owners}").json()

    def test_a_visitor_cannot_finish_somebody_elses_job(self) -> None:
        guest, other = come_in(GUEST), come_in(GUEST)
        call = ring(other)
        sql(
            "INSERT INTO staff_task (id, call_id, text, updated_at) VALUES (%s, %s, 'x', %s)", call, call, NOW
        )
        done = f"/api/tasks/{call}/done"
        assert guest.post(done, params={"seen": NOW.isoformat()}).status_code == 404
        assert other.post(done, params={"seen": NOW.isoformat()}).status_code == 200

    def test_a_visitor_breaks_the_clinic_only_for_themselves(self, clinic_url: str) -> None:
        guest, other = come_in(GUEST), come_in(GUEST)
        guest.put("/api/clinic", json={"fault": "hangs"}).raise_for_status()
        assert guest.get("/api/clinic").json()["fault"] == "hangs"
        assert other.get("/api/clinic").json()["fault"] == "none"
        guest.put("/api/clinic", json={"down": True}).raise_for_status()
        for http, status in ((guest, 503), (other, 200)):
            me = http.get("/api/me").json()
            who = {"name": me["name"], "born": me["born"]}
            assert httpx.post(f"{clinic_url}/patients/search", json=who).status_code == status

    def test_what_a_visitor_said_is_forgotten(self, clinic_url: str) -> None:
        old, new = NOW - timedelta(days=8), NOW - timedelta(days=6)
        calls = [("a", "x", old, False), ("b", "x", old, True), ("c", "x", new, False), ("d", "owner", old, False), ("e", None, old, False)]  # fmt: skip
        for name, visitor, at, shown in calls:
            sql("INSERT INTO call (id, started_at, ended_at, visitor, shown, cost_usd) VALUES (%s,%s,%s,%s,%s,0.05)", name, at, at, visitor, shown)  # fmt: skip
            sql("INSERT INTO call_event (call_id, at, kind, data) VALUES (%s, %s, 'caller', '{}')", name, at)

        async def forget() -> None:
            store = Records(DB)
            await store.start()
            await store.forget(NOW - timedelta(days=7))
            await store.close()

        asyncio.run(forget())
        assert {row[0] for row in sql("SELECT call_id FROM call_event")} == {"b", "c", "d", "e"}
        assert sql("SELECT count(*), sum(cost_usd)::float FROM call") == [(5, 0.25)]


# --- limits --------------------------------------------------------------------------------------


@pytest.mark.usefixtures("office")
class TestLimits:
    def test_the_bot_gets_the_call_and_the_relays(self) -> None:
        call = ring(come_in(GUEST))
        [asked] = Outside.rang
        assert asked["call_id"] == call and asked["relays"][0]["credential"] == "c"

    def test_two_at_once(self) -> None:
        guests = [come_in(GUEST) for _ in range(3)]
        first, _ = ring(guests[0]), ring(guests[1])
        refused = guests[2].post("/api/calls", json=OFFER)
        assert refused.status_code == 429 and "other calls" in refused.json()["detail"]
        sql("UPDATE call SET ended_at = now() WHERE id = %s", first)
        ring(guests[2])

    def test_a_bot_that_crashed_with_two_calls_leaves_the_line_free(self) -> None:
        guests = [come_in(GUEST) for _ in range(3)]
        ring(guests[0]), ring(guests[1])
        sql("UPDATE call SET started_at = started_at - interval '30 seconds'")
        assert guests[2].post("/api/calls", json=OFFER).status_code == 429
        Outside.rang.clear()  # it is back, and has nobody on the line
        ring(guests[2])

    def test_six_an_hour_for_a_visitor_and_not_for_the_owner(self) -> None:
        guest, owner = come_in(GUEST), come_in(OWNER)
        for http in (guest, owner):
            for _ in range(6):
                ring(http)
                sql("UPDATE call SET ended_at = now(), cost_usd = 0")
        assert "6 calls in an hour" in guest.post("/api/calls", json=OFFER).json()["detail"]
        ring(owner)

    def test_two_dollars_a_day_for_everybody(self) -> None:
        owner = come_in(OWNER)
        spent = "INSERT INTO call (id, started_at, ended_at, cost_usd) VALUES (%s, %s, %s, 1.85)"
        sql(spent, "yesterday", NOW - timedelta(hours=25), NOW)
        ring(owner)
        sql("UPDATE call SET ended_at = now(), cost_usd = 0.05 WHERE id <> 'yesterday'")
        sql(spent, "today", NOW - timedelta(hours=23), NOW)
        assert "daily limit" in owner.post("/api/calls", json=OFFER).json()["detail"]

    def test_a_call_of_unknown_cost_counts_as_the_dearest(self) -> None:
        worst = cost.dollars("gpt-6-luna", cost.AT_WORST, True)
        assert worst and 0.2 < worst < 0.3
        for i in range(int(2 / worst)):
            sql("INSERT INTO call (id, started_at, ended_at) VALUES (%s, %s, %s)", str(i), NOW, NOW)
        assert come_in(GUEST).post("/api/calls", json=OFFER).status_code == 429

    def test_a_bot_that_is_away_is_not_a_call(self) -> None:
        guest = come_in(GUEST)
        for trouble in ("bot cannot answer", "bot"):
            Outside.down.add(trouble)
            refused = guest.post("/api/calls", json=OFFER)
            assert refused.status_code == 503 and "restarting" in refused.json()["detail"]
            assert guest.get("/api/calls").json() == []
        assert httpx.get(f"{OFFICE}/health").status_code == 503

    def test_no_relays_is_worth_an_alert_and_the_call_goes_on(self) -> None:
        Outside.down.add("turn")
        ring(come_in(GUEST))
        assert Outside.rang[0]["relays"] == []
        assert soon(lambda: any("relay service" in text for text in Outside.alerts))


async def test_eight_press_at_once_and_two_get_through(store_db: str) -> None:
    store = Records(store_db)
    await store.start()
    await asyncio.gather(*(store.query("SELECT pg_sleep(0.2)") for _ in range(8)))  # eight open connections
    at = NOW + timedelta(days=400)  # nobody else's calls
    limits = Limits(at_once=2, per_hour=6, dollars_per_day=100, at_worst=0.25)
    pressed = [store.admit(str(uuid.uuid4()), str(i), False, at, limits, []) for i in range(8)]
    assert sorted(why == "" for why in await asyncio.gather(*pressed)).count(True) == 2
    await store.close()


async def test_nobody_stays_on_the_line_for_ever(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connected, and never says "ready": the desk has not started, so its own time limit has not either."""
    from server import line

    async def never_ends(_: Any) -> None:
        await asyncio.sleep(60)

    class Connection:
        closed = False

        async def disconnect(self) -> None:
            self.closed = True

    monkeypatch.setattr(line, "bot", never_ends)
    monkeypatch.setattr(line, "LONGEST_CALL", -59.9)
    connection: Any = Connection()
    await asyncio.wait_for(line.answer(connection, "x"), 5)
    assert connection.closed


# --- keeping watch -------------------------------------------------------------------------------


def told_they_are_booked(patient_id: int, starts_at: datetime) -> str:
    call = str(uuid.uuid4())
    sql("INSERT INTO call (id, started_at, ended_at, outcome) VALUES (%s, %s, %s, 'booked')", call, NOW, NOW)
    sql(
        "INSERT INTO attempt (id, call_id, patient_id, doctor_id, doctor_name, starts_at, ends_at, sent_at, told_at, state)"
        " VALUES (%s, %s, %s, 1, 'Dr. Patel', %s, %s, %s, %s, 'BOOKED')",
        call, call, patient_id, starts_at, starts_at + timedelta(minutes=30), NOW, NOW,
    )  # fmt: skip
    return call


@pytest.fixture
def settled(office: None) -> None:
    """The look that was under way when the tables were emptied may still write down what the last test left."""
    time.sleep(0.4)
    sql("TRUNCATE alert")
    Outside.alerts.clear()


@pytest.mark.usefixtures("settled")
class TestWatch:
    def test_every_promise_is_checked_with_the_clinic(self, clinic_url: str) -> None:
        """The one thing that must never happen. If it does, somebody has to know within seconds."""
        clinic = httpx.Client(base_url=clinic_url)
        kept, broken = (clinic.post("/_patients", json={}).json()["id"] for _ in "ab")
        at = datetime(2027, 6, 7, 14, 0, tzinfo=UTC)
        visit = {"patient_id": kept, "doctor_id": 1, "starts_at": at.isoformat(), "ends_at": (at + timedelta(minutes=30)).isoformat()}  # fmt: skip
        assert clinic.post("/_desk", json=visit).status_code == 201
        true, lie = told_they_are_booked(kept, at), told_they_are_booked(broken, at)
        assert soon(lambda: sql("SELECT count(*) FROM attempt WHERE checked_at IS NULL") == [(0,)])
        assert dict(sql("SELECT id, agrees FROM attempt")) == {true: True, lie: False}
        assert soon(lambda: Outside.alerts)
        time.sleep(0.5)  # five more looks
        assert len(Outside.alerts) == 1 and lie in Outside.alerts[0]
        numbers = come_in(GUEST).get("/api/numbers").json()
        assert (numbers["agreed"], numbers["lies"]) == (1, 1)

    def test_an_alert_waits_until_somebody_can_hear_it(self) -> None:
        Outside.down.add("hook")
        sql(
            "INSERT INTO call (id, started_at, ended_at, outcome) VALUES ('x', %s, %s, 'broke_off')", NOW, NOW
        )
        assert soon(lambda: sql("SELECT count(*) FROM alert") == [(1,)])
        time.sleep(0.3)
        assert Outside.alerts == []
        Outside.down.clear()
        assert soon(lambda: len(Outside.alerts) == 1)

    def test_a_key_that_ran_out_is_one_alert(self) -> None:
        for call in "abc":
            what = Jsonb({"service": "LanguageModel"})
            sql(
                "INSERT INTO call_event (call_id, at, kind, data) VALUES (%s, now(), 'trouble', %s)",
                call,
                what,
            )
        assert soon(lambda: Outside.alerts)
        time.sleep(0.5)
        assert len(Outside.alerts) == 1 and "LanguageModel" in Outside.alerts[0]

    def test_a_clinic_that_a_visitor_broke_is_not_an_alert(self) -> None:
        guest = come_in(GUEST)
        mine = json.loads(base64.urlsafe_b64decode(guest.cookies["visitor"].split(".")[0]))["patient_id"]
        guest.put("/api/clinic", json={"fault": "hangs"}).raise_for_status()
        ago = NOW - timedelta(minutes=5)
        for patient in (mine, 999_999):
            sql(
                "INSERT INTO attempt (id, call_id, patient_id, doctor_id, doctor_name, starts_at, ends_at, sent_at, state)"
                " VALUES (%s, %s, %s, 1, 'Dr. Patel', %s, %s, %s, 'UNKNOWN')",
                str(patient), str(patient), patient, NOW, NOW, ago,
            )  # fmt: skip
        assert soon(lambda: Outside.alerts)
        assert sql("SELECT key FROM alert") == [("unsettled:999999",)]


def test_it_leaves_the_database_alone_when_nobody_calls(clinic_url: str, office: None) -> None:
    """A host that charges by the second puts a quiet machine to sleep. One that asks every few seconds never is."""
    own, at = f"{PG}/frontdesk_rest_test", "http://127.0.0.1:8096"
    drop(own)
    ensure(own)

    def last_asked() -> Any:
        others = "datname = 'frontdesk_rest_test' AND pid <> pg_backend_pid()"
        return sql(f"SELECT max(query_start) FROM pg_stat_activity WHERE {others}", on=own)

    process = start_office(clinic_url, at, FRONTDESK_DB=own, REST="1")
    try:
        guest = come_in(GUEST, at)
        time.sleep(1)
        before = last_asked()
        time.sleep(1)  # ten looks, if it did not rest
        assert last_asked() == before
        call = ring(guest)
        sql("UPDATE call SET ended_at = now(), outcome = 'broke_off' WHERE id = %s", call, on=own)
        assert soon(lambda: Outside.alerts)  # the call woke it up, and it noticed
    finally:
        process.kill()
        process.wait()


# --- a new version on an old database -------------------------------------------------------------


async def test_an_old_database_is_brought_up_to_date_and_loses_nothing() -> None:
    url = f"{PG}/frontdesk_migrate_test"
    drop(url)
    ensure(url)
    with psycopg.connect(
        url, autocommit=True
    ) as db:  # as the first version left it, before there were migrations
        db.execute((MIGRATIONS / "001_first.sql").read_text())
        db.execute("INSERT INTO call (id, started_at) VALUES ('old', now())")
    stores = [PgStore(url) for _ in range(4)]
    await asyncio.gather(
        *(store.start() for store in stores)
    )  # an overlapping deploy, and two processes each
    assert await stores[0].query("SELECT id, visitor, shown FROM call") == [{"id": "old", "visitor": None, "shown": False}]  # fmt: skip
    assert [r["name"] for r in await stores[0].query("SELECT name FROM migration ORDER BY name")] == [
        file.name for file in sorted(MIGRATIONS.glob("*.sql"))
    ]
    for store in stores:
        await store.close()


async def test_a_migration_that_fails_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"{PG}/frontdesk_migrate_test"
    drop(url)
    ensure(url)
    (tmp_path / "001.sql").write_text("CREATE TABLE half (id int)")
    (tmp_path / "002.sql").write_text("CREATE TABLE whole (id int); SELECT 1/0")
    monkeypatch.setattr("core.store.MIGRATIONS", tmp_path)
    store = PgStore(url)
    with pytest.raises(psycopg.errors.DivisionByZero):
        await store.start()
    await store.close()
    with psycopg.connect(url) as db:
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone() == (0,)


# --- what it costs, and what it needs --------------------------------------------------------------


def test_what_a_call_costs() -> None:
    used = {"seconds": 120, "letters": 1000, "tokens_in": 20_000, "tokens_cached": 10_000, "tokens_out": 1000}
    # Two minutes of hearing, a thousand letters, and 10,000 + 10,000 tokens read and 1,000 written.
    assert cost.dollars("gpt-6-luna", used, True) == pytest.approx(0.0154 + 0.03 + 0.001 + 0.0001 + 0.0005)
    assert cost.dollars("gpt-6-luna", used, False) == pytest.approx(0.0016)
    assert cost.dollars("gemini-3.5-flash-lite", used, False) == pytest.approx(0.003 + 0.0003 + 0.0025)
    assert cost.dollars("a-model-nobody-priced", used, True) is None


def test_a_public_copy_says_what_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "GUEST_KEY",
        "OWNER_KEY",
        "DATABASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "DEEPGRAM_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SPEECH", "deepgram")
    asked = [line.split(":")[0].strip() for line in serve.missing()]
    assert asked == ["GUEST_KEY", "OWNER_KEY", "DATABASE_URL", "OPENAI_API_KEY", "DEEPGRAM_API_KEY"]


def test_a_host_that_gives_one_address_gets_two_databases() -> None:
    env = os.environ | {"DATABASE_URL": "postgres://u:p%40ss@db.example:6432/railway?sslmode=require"}
    ask = "from server.config import *; from psycopg.conninfo import conninfo_to_dict as d; print(d(FRONTDESK_DB)['dbname'], d(CLINIC_DB))"
    env = {k: v for k, v in env.items() if k not in ("FRONTDESK_DB", "CLINIC_DB")}
    said = subprocess.run(
        [sys.executable, "-c", ask], env=env, capture_output=True, text=True, check=True
    ).stdout
    assert said.startswith("frontdesk") and "'clinic'" in said and "'require'" in said and "p@ss" in said


# --- everything in one container --------------------------------------------------------------------


def services(tmp_path: Path, **programs: str) -> "subprocess.Popen[str]":
    """tools/serve.py with small programs in the place of the real ones."""
    commands = {name: [sys.executable, "-u", "-c", code] for name, code in programs.items()}
    run = f"import sys; from tools.serve import Services; sys.exit(Services({commands!r}, {{}}).run())"
    return subprocess.Popen(
        [sys.executable, "-c", run], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )


FOR_EVER = "import time; time.sleep(60)"


def test_a_bot_that_dies_is_started_again_until_it_is_hopeless(tmp_path: Path) -> None:
    process = services(tmp_path, clinic=FOR_EVER, bot="print('here'); raise SystemExit(3)", office=FOR_EVER)
    out, _ = process.communicate(timeout=30)
    assert process.returncode == 1 and out.count("here") == 6


def test_without_the_office_everything_stops(tmp_path: Path) -> None:
    process = services(tmp_path, clinic=FOR_EVER, bot=FOR_EVER, office="print('here'); raise SystemExit(1)")
    out, _ = process.communicate(timeout=20)
    assert process.returncode == 1 and out.count("here") == 1


def test_a_stop_waits_for_the_bot_and_then_stops_the_rest(tmp_path: Path) -> None:
    note = tmp_path / "note"
    polite = (
        "import signal, sys, time\n"
        "def stop(*_): time.sleep(%d); open(%r, 'a').write(%r); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop); print('ready'); time.sleep(60)"
    )
    process = services(
        tmp_path,
        clinic=FOR_EVER,
        bot=polite % (7, str(note), "bot "),  # still on a call. Nobody else gets more than 5 seconds
        office=polite % (0, str(note), "office"),
    )
    assert process.stdout
    for _ in "ab":
        while "ready" not in process.stdout.readline():
            pass
    process.send_signal(signal.SIGTERM)
    assert process.wait(20) == 0
    assert note.read_text() == "bot office"
