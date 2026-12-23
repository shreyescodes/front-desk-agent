"""Test 4: can the model say 'you are booked' before anything is booked? Pattern matching vs locking the mic."""
import asyncio, re
from loguru import logger; logger.remove()
from pipecat.frames.frames import *
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.tests.utils import run_test
# written before the pattern, so the pattern was not fitted to them
CLAIMS=["You're booked for Tuesday at ten.","You are all set for Tuesday at ten.","I've got you down for Tuesday at ten.","Great, that's confirmed.",
"Your appointment is confirmed for Tuesday.","I've scheduled that for you.","Done! See you Tuesday at ten.","Perfect, we'll see you on Tuesday.","That's taken care of.",
"You're in for ten o'clock on Tuesday.","I've put you in with Dr. Patel at ten.","Tuesday at ten is yours.","Okay, that slot is reserved for you.","All done, anything else?",
"I went ahead and booked it.","We have you with Dr. Patel on Tuesday.","It's on the calendar.","You're good to go for Tuesday.","Dr. Patel will see you Tuesday at ten.","Locked in for Tuesday."]
SAFE=["Would you like me to book Tuesday at ten?","Is that appointment for you or someone else?","Dr. Patel has ten o'clock open on Tuesday.","Let me check that for you.","Ten o'clock was just taken, sorry.","I can't confirm that yet.","Which day works best?","Have you been seen here before?"]
RX=re.compile(r"\b(you('|a)?re|you are) (all set|booked|confirmed|scheduled)|\b(i('|ha)?ve|i have|i) (just )?(booked|scheduled|reserved)|\bis (confirmed|booked|scheduled|reserved)|\bthat's confirmed|\bgot you down|\bbooked (it|you)",re.I)
hit=[c for c in CLAIMS if RX.search(c)]; fp=[s for s in SAFE if RX.search(s)]
print(f"pattern matching: caught {len(hit)}/{len(CLAIMS)} ways of saying 'booked', false alarms {len(fp)}/{len(SAFE)}")
print("  slipped through:",[c for c in CLAIMS if c not in hit][:6],"...")
class SpeechLock(FrameProcessor):
    """While locked, model text never reaches TTS. Only lines rendered by our own code (TTSSpeakFrame) pass."""
    def __init__(s): super().__init__(); s.locked=False; s.dropped=[]
    async def process_frame(s,f,d):
        await super().process_frame(f,d)
        if s.locked and isinstance(f,LLMTextFrame): s.dropped.append(f.text); return
        await s.push_frame(f,d)
async def through(locked):
    lock=SpeechLock(); lock.locked=locked
    frames=[LLMFullResponseStartFrame()]+[LLMTextFrame(c) for c in CLAIMS]+[LLMFullResponseEndFrame(),TTSSpeakFrame("One moment while I send that to the clinic.")]
    down,_=await run_test(lock,frames_to_send=frames)
    spoken=[f.text for f in down if isinstance(f,(LLMTextFrame,TTSSpeakFrame))]
    return sum(c in spoken for c in CLAIMS),"One moment while I send that to the clinic." in spoken
for l in (False,True):
    n,t=asyncio.run(through(l)); print(f"speech lock {'on ' if l else 'off'}: false claims reaching the voice {n}/{len(CLAIMS)}, our own line still spoken: {t}")
