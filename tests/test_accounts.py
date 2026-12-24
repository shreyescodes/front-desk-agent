"""Signing in, and the two dashboards: what a patient may see of their own, and what the front desk may do.

The back office under test is the real process, asked over HTTP, with the demo's keys set: the account pages must
open without the demo's link, and nothing of a patient's may be shown without an account. The clinic is the
pretend one, so its records are the truth that the dashboards show (R2) and its "no answer" is "we don't know" (R4).
"""

import os
import random
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg.types.json import Jsonb

from core.clinic import ClinicDown
from core.when import Clock
from server.accounts import Account, Accounts, hash_password
from server.config import PG
from server.dashboards import NO_ANSWER, NOT_SURE, SESSION, WRONG, dashboards
from tests.conftest import wait_for
from tools.db import drop, ensure

OFFICE = "http://127.0.0.1:8095"
DB = f"{PG}/frontdesk_accounts_test"
PASSWORD = "a long enough password"
NOW = datetime.now(UTC)


@pytest.fixture(scope="module")
def office(clinic_url: str) -> Iterator[None]:
    drop(DB)
    ensure(DB)
    settings = {
        "FRONTDESK_DB": DB, "CLINIC_URL": clinic_url, "BOT_URL": "http://127.0.0.1:9/nobody",
        "GUEST_KEY": "the-key-for-visitors", "OWNER_KEY": "the-key-for-the-owner", "RECONCILE_EVERY": "60",
    }  # fmt: skip
    command = [sys.executable, "-m", "uvicorn", "server.backoffice:app", "--port", OFFICE[-4:]]
    process = subprocess.Popen([*command, "--log-level", "error"], env=os.environ | settings)
    try:
        wait_for(f"{OFFICE}/api/auth/me")  # 401: up, and nobody is signed in
        yield
    finally:
        process.kill()
        process.wait()


def sql(query: str, *args: Any) -> list[Any]:
    with psycopg.connect(DB, autocommit=True) as db:
        cursor = db.execute(query, args)
        return cursor.fetchall() if cursor.description else []


def browser() -> httpx.Client:
    """Somebody who has never had the demo's link."""
    return httpx.Client(base_url=OFFICE, timeout=10)


def sql_admin() -> str:
    """A front-desk account, put straight into the database. Its email."""
    email = f"desk-{uuid.uuid4().hex[:8]}@clinic.example"
    sql(
        "INSERT INTO account (id, role, email, password, made_at) VALUES (%s, 'admin', %s, %s, now())",
        str(uuid.uuid4()), email, hash_password(PASSWORD),
    )  # fmt: skip
    return email


def staff() -> httpx.Client:
    """Somebody at the front desk, signed in."""
    return signed_in(sql_admin())


def signed_in(email: str, password: str = PASSWORD) -> httpx.Client:
    http = browser()
    http.post("/api/auth/sign-in", json={"email": email, "password": password}).raise_for_status()
    return http


def new_patient(desk: httpx.Client) -> dict[str, Any]:
    name = "".join(random.choices("abcdefghij", k=8)).title()
    made = desk.post(
        "/api/admin/patients", json={"first_name": "Ada", "last_name": name, "born": "1990-03-04"}
    )
    return dict(made.raise_for_status().json())


def invite(desk: httpx.Client, patient_id: int) -> str:
    link = desk.post(f"/api/admin/patients/{patient_id}/invite").raise_for_status().json()["link"]
    assert link.startswith("/welcome/#")
    return str(link.removeprefix("/welcome/#"))


def patient(desk: httpx.Client) -> tuple[httpx.Client, dict[str, Any]]:
    """A patient of the clinic who has taken up the front desk's invite."""
    who = new_patient(desk)
    http = browser()
    email = f"ada-{who['id']}-{uuid.uuid4().hex[:6]}@mail.example"
    welcome = {"token": invite(desk, who["id"]), "email": email, "password": PASSWORD}
    http.post("/api/auth/welcome", json=welcome).raise_for_status()
    return http, who | {"email": email}


