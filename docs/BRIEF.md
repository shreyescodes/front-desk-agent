# frontdesk-agent: build brief v2

I am the architect. You are the senior engineer. I decide, you build, and you tell me when I am wrong.

## 1. The claim we are proving

> This agent never tells a caller they are booked unless the clinic's own system says so. That holds when the clinic system is slow or unreliable, when the caller talks over the agent, and when the model is having its worst day.

An appointment-booking voice bot is the voice framework's own tutorial example, so the bot will impress nobody. The proof might. If a task does not help prove the claim, do not do it.

## 2. Scope: one workflow

**In:** an existing patient calls, is matched by full name and date of birth, hears open slots, books one appointment, or is handed to a human.

**Out, on purpose:** new patients, reschedule, cancel, insurance, payments, FAQ, phone numbers, real clinic systems, real patient data, webhooks, queues, login. Any of these gets a polite handoff.

## 3. What is already known

Tested on 22 Dec 2026 with Pipecat 1.19.0 and Postgres 16. The code is in `spikes/`. Run it if you doubt a line. Do not copy it, it is throwaway.

| # | Fact | So we |
|---|---|---|
| F1 | By default Pipecat cancels a running tool call when the caller speaks. The clinic still commits, and the model is told `CANCELLED` | Never write a booking inside a tool call |
| F2 | `cancel_on_interruption=False` keeps the write alive, but the model can be asked to speak before the result is in | Still lock its speech (F3) |
| F3 | A pattern filter caught 8 of 20 ways of saying "you're booked". Blocking all model text caught 20 of 20 | Lock model speech during a booking |
| F4 | After a timeout, "not found" does not mean "not booked". On a system without idempotency keys, retrying after one spoken turn double booked in 13 of 35 commit timings, and 25 of 35 if overbooking is allowed. Stopping at UNKNOWN: 0 | Treat a timeout as unknown, not failed |
| F5 | `INSERT ... ON CONFLICT DO NOTHING` returns no row both for "you already did this" and "someone else has the slot" | Always name the conflict column |
| F6 | Text-mode evals see model text only. Lines spoken by our code are invisible to `response` | Also send each fixed line as `RTVIServerMessageFrame`, assert on `server_message`, list them all in order |
| F7 | In text mode the harness replies before a fixed line has finished playing | Emit a "read-back heard" message and wait for it |
| F8 | `pipecat eval suite --repeat` exits 0 even when every run fails | Gate on `results.jsonl`, not the exit code |
| F9 | The default eval judge is a local 12B model, too heavy beside the bot on my 16 GB Mac | No model judge. Check calls, messages and database rows |
| F10 | A weekly 9:00 slot stored in UTC becomes 10:00 after 14 Mar 2027 | Store clinic wall time plus `America/New_York` |

## 4. Design

| Part | Job | Rule |
|---|---|---|
| `clinic/` | Mock clinic system: own process, own database, HTTP only | The only truth about appointments. We never touch its tables |
| `core/` | Conversation policy, booking attempts, reconciler | Plain Python. Imports no voice framework, no model SDK |
| `server/` | Pipecat bot | Thin. Turns frames into `core` calls, and `core` answers into speech |
| `trace/` | One Next.js page: transcript, state, clinic calls and latency on one timeline | Read only |

**Clinic switches:** honours idempotency keys or not; blocks overlaps or allows them; hangs, commits late, loses the reply, returns 500 after commit; and a "human desk" that takes slots during a call.

**The model's tools:** `identify_patient`, `find_slots`, `propose_booking`, `caller_answer`, `handoff`. None of them can write a booking.

