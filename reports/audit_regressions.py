"""Opt-in acceptance checks for the 2027-01-02 audit. See audit-2027-01-02.md.

Run from the repository root with uv run python -m pytest -q reports/audit_regressions.py.
The checks intentionally assert the desired behavior. They fail on the audited version.
Database checks need AUDIT_PG pointing to a local PostgreSQL test server with CREATEDB.
They never use the app's database settings. Each creates and removes its own random database.
"""

import os
from collections.abc import AsyncIterator, Iterator
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from clinic import app as service
from core.clinic import HttpClinic, Reply
from core.desk import SECOND_THOUGHTS
from core.store import MemoryStore
from core.when import Clock
from core.words import agrees
from server.accounts import Accounts
from tests.phone import WHO, Phone


async def test_a_cancelled_visit_is_not_confirmed_a_second_time(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 1)
    assert phone.said()[-1] == "booked"
    await phone.listen()
    phone.clinic.booked.clear()  # The clinic accepted a cancellation after the first confirmation.
    await phone.tell("Could you repeat that?")
    assert "booked" not in phone.said()


@pytest.fixture
async def phone() -> AsyncIterator[Phone]:
    call = Phone()
    await call.desk.start()
    await call.listen()
    yield call
    await call.desk.ended()


def test_a_repeated_hour_cannot_change_the_minutes() -> None:
    answer = "Yes, at nine AM."
    prefix = "That's Dr. Patel, Tuesday, January 5 at "
    assert agrees(answer, f"{prefix}9 AM, for Maria Lopez.")
    wrong = [m for m in range(1, 60) if agrees(answer, f"{prefix}9:{m:02} AM, for Maria Lopez.")]
    assert not wrong, f"9 AM accepted for these minute offsets: {wrong}"


async def test_an_explicit_conflicting_birthday_is_not_a_match(phone: Phone) -> None:
    await phone.tell("This is Maria Lopez, March 6th, 1985.", "identify_patient", **WHO)
    assert phone.desk.policy.patient is None


async def test_no_transcript_mode_omits_model_free_text() -> None:
    events = []

    class Capture(MemoryStore):
        async def note(self, call_id: str, at: Any, kind: str, data: dict[str, Any]) -> None:
            events.append(data)

    call = Phone(keep_words=False, store=Capture())
    await call.desk.start()
    await call.listen()
    await call.tell("Please pass this on.", "handoff", reason="asked_for_a_person", notes="Synthetic Name")
    await call.listen()
    await call.desk.ended()
    assert "Synthetic Name" not in str(events)


@pytest.fixture
def database() -> Iterator[str]:
    url = os.environ.get("AUDIT_PG")
    if not url:
        pytest.skip("Set AUDIT_PG to a local test server to include the database checks")
    if conninfo_to_dict(url).get("host") not in ("127.0.0.1", "::1", "localhost"):
        pytest.fail("Use a local test server")
    name = "audit_" + uuid4().hex
    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(url, dbname=name)
        finally:
            db.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
async def clinic(database: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[HttpClinic]:
    monkeypatch.setenv("CLINIC_DB", database)
    monkeypatch.setattr(service.State, "everyone", service.Switches(idempotency_keys=True))
    monkeypatch.setattr(service.State, "one", {})
    async with service.lifespan(service.app):
        client = HttpClinic("http://clinic.test")
        await client.close()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=service.app), base_url="http://clinic.test"
        ) as transport:
            client._http = transport
            yield client


async def test_cancellation_survives_a_duplicate_delivery(clinic: HttpClinic) -> None:
    now = Clock().now()
    slot = (await clinic.open_slots(now, now + timedelta(days=7), 1))[0]
    assert await clinic.book(1, slot, "first") == Reply.BOOKED
    [row] = await clinic.appointments(1)
    assert await clinic.cancel(1, row["id"])
    await clinic.book(1, slot, "first")
    assert not await clinic.appointments(1)