def book(clinic_url: str, patient_id: int, starts_at: datetime) -> int:
    """The front desk books someone in at the clinic, as a person would: the dashboards did not see it happen."""
    for attempt in range(20):
        wanted = {
            "patient_id": patient_id, "doctor_id": 1 + attempt % 2, "starts_at": starts_at.isoformat(),
            "ends_at": (starts_at + timedelta(minutes=30)).isoformat(),
        }  # fmt: skip
        made = httpx.post(f"{clinic_url}/_desk", json=wanted, timeout=10)
        if made.status_code != 409:
            return int(made.raise_for_status().json()["id"])
        if attempt % 2:
            starts_at += timedelta(minutes=random.randrange(30, 3000, 30))
    raise RuntimeError("no free slot")


def some_day(after_days: int) -> datetime:
    return NOW.replace(second=0, microsecond=0) + timedelta(
        days=after_days, minutes=30 * random.randrange(5000)
    )


# --- the door ------------------------------------------------------------------------------------


def test_nothing_of_anybodys_is_shown_without_signing_in(office: None) -> None:
    http = browser()
    for path in (
        "/api/patient/appointments", "/api/patient/calls", "/api/patient/call-backs", "/api/admin/patients",
        "/api/admin/calls", "/api/admin/jobs", "/api/admin/appointments", "/api/admin/accounts",
        "/api/admin/audit", "/api/admin/numbers", "/api/auth/me",
    ):  # fmt: skip
        assert http.get(path).status_code == 401, path
    assert http.post("/api/patient/appointments/1/cancel").status_code == 401
    assert http.post("/api/admin/accounts/invite").status_code == 401


def test_the_sign_in_pages_open_without_the_demos_link_and_the_rest_still_does_not(office: None) -> None:
    http = browser()
    for path in ("/login/", "/welcome/", "/patient/", "/admin/"):
        assert http.get(path).status_code in (200, 404), path  # 404: the page is not built here
    assert http.get("/").status_code == 401
    assert http.get("/api/calls").status_code == 401


def test_a_session_cookie_cannot_be_read_by_a_script_or_sent_from_another_site(office: None) -> None:
    email = sql_admin()
    cookie = (
        browser().post("/api/auth/sign-in", json={"email": email, "password": PASSWORD}).headers["set-cookie"]
    )
    assert cookie.startswith(f"{SESSION}=")
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie


# --- signing in ----------------------------------------------------------------------------------


def test_a_wrong_password_and_nobody_with_that_email_sound_the_same(office: None) -> None:
    email = sql_admin()
    wrong = browser().post("/api/auth/sign-in", json={"email": email, "password": "not the password at all"})
    nobody = browser().post("/api/auth/sign-in", json={"email": "nobody@x.example", "password": PASSWORD})
    assert (
        (wrong.status_code, wrong.json()) == (nobody.status_code, nobody.json()) == (401, {"detail": WRONG})
    )


def test_five_wrong_passwords_lock_an_account_even_against_the_right_one(office: None) -> None:
    desk = staff()
    email = desk.get("/api/auth/me").json()["email"]
    for _ in range(5):
        assert (
            browser().post("/api/auth/sign-in", json={"email": email, "password": "guess"}).status_code == 401
        )
    right = browser().post("/api/auth/sign-in", json={"email": email, "password": PASSWORD})
    assert (right.status_code, right.json()) == (401, {"detail": WRONG})  # it does not say "locked" either
    sql("UPDATE account SET locked_until = now() - interval '1 second' WHERE email = %s", email)
    assert browser().post("/api/auth/sign-in", json={"email": email, "password": PASSWORD}).status_code == 200


def test_the_email_is_not_case_sensitive(office: None) -> None:
    desk = staff()
    email = desk.get("/api/auth/me").json()["email"]
    assert signed_in(f"  {email.upper()} ").get("/api/auth/me").json()["role"] == "admin"


