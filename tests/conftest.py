"""A real clinic process and two real databases for the tests that need them."""

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest

from core.store import MemoryStore, PgStore, Store
from server.config import PG
from tests.phone import Phone
from tools.db import drop, ensure

CLINIC = "http://127.0.0.1:8097"
STORE_DB, CLINIC_DB = f"{PG}/frontdesk_test", f"{PG}/clinic_test"


@pytest.fixture(scope="session")
def clinic_url() -> Iterator[str]:
    drop(CLINIC_DB)
    ensure(CLINIC_DB)
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "clinic.app:app",
            "--port",
            "8097",
            "--log-level",
            "warning",
        ],
        env=os.environ | {"CLINIC_DB": CLINIC_DB},
    )
    try:
        wait_for(f"{CLINIC}/doctors")
        yield CLINIC
    finally:
        process.kill()  # not terminate: it would wait for the requests it is holding on purpose
        process.wait()


@pytest.fixture(scope="session")
def store_db() -> str:
    drop(STORE_DB)
    ensure(STORE_DB)
    return STORE_DB


@pytest.fixture
async def pg_store(store_db: str) -> AsyncIterator[PgStore]:
    store = PgStore(store_db)
    await store.start()
    yield store
    await store.close()


@pytest.fixture(params=["memory", "postgres"])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[Store]:
    if request.param == "memory":
        yield MemoryStore()
        return
    pg = PgStore(request.getfixturevalue("store_db"))
    await pg.start()
    yield pg
    await pg.close()


def wait_for(url: str, seconds: float = 20) -> None:
    until = time.time() + seconds
    while time.time() < until:
        try:
            if httpx.get(url, timeout=1).status_code < 500:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"nothing answered at {url}")


@pytest.fixture
async def phone() -> AsyncIterator[Phone]:
    phone = Phone()
    await phone.desk.start()
    assert phone.said() == ["greeting"]
    await phone.listen()
    yield phone
    for job in asyncio.all_tasks() - {asyncio.current_task()}:
        job.cancel()
