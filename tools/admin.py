"""The first admin account, or another one, from the server's own machine.

    uv run python -m tools.admin        prints a link that makes one admin account. It works once, for 7 days

No password is typed here: whoever opens the link chooses their own. After the first one, admins invite each other
from the dashboard.
"""

import asyncio
import os

from core.when import Clock
from server import config
from server.accounts import INVITE_LASTS, Accounts


async def main() -> None:
    store = Accounts(config.FRONTDESK_DB)
    await store.start()
    try:
        token = await store.invite("admin", None, None, Clock().now())
    finally:
        await store.close()
    site = os.getenv("SITE_URL", "http://localhost:3000").rstrip("/")
    print(f"\n  Open this to make an admin account. It works once, for {INVITE_LASTS.days} days:\n")
    print(f"  {site}/welcome/#{token}\n")


if __name__ == "__main__":
    asyncio.run(main())