def test_signing_out_ends_the_session_and_not_only_the_cookie(office: None) -> None:
    desk = staff()
    token = desk.cookies[SESSION]
    desk.post("/api/auth/sign-out").raise_for_status()
    assert browser().get("/api/auth/me", cookies={SESSION: token}).status_code == 401


def test_a_new_password_signs_out_everywhere_else(office: None) -> None:
    here = staff()
    email = here.get("/api/auth/me").json()["email"]
    there = signed_in(email)
    weak = here.post("/api/auth/password", json={"old": PASSWORD, "new": "short"})
    assert weak.status_code == 400
    wrong = here.post("/api/auth/password", json={"old": "not it", "new": "another long password"})
    assert wrong.status_code == 400
    here.post("/api/auth/password", json={"old": PASSWORD, "new": "another long password"}).raise_for_status()
    assert here.get("/api/auth/me").status_code == 200
    assert there.get("/api/auth/me").status_code == 401
    assert signed_in(email, "another long password").get("/api/auth/me").status_code == 200


# --- invites -------------------------------------------------------------------------------------


def test_a_patient_comes_in_by_the_front_desks_link_and_sees_only_what_the_clinic_holds(
    office: None, clinic_url: str
) -> None:
    desk = staff()
    who = new_patient(desk)
    token = invite(desk, who["id"])
    http = browser()
    assert http.post("/api/auth/invite", json={"token": token}).json() == {
        "role": "patient",
        "first_name": "Ada",
    }
    email = f"ada-{who['id']}@mail.example"
    welcome = {"token": token, "email": email, "password": PASSWORD}
    assert http.post("/api/auth/welcome", json=welcome).json() == {"role": "patient"}
    me = http.get("/api/auth/me").json()
    assert me == {"role": "patient", "email": email, "name": f"Ada {who['last_name']}"}

    coming = book(clinic_url, who["id"], some_day(200))
    gone_by = book(clinic_url, who["id"], some_day(-400))
    shown = http.get("/api/patient/appointments").raise_for_status().json()
    assert [a["id"] for a in shown["upcoming"]] == [coming]
    assert [a["id"] for a in shown["past"]] == [gone_by]
    assert set(shown["upcoming"][0]) == {"id", "doctor", "starts_at", "ends_at"}


def test_an_invite_works_once(office: None) -> None:
    desk = staff()
    who = new_patient(desk)
    token = invite(desk, who["id"])
    welcome = {"token": token, "email": f"once-{who['id']}@mail.example", "password": PASSWORD}
    browser().post("/api/auth/welcome", json=welcome).raise_for_status()
    again = browser().post("/api/auth/welcome", json=welcome | {"email": f"twice-{who['id']}@mail.example"})
    assert again.status_code == 400
    assert browser().post("/api/auth/invite", json={"token": token}).status_code == 404


def test_an_invite_a_week_old_does_not_open(office: None) -> None:
    desk = staff()
    who = new_patient(desk)
    token = invite(desk, who["id"])
    sql("UPDATE invite SET expires_at = now() - interval '1 second' WHERE patient_id = %s", who["id"])
    assert browser().post("/api/auth/invite", json={"token": token}).status_code == 404
    welcome = {"token": token, "email": f"late-{who['id']}@mail.example", "password": PASSWORD}
    assert browser().post("/api/auth/welcome", json=welcome).status_code == 400


def test_a_new_invite_cancels_the_one_before(office: None) -> None:
    desk = staff()
    who = new_patient(desk)
    first, second = invite(desk, who["id"]), invite(desk, who["id"])
    assert browser().post("/api/auth/invite", json={"token": first}).status_code == 404
    assert browser().post("/api/auth/invite", json={"token": second}).status_code == 200


def test_a_short_password_is_refused_and_the_link_still_works(office: None) -> None:
    desk = staff()
    who = new_patient(desk)
    token = invite(desk, who["id"])
    welcome = {"token": token, "email": f"short-{who['id']}@mail.example"}
    for weak, refused in (
        ("Sh0rt!pw", 400),
        ("aaaaaaaaaaaa", 400),
        ("x" * 201 + "yz!", 422),
    ):  # 422: the form's own limit
        assert (
            browser().post("/api/auth/welcome", json=welcome | {"password": weak}).status_code == refused
        ), weak
    assert browser().post("/api/auth/welcome", json=welcome | {"password": PASSWORD}).status_code == 200


