# Put it on the internet

About 20 minutes. One container and one Postgres. It runs on any host that can run a container and lets it send UDP.
These steps are for [Railway](https://railway.com), because its small plan is enough and it deploys from GitHub.

**Not done yet:** nobody has followed these steps on a real account. The container itself has been built, started with
half a gigabyte and one processor, and called through a relay (see [what was measured](#what-was-measured)). If a step
does not match what you see, trust the host's page and fix this one.

## What you need first

| What | Where | Costs |
|---|---|---|
| This repo on GitHub, with a green `prove` | | |
| An OpenAI key, with a monthly limit of $5 set on their side | platform.openai.com | about $0.001 a call |
| A Deepgram key | deepgram.com | new accounts get $200 of credit |
| A relay key: Realtime, then TURN, then create | dash.cloudflare.com | $0.05 a GB above their free amount. A call is about 4 MB |
| A webhook for alerts, if you want them | Slack or Discord | |

Make two keys of your own. One opens the demo for visitors, the other for you:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(18)); print(secrets.token_urlsafe(18))"
```

## Steps

1. **Check that your keys work, on your own machine.** Put them in `server/.env` and run `make smoke`. A wrong key is
   much easier to find here than on a server.
2. **Railway: New project, Deploy from GitHub repo.** Pick this repo. It finds the `Dockerfile`. The first deploy stops
   with a list of what is missing. That is right.
3. **Add a database:** Create, Database, PostgreSQL.
4. **Service, Variables, Raw editor.** Paste this and fill it in:

   ```
   DATABASE_URL=${{Postgres.DATABASE_URL}}
   OPENAI_API_KEY=
   DEEPGRAM_API_KEY=
   GUEST_KEY=
   OWNER_KEY=
   TURN_KEY_ID=
   TURN_KEY_TOKEN=
   ALERT_URL=
   RAILWAY_DEPLOYMENT_DRAINING_SECONDS=480
   ```

   The last line gives calls that are going on eight minutes to finish when a new version goes out.
5. **Service, Settings.** Health check path: `/health`. Networking: generate a domain. Switch on **Wait for CI**, so that
   only a commit with a green `prove` goes out.
6. **Ring it from your machine:**

   ```bash
   uv run python -m tools.check "https://YOUR-COPY.up.railway.app/?key=YOUR-GUEST-KEY"
   ```

   Nine lines, all `ok`. "Heard 5.0 seconds of the greeting" is the one that matters: it means that sound gets through.
7. **Open your own link,** `https://YOUR-COPY.up.railway.app/?key=YOUR-OWNER-KEY`, make a few calls, and tick "Let every
   visitor see this call" under the good ones. A visitor who only looks will see those.
8. **Make the first front-desk account.** With the database's public address from Railway (Postgres, Connect):

   ```bash
   DATABASE_URL="postgresql://..." SITE_URL="https://YOUR-COPY.up.railway.app" uv run python -m tools.admin
   ```

   It prints a link that works once, for 7 days. Whoever opens it chooses an email and a password. After that, staff
   invite each other, and patients, from `/admin/`.
9. **Give away the other link.** Put it in the README, and in the repo's secrets as `DEMO_LINK`: then GitHub rings the
   copy every morning and sends you an email if it does not answer.

## What it costs to run

- **Asleep when nobody calls.** It asks the database nothing while there is nothing to do, so a host that puts quiet
  services to sleep can do so. The next visitor waits while it starts: 4 seconds here, longer on a slower machine.
- **Awake all day,** the memory of the container and the database is about half a gigabyte. At $10 a GB a month that is
  $5, which is what Railway's $5 plan includes.
- **Calls** are stopped at $2 a day (`DOLLARS_PER_DAY`). A booking of one minute comes to about 3 cents at list prices.

**Where it does not fit:** Vercel runs functions, and this needs a process that stays up during a call. Render's free
plan has a tenth of a processor, and one call needs about a sixth.

## What was measured

Real WebRTC calls on one processor core, with stand-ins for the model and the speech services. `make load` does it again.

| Calls at once | Runs | Booked | Half of the replies within | 95 in 100 within | Stutters in a run | One core |
|---|---|---|---|---|---|---|
| 1 | 1 | 1 of 1 | 0.7 s | 0.8 s | 0 | 17% |
| 2 | 1 | 2 of 2 | 0.8 s | 1.0 s | 0 | 29% |
| 4 | 5 | 20 of 20 | 0.8 to 0.9 s | 0.9 to 1.2 s | 0 to 6 | 46 to 55% |
| 6 | 3 | 18 of 18 | 0.8 to 0.9 s | 0.9 to 1.0 s | 0 to 6 | 58 to 64% |
| 8 | 5 | 38 of 40 | 0.8 to 1.6 s | 0.9 to **3.1 s** | 0 to 45 | 70 to 88% |
| 12 | 1 | 12 of 12 | 1.8 s | 2.6 s | 71 | 95% |

**Six calls for each core.** Eight is the edge: three of the five runs were as smooth as with four calls, and in two of them
replies took three seconds. (The first run of eight was a smooth one, and for an hour this page said eight.) A stutter
is a gap of more than a tenth of a second in the sound. Of the two that were not booked with eight, one was misunderstood by the stand-in for the model, and
the reason for the other was not kept. Nor was the result of a sixth run of eight. The real services add their own time to every reply.

**Memory** is what a small plan runs out of first. In the container with half a gigabyte, four calls at once, again and
again: it grew to 457 MB in the first 12 calls and was still 456 MB after 24. So four at once fit, and six need a bigger
plan. The limit is set to two (`CALLS_AT_ONCE`).
