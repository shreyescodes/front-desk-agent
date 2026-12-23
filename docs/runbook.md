# When something is wrong

For whoever gets the message, at whatever hour. The first thing to do is always the same:

```bash
uv run python -m tools.check "https://YOUR-COPY/?key=YOUR-GUEST-KEY"
```

## The alerts

| It says | It means | Do this |
|---|---|---|
| **A caller was told they are booked and the clinic has nothing** | The one thing that must never happen. Every "you're booked" is checked with the clinic again, seconds later | Stop taking calls: set `CALLS_AT_ONCE=0`. Call the patient. Keep the call's page before the words are deleted. Do not switch it on again until a test shows how it happened |
| The clinic has not settled a booking for 3 minutes | Its system is down or very slow. Callers are being told that it is not confirmed, which is true | Nothing here is broken. Ask the clinic. The jobs for the front desk are on the page |
| The line went dead in the middle of a call | The bot crashed or was killed. It has been started again already | Look for `ERROR` just before that time in the log. The front desk has a job to call the person back |
| DeepgramSTTService, DeepgramTTSService or OpenAILLMService returned errors | Nearly always a key that was changed, or credit that ran out | Their dashboard, then their status page. New key: change the variable, and the host starts a new copy |
| The relay service did not answer | Calls connect and nobody hears anything | Cloudflare's dashboard and status page. Are `TURN_KEY_ID` and `TURN_KEY_TOKEN` still right? |
| $1.70 of $2.00 spent in 24 hours | Somebody likes it, or the link has leaked | The calls are on your own page. New `GUEST_KEY`: the old link and everybody's cookie stop working at once |

One thing that went wrong is one message. If the webhook itself is away, it is sent later. The log has them all as `ALERT`.

## No alert, and it does not work

- **No answer at all.** The daily check from GitHub finds this one. The host's page shows why the last start failed. The
  first line of the log says which setting is missing, if that is it.
- **"The agent is on other calls".** `GET /health` first. The office asks the bot who is on the line, so a crashed call
  does not hold a place for longer than 20 seconds.
- **It connects, and there is silence.** Sound does not get through. Run the check above: if it hears the greeting, the
  problem is the caller's network. If not, it is the relay.
- **"Today's calls are used up".** Raise `DOLLARS_PER_DAY`, or wait. It counts the last 24 hours.

## A bad version went out

Roll back first and look for the reason afterwards. On Railway: Deployments, the last good one, Redeploy. Calls that are
going on are finished by the version that took them.

This works because the database only ever gets additions. A new file in `core/migrations/` may add a table or a column,
and the version before it must still run on the result. To remove something, first ship a version that no longer uses it,
and take it away in the one after.

## The database is gone

Bookings are not in it. They are in the clinic's system. What is lost is what we were still finding out, and the jobs for
the front desk.

```bash
OURS="${DATABASE_URL%/*}/frontdesk"                                     # our database, on the same server
pg_dump "$OURS" -Fc > frontdesk.dump                                    # take a copy
pg_restore --clean --if-exists --dbname="$OURS" frontdesk.dump          # put it back
```

Nothing takes a copy on its own yet. For a demo that is all right. For a clinic it would not be.

## What this does not have

Written down so that nobody finds out at night: no second machine, so if this one is down, nobody answers. No backups on
a schedule. No list of who looked at what. One key for all visitors, so one of them cannot be shut out alone. And no
person on call, except you.