def test_a_second_invite_for_a_patient_is_a_new_password_and_signs_out_the_old_one(office: None) -> None:
    desk = staff()
    old, who = patient(desk)
    welcome = {
        "token": invite(desk, who["id"]),
        "email": who["email"],
        "password": "a forgotten one replaced",
    }
    browser().post("/api/auth/welcome", json=welcome).raise_for_status()
    assert old.get("/api/auth/me").status_code == 401
    assert sql("SELECT count(*) FROM account WHERE patient_id = %s", who["id"]) == [(1,)]


def test_one_email_cannot_be_two_accounts(office: None) -> None:
    desk = staff()
    _, first = patient(desk)
    second = new_patient(desk)
    welcome = {"token": invite(desk, second["id"]), "email": first["email"].upper(), "password": PASSWORD}
    assert browser().post("/api/auth/welcome", json=welcome).status_code == 400


def test_an_invite_for_a_patient_the_clinic_does_not_have_is_refused(office: None) -> None:
    desk = staff()
    assert desk.post("/api/admin/patients/999999/invite").status_code == 404
    assert sql("SELECT count(*) FROM invite WHERE patient_id = 999999") == [(0,)]


# --- a patient's own -----------------------------------------------------------------------------


def test_a_patient_cancels_their_own_appointment_at_the_clinic(office: None, clinic_url: str) -> None:
    desk = staff()
    http, who = patient(desk)
    coming = book(clinic_url, who["id"], some_day(210))
    assert http.post(f"/api/patient/appointments/{coming}/cancel").json() == {"cancelled": True}
    held = httpx.get(f"{clinic_url}/appointments", params={"patient_id": who["id"]}).json()
    assert coming not in [a["id"] for a in held]
    assert http.get("/api/patient/appointments").json()["upcoming"] == []
    trail = desk.get("/api/admin/audit").json()
    assert any(
        e["action"] == "cancelled" and e["target"] == f"appointment {coming} of patient {who['id']}"
        for e in trail
    )


def test_a_patient_cannot_cancel_somebody_elses_appointment(office: None, clinic_url: str) -> None:
    desk = staff()
    http, _ = patient(desk)
    other = new_patient(desk)
    theirs = book(clinic_url, other["id"], some_day(220))
    assert http.post(f"/api/patient/appointments/{theirs}/cancel").status_code == 404
    held = httpx.get(f"{clinic_url}/appointments", params={"patient_id": other["id"]}).json()
    assert theirs in [a["id"] for a in held]


def test_an_appointment_that_has_started_cannot_be_cancelled_from_here(office: None, clinic_url: str) -> None:
    desk = staff()
    http, who = patient(desk)
    started = book(clinic_url, who["id"], NOW - timedelta(minutes=random.randrange(1, 25)))
    assert http.post(f"/api/patient/appointments/{started}/cancel").status_code == 409


def test_a_patient_cannot_open_the_front_desks_pages(office: None) -> None:
    desk = staff()
    http, who = patient(desk)
    for path in ("/api/admin/patients", "/api/admin/calls", "/api/admin/audit", "/api/admin/appointments"):
        assert http.get(path).status_code == 403, path
    assert http.post(f"/api/admin/patients/{who['id']}/invite").status_code == 403
    assert http.post("/api/admin/accounts/invite").status_code == 403
    assert desk.get("/api/patient/appointments").status_code == 403


