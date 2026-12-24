# 4. One agent for every business that takes appointments?

Asked for in December 2026, after the brief. This goes past [the brief](../BRIEF.md), which has one clinic and one workflow. The promise
carries over with one word changed: nobody is told they are booked unless **the business's** own system says so.

## What fits, and what does not

The build knows one shape: one customer, one member of staff, one start time, a fixed length. That is also a dentist, a
salon, a garage, a tutor, a lawyer.

It is not a restaurant (a table for six), a class (twenty people at one time), a hotel (nights) or a plumber (an address
and the drive there). Each of those is a different question to the caller and a different rule for "is it free", so
"every industry" is several products. Start with the first shape.

## What is a clinic's today

| Part | Now | For any business |
|---|---|---|
| What is said | Clinic, doctor, visit and patient are written into `core/lines.py` | One set of lines with the business's own words filled in. Still a file that somebody approves |
| Who is calling | Full name and birth date | Name and phone number. A salon that asks for a birth date sounds wrong |
| What is booked | Any visit with a doctor, one length for each | A list of services: what it is called, how long, who does it |
| Where and when | New York, in `core/when.py`, `clinic/app.py` and the page | A time zone for each business |
| Danger | 911 and 988, and no medical advice | 911 stays for everybody. "No medical advice" becomes the clinic's own |
| Whose data | One clinic, one front desk | Every row belongs to a business, and no sign-in can see another's |

## The decisions

**A. Whose calendar?**

| Option | You get | It costs |
|---|---|---|
| **1. Ours: the schedule on the dashboard** | Works for a business that has no system. It exists now | We hold their appointments: backups, exports and corrections are ours to do |
| 2. Theirs: Google Calendar, Square and so on | Nothing changes for the business | One adapter for each, and each fails in its own way. Google Calendar does not refuse a double booking by itself |

**B. One copy for each business, or all in one?**

| Option | You get | It costs |
|---|---|---|
| **1. A copy for each, with a settings file** | No business can see another's data, because it is not there. Little to build | Somebody installs each one. Fine for five, not for five hundred |
| 2. All in one system | People can sign up by themselves | Every table, query and sign-in has to know the business. One missed check shows one business another's customers |

**C. How does a caller reach the right business?** Today it is a button on a page. A business needs a phone number, and a
number costs money each month and for each minute.

**D. Which two businesses first?** With one example, "general" is a guess.

## The order I would build it in

1. Take the clinic out of the code: name, words, time zone and what a caller is asked for become one settings file. The
   clinic is the first file, and a salon the second. `make prove` has to pass for both.
2. Services: what, how long, and who does it.
3. A phone number.
4. All in one system (B2), when there are more businesses than you want to install by hand.
5. Other people's calendars (A2), one at a time, when somebody who wants to pay asks for one.

**Suggested: A1, B1, a clinic and a salon.** Step 1 is needed whatever you choose.

**What would change this:** a first customer who already runs on some other system. Then A2 comes first, for that one.

## Decision

*Yours to write: which ones, why, and what you are giving up. Then date it. `docs/BRIEF.md` says that this is out of
scope, so it changes first.*
