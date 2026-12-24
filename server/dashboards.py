"""The dashboards: signing in, a patient's own records, and the front desk's view of all of them.

What they show about appointments comes from the clinic's system, asked fresh each time: there is no copy of
ours to be out of date. When it does not answer, they say so, and never show an empty list instead (R4). A
cancel that it did not confirm is "we don't know yet", never "done".
"""

from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from core.clinic import ClinicDown, HttpClinic
from core.when import CLINIC_TZ, Clock
from server.accounts import STAYS, Account, Accounts
from server.records import DAY, OWNER

SESSION = "account"
NO_ANSWER = "The clinic's system is not answering, so this cannot be shown right now. Try again in a minute."
NOT_SURE = "The clinic's system did not answer, so nobody knows yet whether it was cancelled. Look again in a minute."
NO_SUCH = "There is no such appointment."
WRONG = "That email and password do not match an account that can sign in. After 5 wrong tries, it waits 15 minutes."

WholeCall = Callable[[str, str, bool], Awaitable[dict[str, Any] | None]]
AskClinic = Callable[..., Awaitable[Any]]


class SignIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class Invited(BaseModel):
    token: str = Field(max_length=100)


class Welcome(Invited):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class NewPassword(BaseModel):
    old: str = Field(max_length=200)
    new: str = Field(max_length=200)


class NewPatient(BaseModel):
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    born: date