def test_a_patient_sees_only_the_calls_in_which_they_were_found(office: None) -> None:
    desk = staff()
    http, who = patient(desk)
    mine, theirs, unknown = (f"call-{uuid.uuid4().hex[:8]}" for _ in range(3))
    for call, patient_id in ((mine, who["id"]), (theirs, who["id"] + 100000), (unknown, None)):
        sql(
            "INSERT INTO call (id, started_at, ended_at, outcome) VALUES (%s, now(), now(), 'HANDED_OFF')",
            call,
        )
        sql("INSERT INTO call_event (call_id, at, kind, data) VALUES (%s, now(), 'caller', %s)",
            call, Jsonb({"words": "I'd like to see a doctor"}))  # fmt: skip
        if patient_id:
            sql("INSERT INTO call_event (call_id, at, kind, data) VALUES (%s, now(), 'matched', %s)",
                call, Jsonb({"patient_id": patient_id}))  # fmt: skip
        sql("INSERT INTO staff_task (id, call_id, text, updated_at) VALUES (%s, %s, 'Call them back', now())",
            call, call)  # fmt: skip

    calls = http.get("/api/patient/calls").raise_for_status().json()
    assert [c["id"] for c in calls] == [mine]
    assert calls[0]["conversation"][0]["who"] == "caller"
    assert calls[0]["conversation"][0]["text"] == "I'd like to see a doctor"
    backs = http.get("/api/patient/call-backs").raise_for_status().json()
    assert [b["id"] for b in backs] == [mine]
    assert "text" not in backs[0]  # what the front desk wrote for itself is the front desk's


def test_when_the_clinic_does_not_answer_a_patient_is_told_so_and_never_shown_an_empty_list(
    office: None, clinic_url: str
) -> None:
    desk = staff()
    http, who = patient(desk)
    switch = {"patient_id": who["id"], "down": True}
    httpx.put(f"{clinic_url}/_switches", json=switch).raise_for_status()
    try:
        shown = http.get("/api/patient/appointments")
        assert (shown.status_code, shown.json()) == (503, {"detail": NO_ANSWER})
        assert http.post("/api/patient/appointments/1/cancel").status_code == 503
    finally:
        httpx.put(f"{clinic_url}/_switches", json={"patient_id": who["id"]}).raise_for_status()


async def test_a_cancel_the_clinic_did_not_confirm_is_never_called_done(office: None) -> None:
    """The one case the pretend clinic cannot stage: it answers who has what, then goes quiet on the cancel."""
    starts = (NOW + timedelta(days=3)).isoformat()

    class Quiet:
        async def appointments(self, patient_id: int) -> list[dict[str, Any]]:
            return [{"id": 7, "doctor": "Dr. Quiet", "starts_at": starts, "ends_at": starts}]

        async def cancel(self, patient_id: int, appointment_id: int) -> bool:
            raise ClinicDown("timed out")

    store = Accounts(DB)
    await store.start()
    try:
        who = Account(str(uuid.uuid4()), "patient", f"quiet-{uuid.uuid4().hex[:6]}@mail.example", 424242)
        sql(
            "INSERT INTO account (id, role, email, password, patient_id, made_at) VALUES (%s, 'patient', %s, 'x', %s, now())",
            who.id, who.email, who.patient_id,
        )  # fmt: skip
        token = await store.open_session(who, Clock().now())
        app = FastAPI()
        app.include_router(dashboards(store, Quiet(), Clock(), None, None, lambda: None))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://x", cookies={SESSION: token}
        ) as http:
            reply = await http.post("/api/patient/appointments/7/cancel")
        assert (reply.status_code, reply.json()) == (503, {"detail": NOT_SURE})
        actions = sql("SELECT action FROM audit WHERE account_id = %s", who.id)
        assert actions == [("cancel not confirmed by the clinic",)]
    finally:
        await store.close()


# --- the front desk ------------------------------------------------------------------------------


def test_the_front_desk_sees_every_patient_with_whether_they_have_an_account(office: None) -> None:
    desk = staff()
    _, joined = patient(desk)
    waiting = new_patient(desk)
    invite(desk, waiting["id"])
    listed = {p["id"]: p for p in desk.get("/api/admin/patients").raise_for_status().json()}
    assert listed[joined["id"]]["account"]["email"] == joined["email"]
    assert listed[waiting["id"]]["account"] is None and listed[waiting["id"]]["invite_until"]


