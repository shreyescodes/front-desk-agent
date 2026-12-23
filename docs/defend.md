# Can you defend it?

Answer these out loud, without opening the code. If you cannot, open the file at the bottom and try again tomorrow.
Anybody serious will ask at least five of them.

**The booking**
1. The clinic times out and a second later says "no such appointment". Why is that not a no?
2. Why does the retry use the same key, and why is there no retry at all for some clinics?
3. The second try comes back "slot taken". Why do we still not tell the caller it was taken?
4. The bot process is killed after the clinic has booked and before we know. Who finds out, how, and how long does it take?

**The conversation**
5. The model writes "You're all booked!" in its first reply. Trace exactly where that sentence goes.
6. How do we know that the caller heard the read-back, and did not just have it sent to them?
7. The caller says "okay, Wednesday then" and the model labels it a yes. What happens, line by line?
8. The caller coughs. The caller says "no" and the microphone loses it. How are the two different here?

**The proof**
9. The simulation found no broken rule in 100,000 days. What does that prove, and what does it not?
10. How do you know the tests would notice if you removed a guard?
11. Suppose the usefulness test says 118 of 120. Is that good? What would you look at first?

**The limits**
12. What is the first thing that breaks with two clinics? With 12 calls at once, and what would you do about it?
13. The emergency word list catches 4 of 25 phrases it had not seen. Why ship it at all?
14. What has to be true, on paper and in code, before a real patient's name goes through this?

**The public copy**
15. Two people press "Call" in the same instant and there is one place left. What happens, statement by statement?
16. You ship a new version while somebody is on the phone. Who does what, in which order?
17. How would you find out that the promise at the top of the README had been broken last night?
18. Somebody posts your link on a forum. What can they do, what does it cost you, and how do you stop it?

*Where to look: 1-3 `core/booking.py`. 4 `core/reconciler.py`. 5, 6 `server/phone.py`. 7 `core/policy.py` and
`core/words.py`. 8 `core/desk.py`. 9, 10 `tests/world.py` and `tests/test_rules_bite.py`. 11 `evals/useful.py`.
13 `evals/second_net.py`. 15 `server/records.py`. 16 `tools/serve.py` and `server/line.py`. 17 `server/alerts.py`. 18
`server/door.py` and `docs/runbook.md`.*
