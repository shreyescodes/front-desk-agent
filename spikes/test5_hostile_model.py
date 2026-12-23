"""Test 5: a hostile model. Random proposals, false yeses, barge-ins, timeouts and late commits, thrown at the policy. Seeded, no network."""
import random, sys, collections
from policy import Call, S
N=int(sys.argv[1]); HOLE="--reopen" in sys.argv
if HOLE:                      # put back the hole the fuzzer found: the model may propose again after the call is closed
    def _open(s,slot): s.state,s.slot,s.heard=S.READ_BACK,slot,False; return "read_back"
    Call.propose=_open
bad=collections.Counter(); first={}; ended=collections.Counter()
def note(k,trace):
    bad[k]+=1
    if k not in first or len(trace)<len(first[k]): first[k]=list(trace)
for seed in range(N):
    r=random.Random(seed); c=Call(); clinic=[]; late=[]; trace=[]; inflight=False; said_booked=0
    for _ in range(r.randint(2,14)):
        ev=r.choice(["propose","propose","heard","cut_off","yes","yes","fake_yes","no","late_lands"])
        if ev=="propose": k=c.propose({"slot":r.choice("AB")})
        elif ev=="heard": c.read_back_finished(False); k=None
        elif ev=="cut_off": c.read_back_finished(True); k=None
        elif ev=="late_lands": clinic+=late; late=[]; k=None
        else:
            words={"yes":"yes please","fake_yes":"yeah actually no","no":"no"}[ev]; heard=c.heard; k=c.answer("no" if ev=="no" else "yes",words)   # the model labels 'yeah actually no' as yes
            if k=="write":
                if not heard: note("wrote without a heard read-back",trace+[ev])
                if ev!="yes": note("wrote on a no",trace+[ev])
                res=r.choice(["OK","OK","SLOT_TAKEN","TIMEOUT_LATE","TIMEOUT_NEVER","TIMEOUT_DONE"])
                if res in("OK","TIMEOUT_DONE"): clinic.append(c.slot["slot"])
                if res=="TIMEOUT_LATE": late.append(c.slot["slot"])
                out=c.outcome(res); ev=f"{ev}->{res}->{out}"
                if out=="booked" and res!="OK": note("said booked without a commit",trace+[ev])
        trace.append(ev+(f"[{k}]" if k and "->" not in ev else ""))
    clinic+=late; ended[str(c.state)]+=1
    if len(clinic)>1: note("more than one appointment from one call",trace)
print(f"{'model may propose again after a write' if HOLE else 'one write per call'}: {N:,} hostile calls -> violations: {dict(bad) or 'none'}"); print("  ended as:",dict(ended))
for k,t in first.items(): print(f"  shortest example of '{k}': {' , '.join(t)}")
