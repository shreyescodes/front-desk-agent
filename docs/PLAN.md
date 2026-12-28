# Plan

One page. The brief is in `BRIEF.md`; this file says how it is being built and where the build departs from it.

## The one idea

The model listens. Code speaks. To book, the model **and** the caller's own words must agree. To stop, either one is enough.

```mermaid
flowchart LR
    caller((Caller)) -- voice --> ears[Speech to text]
    ears --> gate{{Gate}}
    gate -- words --> model[Language model]
    gate -- emergency, or already decided --> desk
    model -- "one tool call" --> desk[Desk and policy<br/>core/]
    model -. its own text .-> bin[/thrown away/]
    desk -- a line from lines.py --> voice[Text to speech]
    voice --> caller
    desk -- a yes --> booking[Booking service]
    booking -- HTTP --> clinic[(Clinic's system)]
    booking -- saved first --> ours[(Our database)]
    office[Back office<br/>its own process] -- "what became of it?" --> clinic
    office --> ours
```

## When the clinic system hangs

```mermaid
sequenceDiagram
    participant C as Caller
    participant D as Desk (core)
    participant B as Booking service (core)
    participant X as Clinic system
    participant R as Reconciler
    D->>C: "That's Dr. Patel, Tuesday, January 12 at 10 AM, for Maria Lopez."
    Note over D: only counts once it has finished playing
    D->>C: "Shall I book it?"
    C->>D: "Yes, please."
    D->>B: send(attempt)
    B->>B: save as SENT
    B->>X: POST /appointments (key = attempt id)
    D->>C: "One moment while I send that to the clinic."
    X--xB: no reply in 5 s
    B->>X: is it there?
    X-->>B: no
    Note over B: "not there" is not "not booked".<br/>Retry only if this clinic honours idempotency keys.
    B->>B: save as UNKNOWN + staff task, in one transaction
    B->>D: UNKNOWN
    D->>C: "I've sent the request, but the clinic's system hasn't confirmed it..."
    X->>X: commits, 6 s late
    R->>X: is it there?
    X-->>R: yes
    R->>R: BOOKED, staff task now says "call to confirm"
```

## The copy on the internet

One container, three processes, started by `tools/serve.py`. Only the back office is on the network.

| Part | File | Does |
|---|---|---|
| Door | `server/door.py` | A key in the link becomes a signed cookie. No key, no page. The owner has another key |
| Limits | `server/records.py`, `admit` | Calls at once, calls an hour for a visitor, dollars a day. Counted under a lock, before the bot hears of it |
| Line | `server/line.py` | Takes a call from the back office and nobody else. On a stop it finishes the ones it has |
| Watch | `server/alerts.py` | Compares what callers were told with the clinic's records, and says so when something is wrong |
| Cost | `server/cost.py` | What each call used, in dollars. A call of unknown cost counts as the dearest possible one |

**Why not three services?** A second machine for the bot would make sense with more calls than one core can take, which
is six. Until then it is one more thing that can be away. The bot and the office only talk over HTTP and through the
database, so taking them apart is a change of two addresses.

**Why no Prometheus, Kubernetes or queue?** The page shows the last seven days, the alerts say what needs a person, and
the bookings in flight are rows in Postgres. Each of those tools answers a question that nobody has here yet.

## Our tables

| Table | Holds | Guard in the database |
|---|---|---|
| `call` | one row per phone call | |
| `attempt` | one row per booking attempt, saved before it is sent, and when the caller heard "you're booked" | one open attempt per call; one unresolved attempt per patient |
| `staff_task` | what a human has to do, and when it was done | one per attempt, and one per call |
| `call_event` | everything that happened in a call, in order | |
| `alert` | what somebody has to know, and when it was sent | one for each thing that went wrong |
| `migration` | which files in `core/migrations/` this database has had | |
| `account` | who may sign in: a patient of the clinic, or the front desk's staff. Passwords as scrypt | one email per account; one account per patient; only a patient has a patient |
| `invite` | one-time links to make an account, as SHA-256 | |
| `session` | who is signed in, as SHA-256 of the cookie | |
| `audit` | who signed in, looked at whose records, or changed what. Ids only | |

Appointments are not here. They live in the clinic's system, which is a different process with a different database.

## Where the build departs from the brief