def test_the_front_desk_sees_the_clinics_schedule_and_can_cancel_for_a_patient(
    office: None, clinic_url: str
) -> None:
    desk = staff()
    who = new_patient(desk)
    soon = book(
        clinic_url,
        who["id"],
        NOW.replace(second=0, microsecond=0) + timedelta(days=2, minutes=30 * random.randrange(48)),
    )
    schedule = desk.get("/api/admin/appointments", params={"days": 5}).raise_for_status().json()
    found = [a for a in schedule if a["id"] == soon]
    assert found and found[0]["patient_id"] == who["id"]
    wrong = desk.post(f"/api/admin/appointments/{soon}/cancel", params={"patient_id": who["id"] + 1})
    assert wrong.status_code == 404
    done = desk.post(f"/api/admin/appointments/{soon}/cancel", params={"patient_id": who["id"]})
    assert done.json() == {"cancelled": True}


def test_a_job_is_marked_done_only_by_someone_who_saw_its_latest_version(office: None) -> None:
    desk = staff()
    job = f"job-{uuid.uuid4().hex[:8]}"
    sql(
        "INSERT INTO staff_task (id, call_id, text, updated_at) VALUES (%s, %s, 'Call them back', now())",
        job,
        job,
    )
    seen = next(j for j in desk.get("/api/admin/jobs").json() if j["id"] == job)["updated_at"]
    sql(
        "UPDATE staff_task SET text = 'Call them back. They called again', updated_at = now() WHERE id = %s",
        job,
    )
    assert desk.post(f"/api/admin/jobs/{job}/done", params={"seen": seen}).status_code == 409
    seen = next(j for j in desk.get("/api/admin/jobs").json() if j["id"] == job)["updated_at"]
    desk.post(f"/api/admin/jobs/{job}/done", params={"seen": seen}).raise_for_status()
    assert job not in [j["id"] for j in desk.get("/api/admin/jobs").json()]
    assert job in [j["id"] for j in desk.get("/api/admin/jobs", params={"everything": True}).json()]


def test_staff_invite_staff_and_can_turn_off_anyone_but_themselves(office: None) -> None:
    desk = staff()
    token = (
        desk.post("/api/admin/accounts/invite").raise_for_status().json()["link"].removeprefix("/welcome/#")
    )
    colleague = browser()
    email = f"colleague-{uuid.uuid4().hex[:6]}@clinic.example"
    welcome = {"token": token, "email": email, "password": PASSWORD}
    assert colleague.post("/api/auth/welcome", json=welcome).json() == {"role": "admin"}
    everyone = {a["email"]: a["id"] for a in desk.get("/api/admin/accounts").json()}
    mine = everyone[desk.get("/api/auth/me").json()["email"]]
    assert desk.post(f"/api/admin/accounts/{mine}/disabled", params={"on": True}).status_code == 409
    desk.post(f"/api/admin/accounts/{everyone[email]}/disabled", params={"on": True}).raise_for_status()
    assert colleague.get("/api/admin/patients").status_code == 401
    assert desk.post("/api/admin/accounts/nobody/disabled", params={"on": True}).status_code == 404


def test_a_disabled_patient_is_out_at_once_and_cannot_sign_back_in(office: None) -> None:
    desk = staff()
    http, who = patient(desk)
    account = next(a for a in desk.get("/api/admin/accounts").json() if a["patient_id"] == who["id"])
    desk.post(f"/api/admin/accounts/{account['id']}/disabled", params={"on": True}).raise_for_status()
    assert http.get("/api/patient/appointments").status_code == 401
    assert (
        browser().post("/api/auth/sign-in", json={"email": who["email"], "password": PASSWORD}).status_code
        == 401
    )
    desk.post(f"/api/admin/accounts/{account['id']}/disabled", params={"on": False}).raise_for_status()
    again = signed_in(who["email"])
    assert again.get("/api/auth/me").status_code == 200
    sql("UPDATE account SET disabled_at = now() WHERE id = %s", account["id"])  # however it was turned off
    assert again.get("/api/auth/me").status_code == 401