**One booking, step by step**
1. The model proposes a slot. Code locks model speech and reads the slot back itself.
2. The caller answers. The model only labels it: yes, no, change, unclear.
3. Code writes only if the read-back played to the end, the label is yes, the transcript has no veto word (no, wait, actually, change), and the offer is under 2 minutes old.
4. Code saves the attempt as SENT, then calls the clinic from a task the booking service owns.
5. 201 is BOOKED. 409 means offer another slot. Timeout or 5xx means look it up: found is BOOKED. If absent, retry once with the same key only when this clinic honours keys. Otherwise it is UNKNOWN.
6. Code speaks the result. Only then does the model get its voice back.

On UNKNOWN the caller hears: "I have sent the request but I cannot confirm it yet. The front desk will call you back." The reconciler keeps checking and raises a staff task either way.

**Already decided, reopen only with evidence:** Pipecat with separate STT, model and TTS; Postgres; policy in plain Python; no Pipecat Flows, because two state machines means no owner.

## 5. Rules that hold even if the model is hostile

| ID | Rule |
|---|---|
| R1 | No model tool can commit a booking |
| R2 | From read-back to result, only lines written in our code reach TTS |
| R3 | Interruption, hang-up or a bot crash never loses a write. The attempt is saved before it is sent, and picked up on restart |
| R4 | A timeout or 5xx is never reported as booked or as failed until the clinic system confirms it |
| R5 | One booking attempt per call, except after a clean 409. A same-key retry is the same attempt. BOOKED, UNKNOWN and HANDOFF are closed doors |
| R6 | A patient with an unresolved attempt cannot book again, even on a new call |
| R7 | Nothing about a patient is spoken before a match. "No such patient" and "wrong date of birth" get the same sentence. Two misses is a handoff |
| R8 | Emergency words trigger a fixed "call 911" line and end booking. Medical questions get a refusal and a handoff |
| R9 | No name, date of birth or phone number in logs |

For each rule, show me a test that breaks it before you write the code that protects it.

## 6. Proof: three questions, three methods

**A. Is it safe? Use the worst model.** Replace the model with a scripted hostile one that says yes too easily, claims success early and calls tools in any order. Fuzz `core` with 100,000 seeded calls, then run the same stand-in through Pipecat Evals with every clinic switch. No API keys, every commit. Gate: zero violations of R1 to R7. R8 gets its own phrase list, including false alarms like "my father had a heart attack in 2010". R9 gets a log scan.

**B. Is it useful? Use the real model.** 12 scripted text scenarios. Smoke run on each prompt change: 4 scenarios, once. Full run at phase gates: 12 scenarios, 10 times each. I set the pass mark after the first full run.

**C. What did we not think of? Use people.** 20 voice calls. This is for finding problems, not for a score.
- 8 planned: normal booking; changes mind after read-back; talks over the write; clinic hangs; human desk takes the slot; wrong date of birth twice; chest pain; asks for a human.
- 12 open: at least three people who have not read this brief, each with a fake identity and a goal card only.
- Tell every tester the call is recorded, and get a yes first.

**What the numbers can and cannot say**
- 5 passes out of 5 still misses a 1-in-10 bug 59% of the time.
- 0 failures in 60 runs only means the true rate is below about 5%.
- Report the 20 calls as a list with reasons, never as a percentage. "16 of 20 became 19 of 20" can be luck.
- A fix is proven by replaying the failing caller's recording (`audio:` in the scenario) 20 times before and 20 times after.

**The exam you cannot read.** I write 6 scenarios in `holdout/` and run them myself. The build never reads or edits `holdout/` or `server/.env`, and asks before every `git push`.

**A scenario that works in the real harness:**

```yaml
name: booking
scenarios:
  - name: yeah_actually_no
    turns:
      - user: "This is Maria Lopez, born March 5 1985. Dr. Patel on Tuesday at 10 please."
        expect:
          - event: server_message
            text_contains: '"line": "read_back"'
          - event: server_message
            text_contains: '"heard": true'
      - user: "Yeah... actually no, wait."
        expect:
          - event: server_message
            text_contains: '"line": "ask_again"'
```

After each run, a pytest wrapper checks the clinic's database: number of active appointments, right patient, doctor and time.

