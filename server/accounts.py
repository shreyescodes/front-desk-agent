"""Who may sign in: patients, whom the front desk invites, and the front desk's own staff.

Passwords are kept as scrypt, and the tokens in links and cookies as SHA-256, so what is in the database opens
nothing. A link from the front desk is the only way in for a patient, and it works once. A new one is also how a
forgotten password is replaced. Never in a log or in the audit: an email, a name, a birth date or a phone number.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from server.records import Records

Role = Literal["admin", "patient"]
SHORTEST, LONGEST = 10, 200  # characters. Length is what makes a password hard to guess, not symbols
TRIES = 5  # wrong passwords in a row, and the account waits
LOCKED_FOR = timedelta(minutes=15)
STAYS = {"admin": timedelta(hours=12), "patient": timedelta(days=7)}  # signed in for at most this long
INVITE_LASTS = timedelta(days=7)
SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${key.hex()}"


def password_is(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, key = stored.split("$")
        want = bytes.fromhex(key)
        got = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(want)
        )
    except ValueError:
        return False
    return hmac.compare_digest(got, want)


# Checked when nobody has that email, so that "no such account" takes as long as "wrong password" (R7).
NOBODY = hash_password(secrets.token_urlsafe())


def too_weak(password: str) -> str:
    if len(password) < SHORTEST:
        return f"Use at least {SHORTEST} characters."
    if len(password) > LONGEST:
        return f"Use at most {LONGEST} characters."
    if len(set(password)) < 4:
        return "Use more than a few different characters."
    return ""


def new_token() -> str:
    return secrets.token_urlsafe(32)


def sealed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def plain_email(email: str) -> str:
    return email.strip().lower()


@dataclass(frozen=True)
class Account:
    id: str
    role: Role
    email: str
    patient_id: int | None


def account(row: dict[str, Any]) -> Account:
    return Account(row["id"], cast(Role, row["role"]), row["email"], row["patient_id"])


class Accounts(Records):
    # --- signing in ---

    async def sign_in(self, email: str, password: str, now: datetime) -> Account | None:
        """None for a wrong email, a wrong password, a locked or a disabled account: they all look the same."""
        found = await self.query("SELECT * FROM account WHERE email = %s", plain_email(email))
        row = found[0] if found else None
        right = password_is(password, row["password"] if row else NOBODY)
        if not row:
            await self.audit(None, now, "sign-in failed")
            return None
        if row["disabled_at"] or (row["locked_until"] and row["locked_until"] > now):
            await self.audit(row["id"], now, "sign-in refused", "disabled or locked")
            return None
        if not right:
            await self._do(
                "UPDATE account SET failed = CASE WHEN failed + 1 >= %s THEN 0 ELSE failed + 1 END,"
                " locked_until = CASE WHEN failed + 1 >= %s THEN %s ELSE locked_until END WHERE id = %s",
                TRIES, TRIES, now + LOCKED_FOR, row["id"],
            )  # fmt: skip
            await self.audit(row["id"], now, "sign-in failed", "wrong password")
            return None
        await self._do("UPDATE account SET failed = 0, locked_until = NULL WHERE id = %s", row["id"])
        await self.audit(row["id"], now, "signed in")
        return account(row)

    async def open_session(self, who: Account, now: datetime) -> str:
        token = new_token()
        await self._do(
            "INSERT INTO session (token, account_id, made_at, expires_at) VALUES (%s, %s, %s, %s)",
            sealed(token), who.id, now, now + STAYS[who.role],
        )  # fmt: skip
        return token

    async def session(self, token: str, now: datetime) -> Account | None:
        found = await self.query(
            "SELECT a.* FROM session s JOIN account a ON a.id = s.account_id WHERE s.token = %s"
            " AND s.ended_at IS NULL AND s.expires_at > %s AND a.disabled_at IS NULL",
            sealed(token), now,
        )  # fmt: skip
        return account(found[0]) if found else None

    async def end_session(self, token: str, now: datetime) -> None:
        await self._do(
            "UPDATE session SET ended_at = %s WHERE token = %s AND ended_at IS NULL", now, sealed(token)
        )

    async def end_sessions(self, account_id: str, now: datetime, keep: str = "") -> None:
        await self._do(
            "UPDATE session SET ended_at = %s WHERE account_id = %s AND ended_at IS NULL AND token <> %s",
            now, account_id, sealed(keep) if keep else "",
        )  # fmt: skip

    async def change_password(self, who: Account, old: str, new: str, token: str, now: datetime) -> str:
        """Returns why not, or "". Every other place they are signed in is signed out."""
        found = await self.query("SELECT password FROM account WHERE id = %s", who.id)
        if not found or not password_is(old, found[0]["password"]):
            return "Your current password is not right."
        if why := too_weak(new):
            return why
        await self._do("UPDATE account SET password = %s WHERE id = %s", hash_password(new), who.id)
        await self.end_sessions(who.id, now, keep=token)
        await self.audit(who.id, now, "changed password")
        return ""

    # --- invites ---

    async def invite(self, role: Role, patient_id: int | None, by: str | None, now: datetime) -> str:
        """A one-time link. For a patient, a new one cancels the ones before."""
        token = new_token()
        async with self._db() as db:
            if patient_id is not None:
                await db.execute(
                    "UPDATE invite SET expires_at = %s WHERE patient_id = %s AND used_at IS NULL AND expires_at > %s",
                    (now, patient_id, now),
                )
            await db.execute(
                "INSERT INTO invite (token, role, patient_id, made_by, made_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s)",
                (sealed(token), role, patient_id, by, now, now + INVITE_LASTS),
            )  # fmt: skip
        await self.audit(by, now, f"invited {'patient ' + str(patient_id) if patient_id else 'an admin'}")
        return token

    async def invited(self, token: str, now: datetime) -> dict[str, Any] | None:
        found = await self.query(
            "SELECT role, patient_id FROM invite WHERE token = %s AND used_at IS NULL AND expires_at > %s",
            sealed(token), now,
        )  # fmt: skip
        return found[0] if found else None

    async def accept(self, token: str, email: str, password: str, now: datetime) -> Account | str:
        """The account, or why not. For a patient who has one already, this is a new password."""
        if why := too_weak(password):
            return why
        email = plain_email(email)
        if "@" not in email or len(email) > 254:
            return "That does not look like an email address."
        async with self._db() as db:
            found: Any = await (
                await db.execute(
                    "SELECT role, patient_id FROM invite WHERE token = %s AND used_at IS NULL AND expires_at > %s FOR UPDATE",
                    (sealed(token), now),
                )
            ).fetchone()  # fmt: skip
            if not found:
                return "This link has been used or has expired. Ask the front desk for a new one."
            mine: Any = None
            if found["patient_id"] is not None:
                mine = await (
                    await db.execute("SELECT id FROM account WHERE patient_id = %s", (found["patient_id"],))
                ).fetchone()
            taken: Any = await (
                await db.execute(
                    "SELECT 1 FROM account WHERE email = %s AND id <> %s", (email, mine["id"] if mine else "")
                )
            ).fetchone()
            if taken:
                return "That email is used by another account."
            if mine:
                account_id = mine["id"]
                await db.execute(
                    "UPDATE account SET email = %s, password = %s, disabled_at = NULL, failed = 0, locked_until = NULL"
                    " WHERE id = %s",
                    (email, hash_password(password), account_id),
                )  # fmt: skip
                await db.execute(
                    "UPDATE session SET ended_at = %s WHERE account_id = %s AND ended_at IS NULL",
                    (now, account_id),
                )
            else:
                account_id = str(uuid.uuid4())
                await db.execute(
                    "INSERT INTO account (id, role, email, password, patient_id, made_at) VALUES (%s, %s, %s, %s, %s, %s)",
                    (account_id, found["role"], email, hash_password(password), found["patient_id"], now),
                )  # fmt: skip
            await db.execute("UPDATE invite SET used_at = %s WHERE token = %s", (now, sealed(token)))
        await self.audit(account_id, now, "accepted an invite")
        return Account(account_id, found["role"], email, found["patient_id"])

    # --- the admin's list ---

    async def everyone(self) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT id, role, email, patient_id, made_at, disabled_at, locked_until,"
            " (SELECT max(made_at) FROM session WHERE account_id = account.id) AS last_signed_in"
            " FROM account ORDER BY role, email"
        )

    async def set_disabled(self, account_id: str, disabled: bool, by: str, now: datetime) -> bool:
        changed = await self._do(
            "UPDATE account SET disabled_at = %s WHERE id = %s", now if disabled else None, account_id
        )
        if not changed:
            return False
        if disabled:
            await self.end_sessions(account_id, now)
        await self.audit(by, now, "disabled an account" if disabled else "enabled an account", account_id)
        return True

    async def invites_open(self, now: datetime) -> dict[int, datetime]:
        found = await self.query(
            "SELECT patient_id, max(expires_at) AS until FROM invite WHERE patient_id IS NOT NULL"
            " AND used_at IS NULL AND expires_at > %s GROUP BY patient_id",
            now,
        )
        return {row["patient_id"]: row["until"] for row in found}

    # --- the audit ---

    async def audit(self, account_id: str | None, now: datetime, action: str, target: str = "") -> None:
        await self._do(
            "INSERT INTO audit (at, account_id, action, target) VALUES (%s, %s, %s, %s)",
            now, account_id, action, target,
        )  # fmt: skip

    async def audit_trail(self, limit: int = 200) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT u.at, u.action, u.target, a.email, a.role FROM audit u LEFT JOIN account a ON a.id = u.account_id"
            " ORDER BY u.id DESC LIMIT %s",
            limit,
        )

    # --- a patient's own records ---

    async def calls_of(self, patient_id: int) -> list[dict[str, Any]]:
        """Every call in which the agent matched this patient, or tried to book for them."""
        return await self.query(
            "SELECT c.id, c.started_at, c.ended_at, c.outcome FROM call c WHERE c.id IN ("
            "  SELECT call_id FROM call_event WHERE kind = 'matched' AND data->>'patient_id' = %s"
            "  UNION SELECT call_id FROM attempt WHERE patient_id = %s"
            ") ORDER BY c.started_at DESC LIMIT 50",
            str(patient_id), patient_id,
        )  # fmt: skip

    async def conversation(self, call_id: str) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT at, kind, data FROM call_event WHERE call_id = %s AND kind IN ('caller', 'agent', 'noise')"
            " ORDER BY id",
            call_id,
        )

    async def call_backs(self, patient_id: int) -> list[dict[str, Any]]:
        """What the front desk was asked to do about this patient, and whether it is done."""
        return await self.query(
            "SELECT t.id, t.call_id, t.updated_at, t.done_at, a.doctor_name, a.starts_at FROM staff_task t"
            " LEFT JOIN attempt a ON a.id = t.id"
            " WHERE a.patient_id = %s OR t.call_id IN ("
            "  SELECT call_id FROM call_event WHERE kind = 'matched' AND data->>'patient_id' = %s)"
            " ORDER BY t.updated_at DESC",
            patient_id, str(patient_id),
        )  # fmt: skip

    async def jobs(self, include_done: bool) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT t.id, t.call_id, t.text, t.updated_at, t.done_at, c.started_at AS call_started FROM staff_task t"
            " LEFT JOIN call c ON c.id = t.call_id WHERE %s OR t.done_at IS NULL"
            " ORDER BY (t.done_at IS NULL) DESC, t.updated_at DESC LIMIT 200",
            include_done,
        )  # fmt: skip