def test_the_audit_says_who_looked_at_what_by_id_and_never_an_email_or_a_name(office: None) -> None:
    desk = staff()
    http, who = patient(desk)
    desk.get("/api/admin/patients").raise_for_status()
    http.get("/api/patient/appointments").raise_for_status()
    rows = sql("SELECT action, target FROM audit")
    actions = {action for action, _ in rows}
    assert {
        "signed in",
        "accepted an invite",
        "looked at the patient list",
        f"invited patient {who['id']}",
    } <= actions
    for action, target in rows:
        for secret in (who["email"], who["last_name"], "1990-03-04", "555-0199", "@"):
            assert secret not in action and secret not in target


# --- who works when ------------------------------------------------------------------------------


def test_the_front_desk_hires_somebody_and_the_agent_can_offer_them(office: None) -> None:
    desk = staff()
    name = f"Dr. {uuid.uuid4().hex[:8].title()}"
    made = (
        desk.post("/api/admin/setup/doctors", json={"name": name, "visit_minutes": 60})
        .raise_for_status()
        .json()
    )
    offered = (
        desk.get("/api/admin/openings", params={"days": 7, "doctor_id": made["id"]}).raise_for_status().json()
    )
    assert offered == []  # no hours yet
    week = [{"weekday": d, "opens": "09:00", "closes": "11:00"} for d in range(7)]
    now = {"name": name, "visit_minutes": 60, "seeing": True, "hours": week}
    desk.put(f"/api/admin/setup/doctors/{made['id']}", json=now).raise_for_status()
    offered = (
        desk.get("/api/admin/openings", params={"days": 7, "doctor_id": made["id"]}).raise_for_status().json()
    )
    assert {s["doctor"] for s in offered} == {name} and len(offered) >= 12
    today = datetime.now(UTC).date()
    off = {
        "doctor_id": made["id"],
        "first": str(today - timedelta(days=1)),
        "last": str(today + timedelta(days=30)),
    }
    closed = desk.post("/api/admin/setup/special", json=off | {"why": "Away"}).raise_for_status().json()
    assert desk.get("/api/admin/openings", params={"days": 7, "doctor_id": made["id"]}).json() == []
    assert closed["id"] in [s["id"] for s in desk.get("/api/admin/setup").json()["special"]]
    desk.delete(f"/api/admin/setup/special/{closed['id']}").raise_for_status()
    assert desk.get("/api/admin/openings", params={"days": 7, "doctor_id": made["id"]}).json() == offered
    done = [r["action"] for r in desk.get("/api/admin/audit").json()]
    assert {"added a doctor", "changed a doctor's hours", "closed or opened some days"} <= set(done)


def test_the_front_desk_is_told_what_is_wrong_with_the_hours(office: None) -> None:
    desk = staff()
    made = desk.post("/api/admin/setup/doctors", json={"name": f"Dr. {uuid.uuid4().hex[:8]}"}).json()
    hours = [{"weekday": 0, "opens": "12:00", "closes": "09:00"}]
    now = {"name": made["name"], "visit_minutes": 30, "seeing": True, "hours": hours}
    wrong = desk.put(f"/api/admin/setup/doctors/{made['id']}", json=now)
    assert (wrong.status_code, wrong.json()["detail"]) == (422, "On Monday, it opens after it closes.")
    twice = desk.post("/api/admin/setup/doctors", json={"name": made["name"]})
    assert (twice.status_code, "that name already" in twice.json()["detail"]) == (409, True)


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "setup"), ("POST", "setup/doctors"), ("PUT", "setup/doctors/1"), ("POST", "setup/special"),
    ("DELETE", "setup/special/1"), ("GET", "openings"),
])  # fmt: skip
def test_nobody_else_touches_the_hours(office: None, method: str, path: str) -> None:
    assert browser().request(method, f"/api/admin/{path}", json={}).status_code == 401
    somebody, _ = patient(staff())
    assert somebody.request(method, f"/api/admin/{path}", json={}).status_code == 403