def dashboards(
    store: Accounts, clinic: HttpClinic, clock: Clock, whole_call: WholeCall, ask_clinic: AskClinic,
    wake: Callable[[], None],
) -> APIRouter:  # fmt: skip
    api = APIRouter(prefix="/api")

    async def signed_in(request: Request) -> Account:
        token = request.cookies.get(SESSION, "")
        who = await store.session(token, clock.now()) if token else None
        if not who:
            raise HTTPException(401, "Sign in first.")
        return who

    async def admin(who: Annotated[Account, Depends(signed_in)]) -> Account:
        if who.role != "admin":
            raise HTTPException(403, "Only the front desk's staff can see this.")
        return who

    async def patient(who: Annotated[Account, Depends(signed_in)]) -> Account:
        if who.role != "patient" or who.patient_id is None:
            raise HTTPException(403, "This is for patients.")
        return who

    Anyone = Annotated[Account, Depends(signed_in)]
    Admin = Annotated[Account, Depends(admin)]
    Patient = Annotated[Account, Depends(patient)]

    def start(response: Response, request: Request, who: Account, token: str) -> None:
        secure = "https" in (request.headers.get("x-forwarded-proto"), request.url.scheme)
        response.set_cookie(
            SESSION, token, max_age=int(STAYS[who.role].total_seconds()), httponly=True, samesite="strict",
            secure=secure, path="/",
        )  # fmt: skip

    async def name_of(patient_id: int) -> str:
        try:
            found = await clinic.patient(patient_id)
            return f"{found['first_name']} {found['last_name']}"
        except ClinicDown:
            return ""

    # --- signing in ------------------------------------------------------------------------------

    @api.post("/auth/sign-in")
    async def sign_in(body: SignIn, request: Request, response: Response) -> dict[str, str]:
        who = await store.sign_in(body.email, body.password, clock.now())
        if not who:
            raise HTTPException(401, WRONG)
        start(response, request, who, await store.open_session(who, clock.now()))
        return {"role": who.role}

    @api.post("/auth/sign-out")
    async def sign_out(request: Request, response: Response) -> None:
        if token := request.cookies.get(SESSION, ""):
            who = await store.session(token, clock.now())
            await store.end_session(token, clock.now())
            if who:
                await store.audit(who.id, clock.now(), "signed out")
        response.delete_cookie(SESSION, path="/")

    @api.get("/auth/me")
    async def me(who: Anyone) -> dict[str, Any]:
        name = await name_of(who.patient_id) if who.patient_id else ""
        return {"role": who.role, "email": who.email, "name": name}

    @api.post("/auth/password")
    async def change_password(body: NewPassword, request: Request, who: Anyone) -> None:
        why = await store.change_password(
            who, body.old, body.new, request.cookies.get(SESSION, ""), clock.now()
        )
        if why:
            raise HTTPException(400, why)

    # POST, not GET, with the token in the body: an address with it in would end up in access logs.
    @api.post("/auth/invite")
    async def invite_is(body: Invited) -> dict[str, Any]:
        found = await store.invited(body.token, clock.now())
        if not found:
            raise HTTPException(
                404, "This link has been used or has expired. Ask the front desk for a new one."
            )
        name = await name_of(found["patient_id"]) if found["patient_id"] else ""
        return {"role": found["role"], "first_name": name.split(" ")[0]}

    @api.post("/auth/welcome")
    async def welcome(body: Welcome, request: Request, response: Response) -> dict[str, str]:
        made = await store.accept(body.token, body.email, body.password, clock.now())
        if isinstance(made, str):
            raise HTTPException(400, made)
        start(response, request, made, await store.open_session(made, clock.now()))
        return {"role": made.role}

    # --- a patient's own -------------------------------------------------------------------------

    @api.get("/patient/appointments")
    async def my_appointments(who: Patient) -> dict[str, list[dict[str, Any]]]:
        assert who.patient_id is not None
        try:
            found = await clinic.appointments(who.patient_id)
        except ClinicDown:
            raise HTTPException(503, NO_ANSWER) from None
        now = clock.now()
        shown = [
            {"id": a["id"], "doctor": a["doctor"], "starts_at": a["starts_at"], "ends_at": a["ends_at"]}
            for a in sorted(found, key=lambda a: a["starts_at"])
        ]
        return {
            "upcoming": [a for a in shown if datetime.fromisoformat(a["ends_at"]) > now],
            "past": [a for a in reversed(shown) if datetime.fromisoformat(a["ends_at"]) <= now],
        }

    @api.post("/patient/appointments/{appointment_id}/cancel")
    async def cancel_mine(appointment_id: int, who: Patient) -> dict[str, bool]:
        assert who.patient_id is not None
        return await cancelling(who, who.patient_id, appointment_id)

    async def cancelling(by: Account, patient_id: int, appointment_id: int) -> dict[str, bool]:
        now, what = clock.now(), f"appointment {appointment_id} of patient {patient_id}"
        try:
            theirs = await clinic.appointments(patient_id)
        except ClinicDown:
            raise HTTPException(503, NO_ANSWER) from None
        it = next((a for a in theirs if a["id"] == appointment_id), None)
        if not it:
            raise HTTPException(404, NO_SUCH)
        if datetime.fromisoformat(it["starts_at"]) <= now:
            raise HTTPException(409, "This appointment has already started.")
        try:
            gone = await clinic.cancel(patient_id, appointment_id)
        except ClinicDown:
            await store.audit(by.id, now, "cancel not confirmed by the clinic", what)
            raise HTTPException(503, NOT_SURE) from None
        if not gone:
            raise HTTPException(404, NO_SUCH)
        await store.audit(by.id, now, "cancelled", what)
        return {"cancelled": True}

    @api.get("/patient/calls")
    async def my_calls(who: Patient) -> list[dict[str, Any]]:
        assert who.patient_id is not None
        return [
            call | {"conversation": [said(e) for e in await store.conversation(call["id"])]}
            for call in await store.calls_of(who.patient_id)
        ]

    @api.get("/patient/call-backs")
    async def my_call_backs(who: Patient) -> list[dict[str, Any]]:
        assert who.patient_id is not None
        return [
            {
                "id": t["id"], "asked_at": t["updated_at"], "done_at": t["done_at"],
                "doctor": t["doctor_name"], "starts_at": t["starts_at"],
            }
            for t in await store.call_backs(who.patient_id)
        ]  # fmt: skip

    # --- the front desk --------------------------------------------------------------------------

    @api.get("/admin/numbers")
    async def numbers(_: Admin) -> dict[str, Any]:
        return await store.numbers(clock.now() - 7 * DAY)

    @api.get("/admin/jobs")
    async def jobs(_: Admin, everything: bool = False) -> list[dict[str, Any]]:
        return await store.jobs(everything)

    @api.post("/admin/jobs/{task_id}/done")
    async def job_done(task_id: str, seen: datetime, who: Admin) -> None:
        if not await store.done(task_id, seen, clock.now()):
            raise HTTPException(409, "This job has changed since you read it, or it is done already.")
        await store.audit(who.id, clock.now(), "marked a job done", task_id)
        wake()

    @api.get("/admin/appointments")
    async def appointments(_: Admin, days: int = 14) -> list[Any]:
        today = clock.now().astimezone(CLINIC_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            return await clinic.schedule(today, today + timedelta(days=max(1, min(days, 90))))
        except ClinicDown:
            raise HTTPException(503, NO_ANSWER) from None

    @api.post("/admin/appointments/{appointment_id}/cancel")
    async def cancel_any(appointment_id: int, patient_id: int, who: Admin) -> dict[str, bool]:
        return await cancelling(who, patient_id, appointment_id)

    # Who works when. In the pretend clinic this is a page of ours; a real clinic's system has its own.

    @api.get("/admin/setup")
    async def setup(_: Admin) -> dict[str, Any]:
        return dict(await ask_clinic("GET", "/setup"))

    @api.get("/admin/openings")
    async def openings(_: Admin, days: int = 7, doctor_id: int | None = None) -> list[dict[str, Any]]:
        """What the agent could offer right now. The same question, asked in the same way."""
        now = clock.now()
        try:
            await clinic.doctors()
            free = await clinic.open_slots(now, now + timedelta(days=max(1, min(days, 30))), doctor_id)
        except ClinicDown:
            raise HTTPException(503, NO_ANSWER) from None
        return [{"doctor": s.doctor.name, "starts_at": s.starts_at, "ends_at": s.ends_at} for s in free]

    @api.post("/admin/setup/doctors")
    async def add_doctor(body: dict[str, Any], who: Admin) -> dict[str, Any]:
        made = await ask_clinic("POST", "/setup/doctors", json=body)
        await store.audit(who.id, clock.now(), "added a doctor", made["name"])
        return dict(made)

    @api.put("/admin/setup/doctors/{doctor_id}")
    async def change_doctor(doctor_id: int, body: dict[str, Any], who: Admin) -> dict[str, Any]:
        done = await ask_clinic("PUT", f"/setup/doctors/{doctor_id}", json=body)
        await store.audit(who.id, clock.now(), "changed a doctor's hours", str(body.get("name")))
        return dict(done)

    @api.post("/admin/setup/special")
    async def add_special(body: dict[str, Any], who: Admin) -> dict[str, Any]:
        made = await ask_clinic("POST", "/setup/special", json=body)
        await store.audit(
            who.id, clock.now(), "closed or opened some days", f"{made['first']} to {made['last']}"
        )
        return dict(made)

    @api.delete("/admin/setup/special/{special_id}")
    async def drop_special(special_id: int, who: Admin) -> dict[str, Any]:
        done = await ask_clinic("DELETE", f"/setup/special/{special_id}")
        await store.audit(who.id, clock.now(), "took back a special day", str(special_id))
        return dict(done)

    @api.get("/admin/patients")
    async def patients(who: Admin) -> list[dict[str, Any]]:
        try:
            found = await clinic.patients()
        except ClinicDown:
            raise HTTPException(503, NO_ANSWER) from None
        accounts = {a["patient_id"]: a for a in await store.everyone() if a["patient_id"] is not None}
        invites = await store.invites_open(clock.now())
        await store.audit(who.id, clock.now(), "looked at the patient list")
        return [p | {"account": accounts.get(p["id"]), "invite_until": invites.get(p["id"])} for p in found]

    @api.post("/admin/patients")
    async def add_patient(body: NewPatient, who: Admin) -> dict[str, Any]:
        # The pretend clinic's own control. A real clinic's system registers patients itself.
        made = await ask_clinic("POST", "/_patients", json=body.model_dump(mode="json"))
        await store.audit(who.id, clock.now(), "added a patient", f"patient {made['id']}")
        return dict(made)

    @api.post("/admin/patients/{patient_id}/invite")
    async def invite_patient(patient_id: int, who: Admin) -> dict[str, Any]:
        try:
            await clinic.patient(patient_id)
        except ClinicDown:
            raise HTTPException(404, "The clinic's system has no such patient, or did not answer.") from None
        token = await store.invite("patient", patient_id, who.id, clock.now())
        return {"link": f"/welcome/#{token}", "expires_at": clock.now() + timedelta(days=7)}

    @api.get("/admin/calls")
    async def calls(_: Admin) -> list[dict[str, Any]]:
        return await store.calls(OWNER, True)

    @api.get("/admin/calls/{call_id}")
    async def one_call(call_id: str, who: Admin) -> dict[str, Any]:
        found = await whole_call(call_id, OWNER, True)
        if not found:
            raise HTTPException(404)
        await store.audit(who.id, clock.now(), "looked at a call", call_id)
        return found

    @api.get("/admin/accounts")
    async def accounts(_: Admin) -> list[dict[str, Any]]:
        return await store.everyone()

    @api.post("/admin/accounts/invite")
    async def invite_admin(who: Admin) -> dict[str, Any]:
        token = await store.invite("admin", None, who.id, clock.now())
        return {"link": f"/welcome/#{token}", "expires_at": clock.now() + timedelta(days=7)}

    @api.post("/admin/accounts/{account_id}/disabled")
    async def disable(account_id: str, on: bool, who: Admin) -> None:
        if on and account_id == who.id:
            raise HTTPException(409, "You cannot disable your own account.")
        # Nobody can disable themselves, so whoever disables an admin is one who is left.
        if not await store.set_disabled(account_id, on, who.id, clock.now()):
            raise HTTPException(404)

    @api.get("/admin/audit")
    async def audit(_: Admin) -> list[dict[str, Any]]:
        return await store.audit_trail()

    @api.get("/admin/alerts")
    async def alerts(_: Admin) -> list[dict[str, Any]]:
        return await store.query("SELECT key, at, text, sent_at FROM alert ORDER BY at DESC LIMIT 50")

    return api


def said(event: dict[str, Any]) -> dict[str, Any]:
    """One line of a call, for the patient who made it."""
    data = event["data"]
    if event["kind"] == "agent":
        return {"at": event["at"], "who": "agent", "text": data.get("text", "")}
    if event["kind"] == "noise":
        return {"at": event["at"], "who": "caller", "text": "(a sound, no words)"}
    return {"at": event["at"], "who": "caller", "text": data.get("words", "")}
