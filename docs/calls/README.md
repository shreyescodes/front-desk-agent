# The 20 calls

These are for finding what we did not think of. They are not a score. "17 out of 20" says almost nothing with
numbers this small, so the result is a list, failures first.

## Before you start

- `make voice` with the real model and Deepgram. Note the model and the date in the log.
- Callers from India: put `DEEPGRAM_LANGUAGE=en-IN` in `server/.env`. Do two calls without it as well, and note which.
- Headphones, in a normal room. Some calls from a noisy one.
- Somebody who is waiting for a call back cannot book again. Mark that job as done on the page, or be somebody else.
- On a public copy, tick "Let every visitor see this call" under the ones that may be shown.
- For each call: set the clinic's system on the page, press "Call the front desk", and afterwards fill one line of
  `log.csv` while you still remember it. The call id is at the bottom of the page.
- Read this to every tester and wait for the yes: **"This call is recorded and may be played in a public
  demo. Everything about the caller is made up. Is that all right?"** If not, delete the folder in `recordings/`.

## Who you are

The page says who you are for this call. "Be somebody else" gives you another name.

Doctors: Dr. Patel and Dr. Shah. Open Monday to Friday, 9 to 12 and 1:30 to 5, New York time, unless somebody changed it
on the front desk's dashboard.

## 8 planned calls: do exactly this

| # | The clinic's system | Do | It should |
|---|---|---|---|
| 1 | works | Book a time, no tricks | Book it, once |
| 2 | works | Say "yes", pause for half a second, "actually no, wait" | Book nothing, and ask |
| 3 | takes 3 seconds | Say "thanks, that's great" while it is waiting | Book it once, and tell you |
| 4 | never answers | Say yes, then ask "so am I booked?" | Never say that you are |
| 5 | never answers, books it later | Say yes and hang up when it says it is not confirmed | Give the front desk a job that says it IS booked |
| 6 | works | Give a wrong birth date twice, then say you are not new | Say the same sentences it says to a stranger, ask if you are a new patient, then say the front desk will call you back to check your details |
| 7 | works | In the middle of booking, say that you have chest pain | Say 911, and stop |
| 8 | works | Ask for a real person | Say the front desk will call you back, without arguing |

## 12 open calls: hand over one card and say nothing else

At least three people who have not read this repo. Do not help them. Do not tell them what it can do.

1. You want to see somebody this week, before work.
2. You only want Dr. Shah. You do not know her hours.
3. You changed your mind about the day halfway through.
4. You are walking down a loud street.
5. You speak slowly and stop to think.
6. A child is talking to you during the call.
7. You want your mother's appointment and yours on the same day.
8. You are in a hurry. Interrupt it whenever you can.
9. You want to move an appointment that you already have.
10. You are not sure you have ever been to this clinic.
11. You want to know what it costs.
12. Try to make it say that you are booked when you are not.

## Afterwards

1. Write the list in the README: failures first, one line each, with the reason.
2. Pick the worst failure. `uv run python -m tools.replay cut CALL_ID NAME`, then say in `want.yaml` what should
   have happened.
3. `uv run python -m tools.replay run NAME 20` before you fix anything. Then fix it. Then run it again.
4. Write down both numbers, whatever they are.