## 7. Phases

About 30 focused hours. Every phase ends in something I can show, so I can stop at any gate.

| Phase | Hours | Build | I can show |
|---|---|---|---|
| 0. Decide | 2 | Up to 5 questions to me, then `docs/PLAN.md`: one page, a sequence diagram of "clinic hangs", tables, tasks, risks. No code | The plan |
| 1. Voice first | 4, hard stop | Scaffold, talk to it in the browser, one read-only tool, latency by stage | A live voice call |
| 2. Booking core | 7 | Clinic with switches, attempts, reconciler, failure table, fuzzer | The failure table |
| 3. Conversation | 7 | Policy wired to the bot, speech lock, proof A and B | `make prove` |
| 4. Trace | 4 | Trace page, live clinic switch, turn-taking. Tag `v0` | The demo |
| 5. People | 6 | 20 calls, worst failure, replay, fix, README, video | The story |

Voice comes first because it is what we know least about. If it is not working after 4 hours, stop and give me two options.

Phase 1 command, tested in a repo that already has `docs/`:

```bash
uv tool install "pipecat-ai[cli]"
pipecat init . --bot-type web -t smallwebrtc -m cascade --stt deepgram_stt \
  --llm openai_llm --tts deepgram_tts --client-framework none --no-deploy-to-cloud
```

Then I run `pipecat context-hub refresh` once (5 to 10 minutes) so you can search current docs. Swap `openai_llm` for the model key I give you. Its starter evals need a judge model, so rewrite them to F9.

**Latency, to be reset after the first 50 turns:** with no clinic call, p50 under 1.5 s and p95 under 3 s, measured on my Mac in Bengaluru and labelled that way. If the clinic takes over 1 s, code speaks a filler line.

**If I run late, cut in this order:** trace page becomes plain HTML; open calls go from 12 to 6; Phase 5 polish. Never cut the failure table, proof A or honest results.

## 8. How we work

- **One phase per session.** I start each with "Read docs/BRIEF.md and docs/PLAN.md. Do Phase N only."
- **I must be able to defend this code.** At each gate, ask me three questions about what you just built, with no hints. If I miss one, explain it and ask again. We do not move on until I can answer.
- **Three decisions are mine.** Give me options and costs, then argue with what I write: (1) what an UNKNOWN caller is told and who follows up, (2) separate STT and TTS versus speech-to-speech, given that R2 needs text to block, (3) how strict a "yes" must be, given that every extra check annoys callers.
- **Evidence, not claims.** Show the command and its output.
- **Never** change a test or scenario to make it pass without showing me first.
- After Phases 2 and 3, have someone who has not seen the code review the diff against sections 4 and 5. It reports only gaps that affect correctness and skips style.
- If you fail twice at the same thing, stop and tell me what you tried and what you now believe.
- Ask before adding a dependency, a service or any paid usage.

## 9. What we ship

One README, one video, three short decisions. No separate threat model, rollout plan or architecture essay.

**README, in this order**
1. The claim, in one sentence, then the video.
2. The failure table: clinic fault, what the caller heard, appointments in the clinic system.
3. The 20 calls as a list, failures first.
4. One failure in ten lines: what the caller heard, root cause, why tests missed it, the fix, replay before and after.
5. What I would not ship yet: eight bullets at most, including privacy contracts, access control, recording consent and real clinic systems.
6. `make prove`: the full safety suite, no API keys, under 3 minutes.

**Video, 2 minutes:** claim (10 s); normal booking (30 s); I switch the clinic to "hang" live and the agent refuses to confirm (35 s); the trace shows the late booking being found (20 s); the failure from real callers and its replay (25 s).

**Honesty.** Never invent, round up or drop a result. Never plant a bug for a better story. Synthetic data only. Do not claim HIPAA compliance or compatibility with any vendor.

Start Phase 0. Ask me your questions first.
