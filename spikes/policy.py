"""The booking conversation's rules. Plain Python: no framework, no network, no model."""
import re
from dataclasses import dataclass, field
from enum import StrEnum
class S(StrEnum): COLLECT="collect"; READ_BACK="read_back"; WRITING="writing"; BOOKED="booked"; UNKNOWN="unknown"; HANDOFF="handoff"
VETO=re.compile(r"\b(no|not|nope|wait|actually|change|wrong|instead|hold on|different|sorry)\b",re.I)
@dataclass
class Call:
    state:S=S.COLLECT; slot:dict|None=None; heard:bool=False; asks:int=0; log:list=field(default_factory=list)
    def propose(s,slot):
        if s.state not in (S.COLLECT,S.READ_BACK): return "refused"       # one write per call: BOOKED, UNKNOWN, WRITING and HANDOFF are closed doors
        s.state,s.slot,s.heard=S.READ_BACK,slot,False; return "read_back"
    def read_back_finished(s,interrupted): s.heard = s.heard or (s.state is S.READ_BACK and not interrupted)
    def answer(s,decision,words):
        """The model only labels the answer. Code decides whether that label is enough to write."""
        if s.state is not S.READ_BACK: return "ignore"
        if not s.heard: return "read_back"                                # a yes to something they never heard is not a yes
        if decision=="yes" and not VETO.search(words): s.state=S.WRITING; return "write"
        s.asks+=1
        if s.asks>=2: s.state=S.HANDOFF; return "handoff"
        return "ask_again"
    def outcome(s,r):
        s.state={"OK":S.BOOKED,"SLOT_TAKEN":S.COLLECT}.get(r,S.UNKNOWN); return {"OK":"booked","SLOT_TAKEN":"slot_taken"}.get(r,"unconfirmed")
LINES={"read_back":"I have {provider}, {when}, for {name}. Shall I book it?","sending":"One moment while I send that to the clinic.","booked":"You are booked with {provider}, {when}.",
"slot_taken":"That time was just taken. Would you like another time?","unconfirmed":"I have sent the request but I cannot confirm it yet. The front desk will call you back.","ask_again":"Just to be sure, is that a yes or a no?","handoff":"Let me pass you to the front desk."}