async def test_key_replay_cannot_confirm_a_different_slot(clinic: HttpClinic) -> None:
    now = Clock().now()
    first, other = (await clinic.open_slots(now, now + timedelta(days=7), 1))[:2]
    assert await clinic.book(1, first, "first") == Reply.BOOKED
    answer = await clinic.book(1, other, "first")
    assert not await clinic.has_booking(1, other)
    assert answer != Reply.BOOKED


async def test_a_withdrawn_registration_id_stays_retired(clinic: HttpClinic) -> None:
    first = await clinic.register("Demo", "One", date(1988, 1, 1), "5550101111")
    assert await clinic.unregister(first.id)
    other = await clinic.register("Demo", "Two", date(1990, 2, 2), "5550102222")
    assert first.id != other.id


@pytest.fixture
async def office(database: str) -> AsyncIterator[Accounts]:
    store = Accounts(database)
    await store.start()
    try:
        yield store
    finally:
        await store.close()


async def test_a_pending_callback_survives_transcript_expiry(office: Accounts) -> None:
    now = Clock().now()
    old = now - timedelta(days=9)
    await office.call_started("call", old)
    await office._do("UPDATE call SET visitor = 'synthetic' WHERE id = 'call'")
    await office.note("call", old, "matched", {"patient_id": 101})
    await office.add_task("call", old, "Call patient 101.")
    await office.call_ended("call", old, "handed_off")
    assert len(await office.call_backs(101)) == 1
    await office.forget(now - timedelta(days=7))
    assert len(await office.jobs(False)) == 1
    assert len(await office.call_backs(101)) == 1


async def test_a_second_completion_cannot_replace_the_first(office: Accounts) -> None:
    now = Clock().now()
    await office.add_task("call", now, "Call the patient.")
    assert await office.done("call", now, now + timedelta(minutes=1))
    assert not await office.done("call", now, now + timedelta(minutes=2))


async def test_disabling_a_patient_retires_pending_invites(office: Accounts) -> None:
    now = Clock().now()
    staff = await office.invite("admin", None, None, now)
    admin = await office.accept(staff, "staff@example.test", "Synthetic admin password", now)
    assert not isinstance(admin, str)
    token = await office.invite("patient", 101, admin.id, now)
    patient = await office.accept(token, "patient@example.test", "Synthetic patient password", now)
    assert not isinstance(patient, str)
    pending = await office.invite("patient", 101, admin.id, now)
    assert await office.set_disabled(patient.id, True, admin.id, now)
    assert await office.invited(pending, now) is None


async def test_callback_survives_a_failed_settlement_and_an_offline_clinic() -> None:
    from core.reconciler import Reconciler

    class OneFailure(MemoryStore):
        failed = False

        async def settle(self, *args: Any, **kwargs: Any) -> bool:
            if not self.failed:
                self.failed = True
                raise TimeoutError("Simulated failure saving the result")
            return await super().settle(*args, **kwargs)

    store = OneFailure()
    call = Phone(store=store)
    await call.desk.start()
    await call.listen()
    await call.up_to_the_read_back()
    await call.listen()
    await call.yes()
    await call.time.advance(SECOND_THOUGHTS + 1)
    assert "unconfirmed" in call.said()
    await call.listen()
    await call.desk.ended()
    call.clinic.down = True
    await call.time.advance(20 * 60)
    await Reconciler(call.clinic, store, call.time).look()
    assert store.tasks, "The caller heard a promise but the staff queue is empty"


def test_first_name_alone_does_not_fill_the_surname() -> None:
    from core.names import spelled_names

    letters = spelled_names(["T E J A S W I N I"], ("Tejaswini", "Nai"), "first")
    assert letters == {"first": "Tejaswini"}


def test_spelling_only_the_surname_keeps_the_known_first_name() -> None:
    from core.names import spelled_names

    letters = spelled_names(["M A H E S H W A R I"], ("Uma", "Maheshwari"), "last", "Uma")
    assert letters == {"last": "Maheshwari"}


async def test_a_request_for_a_person_during_spelling_is_honored() -> None:
    from reports.name_replay import Call

    call = Call()
    await call.begin()
    try:
        assert "spell_first" in await call.turn(
            "I am a new patient. My name is Shreyas Gowda, born January 1, 2000."
        )
        reply = await call.turn("Please let me speak to a person.")
        assert "handoff" in reply
    finally:
        await call.line.desk.ended()