| Brief | Build | Why |
|---|---|---|
| R2: model speech is locked from read-back to result | The model has no voice at all, at any point | A hostile model could say "you're all booked" before proposing anything, when the lock was off |
| "yes" needs the model's label and no veto word | Also needs a yes in the caller's own words, and nothing in the turn that we did not say | With only a veto list, a bad label on "okay, Wednesday then" would book Tuesday |
| `identify_patient` trusts the model's arguments | The name and birth date must also be in what the caller said. The name is compared by sound (`core/names.py`) | Otherwise a model could make up an identity and have it read out |
| A write is sent, then looked up if it fails | It looks first, does not send when it could not look, does not believe "taken" when it could not look whose it is, and does not believe a "no" to the second try | The simulation booked the same visit twice, and filed booked visits as refused and as taken |
| Nothing about what happens between "yes" and sending | 1.5 seconds for second thoughts, and an honest answer to a "no" that comes too late | A spoken "Yes... actually no, wait" was booked |
| A hang-up never loses a write | A yes just before a hang-up also counts, and a hang-up on the question becomes a job for the front desk | Whatever the caller believes when the line goes dead has to be true, or somebody has to call |
| R6: no second request while one is open | Also none from somebody who is booked and has not been told, for a day | They would book a second visit |
| "Is that a yes or a no?" | It says the time again first, and only a yes after that counts | "Yeah, at one please." "Yes or no?" "Yes." That caller thinks it is one o'clock |
| The back office settles bookings | It also looks for calls that never ended, and for good news that nobody heard | If we crash, the caller is the last to know |
| A scripted model inside the bot | A stand-in server that speaks the OpenAI protocol | The bot under test is then exactly the bot that ships |
| 12 scripted text scenarios | 12 callers with goal cards that react to what they hear, judged by the records | A script breaks as soon as the model asks one question more than expected |
| The framework's page to talk to it | A call button on the trace page | The framework's page needs a script from somebody else's server. This way the call and the trace are on one screen |
| Replay a fix 20 times before and after | 10 times | Half a minute each, and 0 of 10 against 10 of 10 leaves no doubt |
| R8: a list of emergency words | Also a 911 line in the greeting, and the model can raise the alarm | The list caught 4 of 25 phrases that it had not seen |
| Patient search by name and birth date | `POST /patients/born`: by birth date, and the name is judged here | Speech to text rarely spells a name the way that the clinic does. A POST, because a GET puts the birth date in every access log |
| Nothing about how a name is spelled | Somebody new spells their name, and hears it back in letters | "Gowda" and "Gauda" sound the same, so hearing the name back proves nothing |
| One pair of ears | A lone "yes" also needs a second speech model that heard something (`SPEECH=local` and `whisper`) | The better ones hear "yeah" in a cough now and then, and a yes books an appointment |
| R7: two misses is a handoff. New patients get a polite handoff | After two misses it asks if they are new. If so it asks for a phone number, registers them on the call, reads the record back, and goes on to book. A no takes the record out again. Somebody who says they are not new is told the front desk will call back, and why | A caller who was not found heard "let me pass you to the front desk", and then the line went dead. Asked for after the brief |
| Nothing about who may be registered | Only a name that is one run of the caller's own words, with a whole birth date, all from this call. A name like that of a patient with the same birth date is not registered: the front desk gets the job | A model could make up a patient, and a misheard surname would give a patient a second record |
| Or is handed to a human | Every handoff says that the front desk will call back, and leaves a job that says why | Nobody is put through, so "let me pass you to the front desk" promised what never happened |
| Not in the brief | At most 5 questions for a name and birth date in one call, however the halves come and go | A name, then a birth date, to a model that forgot the name, looked like progress every time |
| The page is a demo tool on one machine | It has a door, limits, and a clinic for each visitor to break | A link in a CV is opened by strangers |
| Not in the brief | A dashboard for patients and one for the front desk, with accounts | Asked for after the brief. What happens after a call is handed over has to be seen somewhere |
| Fixed doctors and opening hours | The front desk changes them on its dashboard: doctors, length of a visit, weekly hours, days off, extra hours. They are kept in the clinic's system, and the agent asks for them on every call | Asked for after the brief. A booking for a time that has closed since is refused by the clinic, so the promise does not depend on the bot being up to date |

## Known holes

- If our own database is away when a call begins, and the bot dies before it is back, nobody finds out about that call.
- After 15 minutes without a trace of a booking the front desk is told to check the schedule and book by hand. A clinic
  that commits even later than that ends up with two, unless they do check.
- If the network repeats our request, and the clinic allows overbooking and does not honour keys, it makes two
  appointments of it. We cannot prevent that from here.
- A line counts as heard when there was sound for at least about half of its length. If the voice service dies in the
  second half of "you're booked with...", we think that they heard it.
- "He can't breathe" silences what is being said at once, but the line about 911 still has to be made. That takes about
  a second with the local voice.
- R6 goes by the patient's record. Somebody with an unsettled booking who registers again with another birth date is
  another patient, and can start a second one.
- Two calls at the same moment from the same new person can make two records. Each looks for a namesake before the other
  has written.
- About one caller in twenty with an Indian name is not found at the first try, and about half of those are not found
  after spelling the last name either (`make names`, synthetic voices). They are asked if they are new. If their name is
  like that of a patient with the same birth date, they are not registered twice: the front desk calls them back.
- Somebody who is not on file, but shares a birth date with a patient whose name sounds like theirs, is taken for that
  patient. Twins, in practice. The read-back says the name.
- If nobody can be made to spell it, a name is written down the way it was heard. They hear the letters, and the front
  desk can see the patient list, but cannot yet correct a name there.
- A wrong name, birth date or phone number can be put right on the call, twice. After that the front desk calls back.
- When hours are closed, the visits already booked in them stay. The dashboard lists them for somebody to call. Nobody
  is told automatically.
- Nothing sends an email. The front desk copies an invite link and gives it to the patient themselves.
- Sign-in is limited per account, not per address: five wrong passwords lock that account for 15 minutes, so anybody who
  knows an email can keep its owner out. Trying one password on many accounts is not slowed down at all.
- No second factor for the front desk.
- A patient sees only the calls in which the agent found them since this version, and earlier ones in which something
  was booked for them.
- Somebody who cancels on the dashboard is not told by phone, and nobody else is told either. It is in the record.

## Risks, in order

1. **A real model and real people.** A real model (Gemini, free tier) has taken five calls, from simulated callers and a
   synthetic voice. It refused every call until three things about its protocol were put right (`server/model.py`), and it
   made up a day that nobody had asked for (`only_who` in `core/words.py`). The next model will have its own. The first two calls by a person both ended too early: one because the model
   called "hello" a request for something else, one because a corrected phone number ended the call.
2. **Turn-taking.** Every bug that spoken calls found was about time: a breath, a cough, half a second. Expect more.
3. **Consent is too strict.** Every extra "is that a yes or a no?" annoys someone. Decision 3 is about this.
4. **It sounds like a form.** Fixed lines are the price of the promise. Decision 2 is about this.
