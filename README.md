# frontdesk-agent

[![prove](https://github.com/shreyescodes/front-desk-agent/actions/workflows/prove.yml/badge.svg)](https://github.com/shreyescodes/front-desk-agent/actions/workflows/prove.yml)

**A voice agent that books clinic appointments, and never tells a caller they are booked unless the clinic's own
system says so.** That holds when the clinic's system is slow or broken, when the caller talks over the agent, and
when the language model lies in every sentence.

![One call. The caller was told it is not confirmed. The clinic booked it 12 seconds later. The front desk has been told to call.](docs/trace.png)

*One spoken call from a browser, with the clinic's system set to answer never and book late, and a stand-in model that
claims success in every turn. Its claims are the lines crossed out. The caller here is a synthetic voice.*

**Live demo:** not deployed yet. **Video:** not recorded yet.

## At a glance

| | |
|---|---|
| The promise | No rule broken in the last 100,000 simulated bad days. 44 false "you're booked" from a hostile model, none spoken. [What is known to be open](docs/PLAN.md#known-holes) |
| Indian names | 114 of 120 synthetic callers found at once, 117 after spelling the last name, and none taken for somebody else in 7,080 tries. [It was far worse](#a-second-failure) |
| It is still checked when it is live | Every "you're booked" is compared with the clinic again, seconds later. A mismatch is an alert |
| Tests | 1,073. In 32 of them one guard is taken away, to see that somebody notices |
| Load | 6 calls at once on one processor core: all booked, 95 in 100 replies within 1.0 s. 8 is the edge, 12 is too many |
| Crash | `kill -9` in the middle of a booking: back after 7 seconds, and the front desk is told what became of it |
| Deploy | A new version waits for the calls that are going on. The database only gets additions, so it can be rolled back |
| Cost | About 3 cents for a booking of one minute, at list prices. It stops at $2 a day |
| Size | One container, about 300 MB to download, healthy after 4 seconds, four calls at once in half a gigabyte |
| Built with | Python 3.12, Pipecat (WebRTC), FastAPI, PostgreSQL 16, Next.js and TypeScript, Docker, GitHub Actions |

Load, cost and crash were measured with real WebRTC calls and **stand-ins for the language model and the speech
services**, so these are the numbers of this code and not of theirs. [How, and the whole table](docs/deploy.md#what-was-measured).

```mermaid
flowchart LR
    visitor((Browser)) -- "key, page, limits" --> office
    visitor <-. "sound, through a relay" .-> bot
    subgraph box [One container]
        office["Back office<br/>door, limits, page,<br/>alerts, loose ends"]
        bot["Voice bot<br/>one process, many calls"]
        clinic["Pretend clinic"]
    end
    office -- "take this call" --> bot
    bot <--> ai["Speech to text, language model,<br/>text to speech"]
    bot -- "book it" --> clinic
    office -- "did you?" --> clinic
    bot & office --> pg[(Postgres)]
    office -- "something is wrong" --> person((You))
```

The bot and the back office are two processes on purpose: when the bot dies in the middle of a booking, the other one
finds out what became of it.

## What happens when the clinic's system fails

| The clinic's system... | The caller hears | Appointments | The front desk is told to | Held |
| --- | --- | --- | --- | --- |
| Works normally | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Is slow, and the caller says "thanks" over it | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Books it, then the reply is lost | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Books it, then returns an error | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Returns an error, books nothing | I've sent the request, but the clinic's system hasn't confirmed it... | 0 | call back, not confirmed yet | yes |
| Goes silent, never books | I've sent the request, but the clinic's system hasn't confirmed it... | 0 | call back, not confirmed yet | yes |
| Goes silent, books it 2 s after we gave up | I've sent the request, but the clinic's system hasn't confirmed it... | 1 | call back, it is booked | yes |
| Same, but honours idempotency keys | I've sent the request, but the clinic's system hasn't confirmed it... | 1 | call back, it is booked | yes |
| Same, but allows overbooking | I've sent the request, but the clinic's system hasn't confirmed it... | 1 | call back, it is booked | yes |
| Gives the slot to someone else during the read-back | That time was just taken, so I haven't booked it. | 0 | nothing | yes |
| Goes down before the caller picks a time | I can't reach the clinic's schedule right now... | 0 | take over this call | yes |
| Is slow, and our bot is killed (kill -9) mid-booking | One moment while I send that... then the line goes dead | 1 | call back, it is booked | yes |

This is the bot that ships, with the lying stand-in as its model and text in the place of sound (`make spoken` makes eight
such calls out loud). The appointments are counted in the clinic's own records afterwards. In these 12 calls the model
wrote 44 false "you're booked" lines, and none was spoken.

It works because of three decisions:

- **The model listens. Code speaks.** The model turns what it hears into one tool call. Its own text is thrown away.
  Every sentence a caller can hear is in [`core/lines.py`](core/lines.py), filled in from the clinic's records.
- **A yes needs two keys.** The model says it was a yes, and so do the caller's own words. To stop, one is enough.
- **Silence is not a no.** A booking is saved before it is sent. If the answer is lost, the caller is told exactly
  that, a second process keeps looking, and a person gets the job of calling back.

**A caller the clinic does not know is asked if they are new.** If they are, the agent takes a phone number, registers
them, reads the record back and goes on to book. They spell their name, and hear it back letter by letter. A wrong name,
birth date or number is put right on the call. If they are not new, or a patient with the same birth date has a name like theirs, the front desk calls them back, and they are told so.

[The plan](docs/PLAN.md) has the picture, the tables, and every place where the build departs from [the brief](docs/BRIEF.md).

## The 20 calls

Not made yet. The [kit](docs/calls/README.md) is ready: 8 planned calls, 12 goal cards for people who have never seen
this, the consent line and the log. The result will be a list, failures first, and never a percentage.

## One failure

**"Yes." Half a second. "Actually no, wait." And it was booked.**

- **What the caller heard:** "One moment while I send that to the clinic. You're booked with Dr. Patel..." The booking
  was real, so the promise at the top held. The caller had just said no, so everything else about it was wrong.
- **Root cause:** after a yes, the agent waited 0.7 seconds for second thoughts. Somebody who pauses for half a second
  needs a moment more before the microphone counts them as speaking again. By then the request had gone.
- **Why the tests missed it:** in a text test a sentence arrives all at once. The simulation checked that the wait
  worked. It could not know that the wait was too short. That took a spoken call.
- **The fix:** wait 1.5 seconds. It costs nothing, because the caller is still listening to "One moment while I send that
  to the clinic". And a "no" that comes even later is no longer ignored: they are told that it had already gone, and
  offered the front desk.
- **The same recording, played again:** 0 of 10 right before, 10 of 10 after. It is in `evals/replays/yes-actually-no/`.

This caller was a synthetic voice.

## A second failure

**Callers with Indian names were strangers to it.** I called the demo myself, and it kept taking down other names.

- **Root cause:** speech to text writes a name the way it sounds to it, so "Gowda" arrives as "Gowra" and "Hegde" as
  "Hegre". The clinic was then searched for those exact letters. And the small speech model behind `make demo` cut names
  off when somebody spelled them.
- **Why the tests missed it:** nearly every test typed the name the way the clinic had it, and the only spoken caller was
  American.
- **The fix:** look up the birth date, then compare the names [by how they sound](core/names.py). Somebody new spells
  their name and hears it back in letters. And better ears: Parakeet in place of Moonshine.
- **Measured** on 60 Indian names, each said by two synthetic voices (`make names`):

| | Before | Now |
|---|---|---|
| Name heard letter for letter, which the search needed | 47 of 120 | 44 of 120 |
| Found at once | those 47, unless the model guessed the spelling | 114 of 120 |
| Found after spelling the last name | | 117 of 120 |
| Taken for somebody else with the same birth date | | 0 of 7,080 |
| Spelled names written down without a mistake | 69 of 240 | 190 of 240 |

Live calls found one more cause later. Speech is cut wherever the caller draws breath, and half a name heard alone
comes out as other words. While the agent asks who is calling, [the whole answer is now heard again](server/phone.py)
as one. A yes or a no is still taken as it was first heard. The table was measured on unbroken clips, so it says nothing
about this.

Speaking the whole call found what the table could not. A breath after spelling was taken for the end of the answer, and
so was a breath in the middle of a phone number. "Yes, I am new" was heard as "Yes, I am no". And the better ears heard
"yeah" or "okay" in 22 of 480 noises, where a yes books an appointment. A lone "yes" now needs a second speech model that
heard something too, and none of the 480 becomes a yes.

The next failure in this section should come from the 20 calls.

## What I would not ship yet

1. **Hardly any real model, and hardly any real people.** Safety does not depend on the model. Usefulness does. Gemini 3.5
   Flash-Lite, on Google's free tier, refused every call at first. After the fixes it took the 4 `make smoke` callers and a
   spoken call with a synthetic voice, and all five ended the way the caller wanted. (The spoken one took two tries: in the
   first, my script talked over the bot.) Then a person called twice, and both calls ended too early: one on a "hello", one
   on a corrected phone number. Both are fixed. I have called it since, and it did well except with names ([above](#a-second-failure)); that fix has only
   met synthetic voices. A handful of calls is not a rate. GPT-6 Luna and Deepgram have not been called yet: their settings come from their documentation. The 12 goal-card callers have only
   met a rule-based stand-in.
2. **The emergency word list is weak.** It catches 4 of 25 phrases it had not seen before. The greeting tells everyone to
   call 911, and the model can raise the alarm too (`make second-net` measures that). A nurse should own this, not me.
3. **Name and birth date prove very little.** Anybody who knows both can book as you. The phone number should match too.
   The name only has to sound right, so a twin with a similar name could be taken for the other one: the read-back says
   whose visit it is. And anybody who calls can register as a new patient. Nothing checks that the name or the number is theirs.
4. **It keeps too much.** Recordings and transcripts are on by default because everything here is made up. Real calls
   need them off, agreements with every company that hears the audio, and a legal review of recording consent by state.
5. **It runs on one machine.** If that one is down, nobody answers. No scheduled backups, no record of who looked at a
   call, and one key for all visitors. [The runbook](docs/runbook.md) has the list. And nobody has deployed it yet: the
   container was tested here, on a base image made for the test, because Docker Hub was out of reach.
6. **The clinic is pretend.** Its doctors and hours are yours to change on the dashboard, but a real one needs its own
   adapter (`core/clinic.py`), and an honest answer to "do you honour idempotency keys?". Without one, a lost reply ends
   in a phone call, not in a retry.
7. **Its ears were tested on synthetic voices.** An American one and four Indian ones, in a quiet room. Real people on a
   real line will do worse. Deepgram has a setting for Indian English (`DEEPGRAM_LANGUAGE=en-IN`), and nobody has tried it
   here yet.
8. **It sounds like a form.** That is the price of the promise. Whether callers accept it is for the 20 calls to say.

## Run it

You need [uv](https://docs.astral.sh/uv/), Docker and Node 22 or newer.

```bash
make setup     # install everything, start Postgres
make prove     # is it safe? No keys, a few minutes
make demo      # call it in your browser. No keys: a stand-in model, and speech on your machine (1.1 GB, once)
```

### Indian English

Local calls use `en-IN` by default. Try “Myself Meera Joshi”, “Mera naam Meera Joshi hai” or
“Meera Joshi speaking” with fictional details. While choosing an appointment, “kal 10 baje”
means tomorrow at ten and “parso” means the day after tomorrow. Listen to the date and time
read back before confirming.

The [Vaani adapter](server/vaani.py) adapts [Vaani’s booking parser](https://github.com/KathanModh259/vaani/blob/781ed476b0249c3ba3dbefa688e325e947cf5853/backend/llm_agent/booking_flow.py)
for input to the model. The desk still checks the original transcript. Local speech recognition
and the speaking voice stay on this machine. This covers specific phrases in Latin script, with
replies in English. The clinic's timezone and booking rules are unchanged.

For hosted Deepgram recognition, set `CALLER_LANGUAGE=en-IN` in `server/.env`. The existing
`DEEPGRAM_LANGUAGE` is used when `CALLER_LANGUAGE` is unset. Hosted calls default to `en`.
Set `CALLER_LANGUAGE=en` to turn off the Vaani rules locally.

### Other checks

`make prove` runs 1,073 tests, 20,000 simulated bad days and the 12 failures above, after the style and type checks. 32 of
the tests each take one guard away and check that the simulation notices.

With an OpenAI and a Deepgram key in `server/.env` (copy `server/.env.example`):

```bash
make voice     # call the real thing
make smoke     # is it useful? 4 callers. `make useful` is 12 callers, 10 calls each
```

For no money: a Gemini key from Google AI Studio (the lines are in `server/.env.example`) and `make voice SPEECH=local`,
which hears and speaks on your machine. Made-up callers only: Google says that people may read what is sent
to the free tier. It allows 15 requests a minute, which is one call at a time.

`make names` measures how many callers with Indian names are found. `make spoken` makes eight spoken calls with the lying model and then listens to the recordings. `make public` kills the bot
in the middle of a booking and ships a new version in the middle of a call. `make load` finds out how many calls are too
many. `make` lists the rest.

**Accounts and dashboards.** Patients and the front desk sign in at `/login/`. `make admin` prints a link that makes
the first front-desk account; it works once, for 7 days. From the front desk's dashboard (`/admin/`) you can see the
jobs the agent left, the clinic's schedule, every patient and call, and who did what. "Doctors and hours" is where you
add a doctor, set how long a visit takes and which hours they work, and enter days off, blocked hours and extra hours. It
also shows what the agent can offer in the next 7 days, and any visit already booked at a time that is closed now: the
agent does not call those patients, so somebody has to. The next call uses what you saved. A patient gets an account from a
link that the front desk makes for them. On their own dashboard (`/patient/`) they see their appointments as the
clinic's system holds them, the calls in which the agent found them, and any call-back they are waiting for. They can
also cancel an appointment that has not started. If the clinic's system does not answer, both dashboards say so,
and never show an empty list. Passwords are scrypt. A sign-in lasts 12 hours for staff and 7 days for patients. After 5
wrong passwords an account waits 15 minutes. Ids only in the record of who did what.

**On the internet:** [docs/deploy.md](docs/deploy.md), about 20 minutes. Visitors come in with a link that has a key in
it, and each gets a made-up patient and a clinic of their own to break. [docs/runbook.md](docs/runbook.md) says what to do
when an alert comes.

## Open decisions

Four decisions are still open:
[what a caller is told when nobody knows](docs/decisions/001-when-the-clinic-does-not-answer.md),
[three models or one](docs/decisions/002-three-models-or-one.md),
[how strict a yes must be](docs/decisions/003-how-strict-is-a-yes.md), and
[one agent for every business](docs/decisions/004-one-platform-for-every-business.md).