async def test_spelling_after_a_merged_name_can_recover_the_patient() -> None:
    from core.clinic import Patient
    from reports.name_replay import Call

    call = Call()
    await call.begin()
    patient = Patient(511, "Sneha", "Kulkarni", date(1976, 1, 8))
    call.line.clinic.registered.append(patient)
    try:
        assert "need_name" in await call.turn("My name is Nehakulkarni, date of birth, 8th January 1976.")
        await call.turn("S N E H A, K U L K A R N I.")
        assert call.line.desk.policy.patient == patient
    finally:
        await call.line.desk.ended()


def test_microphone_problem_is_not_a_name() -> None:
    from evals.stand_in import name_in

    assert name_in(["I am having trouble with the microphone."]) is None


def test_split_correction_replaces_the_earlier_extraction() -> None:
    from evals.stand_in import name_in

    assert name_in(["My name is John Smith.", "Sorry, it's Priya.", "Raman."]) == "Priya Raman"


async def test_unconfirmed_registration_does_not_become_a_match_on_the_next_call() -> None:
    from reports.name_replay import Call

    first = Call()
    await first.begin()
    name = "My name is Uma Maheshwari, born January fifth nineteen sixty nine."
    try:
        await first.turn("I am a new patient. " + name)
        await first.turn("U M A")
        await first.turn("M A H E S H W A R I")
        assert "details" in await first.turn("555 010 2222")
    finally:
        await first.line.desk.ended()

    # Preserve the clinic's rows across calls without saying yes to the first read-back.
    second = Call()
    second.line.clinic.registered.extend(first.line.clinic.registered)
    await second.begin()
    try:
        await second.turn(name)
        assert second.line.desk.policy.patient is None
    finally:
        await second.line.desk.ended()


async def test_a_half_second_pause_inside_a_name_keeps_the_prefix(phone: Phone) -> None:
    await phone.tell(
        "I am a new patient. My name is Arjun Nair, born January first two thousand.",
        "identify_patient",
        full_name="Arjun Nair",
        date_of_birth="2000-01-01",
    )
    await phone.listen()
    await phone.tell("A R")
    await phone.time.advance(0.5)
    await phone.listen()
    await phone.tell("J U N")
    await phone.time.advance(1.5)
    await phone.listen()
    assert phone.desk.policy.newcomer is not None
    assert phone.desk.policy.newcomer.first == "Arjun"


async def test_disputing_the_name_blocks_booking_under_that_identity() -> None:
    from reports.name_replay import Call

    call = Call()
    await call.begin()
    try:
        await call.turn("My name is Maria Lopez, born March fifth nineteen eighty five.")
        assert "read_back" in await call.turn("Dr. Patel on Tuesday at ten please.")
        await call.turn("No, that is not my name.")
        await call.turn("I am Priya Raman, born July twenty first nineteen ninety.")
        await call.turn("Dr. Patel Tuesday at eleven please.")
        await call.turn("Yes please.")
        assert not any(person == 1 for person, _ in call.line.clinic.booked)
    finally:
        await call.line.desk.ended()


def test_spoken_half_hour_with_a_dot_is_not_an_exact_hour() -> None:
    from evals.stand_in import time_in

    assert time_in("tuesday at 10.30 with dr. patel please.") in ("10:30", None)


async def test_a_new_time_after_a_no_does_not_select_the_rejected_time() -> None:
    from reports.name_replay import Call

    call = Call()
    await call.begin()
    try:
        await call.turn("My name is Maria Lopez, born March fifth nineteen eighty five.")
        await call.turn("Dr. Patel on Tuesday at ten please.")
        assert call.line.desk.policy.offer.starts_at.hour == 10
        await call.turn("No thank you.")
        await call.turn("Tuesday at 11 please.")
        offer = call.line.desk.policy.offer
        assert offer is None or offer.starts_at.hour == 11
    finally:
        await call.line.desk.ended()
