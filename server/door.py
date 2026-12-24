"""Who is asking. Two links open this copy: one for visitors, one for its owner.

The key is in the link, https://.../?key=..., so that somebody who gets it in a message has nothing to type. It is
swapped for a signed cookie at once. With no keys set there is no door, and whoever is here is the owner. That is
right on your own machine, and tools/serve.py refuses to start a public copy like that.
"""

import base64
import hashlib
import hmac
import json
import re
import sys
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from server.config import GUEST_KEY, OWNER_KEY
from server.records import OWNER

if (GUEST_KEY or OWNER_KEY) and (min(len(GUEST_KEY), len(OWNER_KEY)) < 16 or GUEST_KEY == OWNER_KEY):
    # A visitor who knows both halves of the secret below could make themselves the owner.
    sys.exit("Set both GUEST_KEY and OWNER_KEY, to different values of 16 characters or more, or neither.")

COOKIE = "visitor"
# Patients and staff sign in with an account (server/accounts.py), which these check for themselves. The rest of
# the demo, and every call, still needs the key. Scripts and styles hold nobody's data.
SIGNED_IN = (
    "/api/auth/",
    "/api/admin/",
    "/api/patient/",
    "/login",
    "/welcome",
    "/admin",
    "/patient",
    "/_next/",
)
MONTH = 30 * 24 * 3600
CLOSED = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Front desk agent</title><body style="font:1.1rem/1.5 system-ui;max-width:32rem;margin:4rem auto;padding:0 1rem">
<h1 style="font-size:1.5rem">This demo opens with the link it was sent with.</h1>
<form><label>Or type the key: <input name="key" autocomplete="off" required></label> <button>Open</button></form>"""


@dataclass(frozen=True)
class Visitor:
    id: str
    owner: bool = False
    # The made-up patient they play. Their own, so that no visitor can spoil another one's call.
    patient_id: int = 0
    name: str = ""
    born: str = ""


def sign(visitor: Visitor) -> str:
    body = base64.urlsafe_b64encode(json.dumps(asdict(visitor)).encode()).decode()
    return f"{body}.{_seal(body)}"


def read(cookie: str) -> Visitor | None:
    body, _, seal = cookie.rpartition(".")
    if not hmac.compare_digest(seal.encode(), _seal(body).encode()):
        return None
    try:
        return Visitor(**json.loads(base64.urlsafe_b64decode(body)))
    except TypeError:  # ours, from a version that kept other things in it
        return None


def _seal(body: str) -> str:
    """Changing either key closes every cookie that was given out."""
    secret = hashlib.sha256(f"{GUEST_KEY}/{OWNER_KEY}".encode()).digest()
    return hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()


def remember(response: Response, visitor: Visitor, request: Request) -> None:
    secure = "https" in (request.headers.get("x-forwarded-proto"), request.url.scheme)
    response.set_cookie(
        COOKIE, sign(visitor), max_age=MONTH, httponly=True, samesite="lax", secure=secure, path="/"
    )


def with_key(key: str) -> Visitor | None:
    for right, visitor in ((OWNER_KEY, Visitor(OWNER, owner=True)), (GUEST_KEY, Visitor(uuid.uuid4().hex))):
        if right and hmac.compare_digest(key.encode(), right.encode()):
            return visitor
    return None


async def door(request: Request, go_on: Callable[[Request], Awaitable[Response]]) -> Response:
    """Every request comes through here."""
    if request.url.path == "/health":  # the host asks this one, and it has no cookie
        return await go_on(request)
    if request.url.path.startswith(SIGNED_IN):
        return protect(await go_on(request))
    visitor = read(request.cookies.get(COOKIE, "")) or (None if GUEST_KEY else Visitor(OWNER, owner=True))
    if (key := request.query_params.get("key")) is not None:
        found = with_key(key)
        # A link that is opened again must not turn the visitor into somebody new.
        if found and not (visitor and visitor.owner == found.owner):
            visitor = found
        if found and visitor:
            response: Response = RedirectResponse("/", 303)  # so the key does not stay in the address bar
            remember(response, visitor, request)
            return protect(response)
    if not visitor:
        if request.url.path.startswith("/api"):
            return protect(JSONResponse({"detail": "Open this demo with the link you were sent."}, 401))
        return protect(HTMLResponse(CLOSED, 401))
    request.state.visitor = visitor
    return protect(await go_on(request))


def protect(response: Response) -> Response:
    response.headers["Content-Security-Policy"] = POLICY
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def policy(page: Path) -> str:
    """The pages may run their own scripts and talk to this server. Nothing else, whatever ends up in a transcript.

    page: one page, or the folder of all of them. Every page has scripts of its own."""
    pages = sorted(page.rglob("*.html")) if page.is_dir() else [page] if page.exists() else []
    # Next.js puts the page's data in scripts that have no address.
    found = [
        x
        for one in pages
        for x in re.findall(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", one.read_text(), re.S)
    ]
    inline = list(dict.fromkeys(found)) if page.is_dir() else found
    hashes = "".join(f" 'sha256-{base64.b64encode(hashlib.sha256(x.encode()).digest()).decode()}'" for x in inline)  # fmt: skip
    return (
        f"default-src 'self'; script-src 'self'{hashes}; style-src 'self' 'unsafe-inline'; media-src 'self' blob:;"
        " frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )


PAGE = Path(__file__).parent.parent / "trace" / "out"
POLICY = policy(PAGE)
