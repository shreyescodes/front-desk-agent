"""Test 2: isolated cases, realistic timings. Client gives up at 2 s. A spoken turn takes 5 s. Clinic commits 0.1 s to 12 s late, or never."""
import asyncio, httpx, uuid, itertools, collections
TIMEOUT,TURN,END=2.0,5.0,16.0
S={"A":("2027-01-12T15:00:00+00:00","2027-01-12T15:30:00+00:00"),"B":("2027-01-12T16:00:00+00:00","2027-01-12T16:30:00+00:00")}
class Case:
    def __init__(s,c,i,keyed,strict,delay): s.c,s.i,s.d,s.h,s.keyed=c,i,delay,{"x-keyed":str(int(keyed)),"x-strict":str(int(strict))},keyed; s.first=True
    async def write(s,slot,key):
        h={**s.h,"idempotency-key":key}
        if s.first: h|={"x-hang":"1","x-commit-after":str(s.d)}; s.first=False
        a,b=S[slot]
        try: r=await s.c.post("/appointments",json={"provider_id":s.i,"patient_id":s.i,"starts_at":a,"ends_at":b},headers=h,timeout=TIMEOUT)
        except httpx.TimeoutException: return "AMBIGUOUS"
        return {201:"OK",409:"SLOT_TAKEN"}.get(r.status_code,"AMBIGUOUS")
    async def rows(s,slot=None): return len((await s.c.get("/appointments",params={"patient_id":s.i}|({"starts_at":S[slot][0]} if slot else {}),headers=s.h,timeout=20)).json())
async def run(case,rule,gap):
    k=str(uuid.uuid4()); r=await case.write("A",k)
    if r=="AMBIGUOUS":
        if await case.rows("A"): r="OK"
        elif rule=="v2" and not case.keyed: r="STOP"
        else: await asyncio.sleep(gap); r=await case.write("A",k)
    case.retry=r
    if r=="OK": return "booked"
    if r=="STOP": return "unconfirmed"
    if r=="AMBIGUOUS": return "handoff"            # v1 rule I10: two failures at one step means a human
    return "booked" if await case.write("B",str(uuid.uuid4()))=="OK" else "handoff"   # SLOT_TAKEN -> offer the next slot
async def one(c,i,rule,sysname,keyed,strict,gap,delay):
    case=Case(c,i,keyed,strict,delay); t0=asyncio.get_running_loop().time()
    said=await run(case,rule,gap); await asyncio.sleep(max(0,END-(asyncio.get_running_loop().time()-t0)))
    n=await case.rows(); return (rule,sysname,gap),said,n,(delay,getattr(case,'retry',None))
async def main():
    delays=[round(0.1+i*0.4,2) for i in range(30)]+[-1]*5      # -1 = never commits
    systems=(("honours keys",True,True),("no keys, blocks overlaps",False,True),("no keys, allows overbooking",False,False))
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8098",limits=httpx.Limits(max_connections=600)) as c:
        jobs=[one(c,1000+i,rule,s,k,st,gap,d) for i,(rule,(s,k,st),gap,d) in enumerate(itertools.product(("v1","v2"),systems,(0,TURN),delays))]
        out=[]
        for i in range(0,len(jobs),70): out+=await asyncio.gather(*jobs[i:i+70])      # 70 at a time so load is not the cause
    agg=collections.defaultdict(collections.Counter)
    why=collections.defaultdict(list)
    for key,said,n,w in out:
        a=agg[key]; a["cases"]+=1; a[said]+=1; a["two"]+=n>1; a["false"]+=(said=="booked" and n==0)
        if n>1: why[key].append(w)
    print(f"{'rule':4} {'clinic system':28} {'retry':15} {'cases':>5} {'two bookings':>13} {'false confirm':>14} {'handed off':>11}")
    for (r,s,g),a in agg.items(): print(f"{r:4} {s:28} {'after a turn' if g else 'instant':15} {a['cases']:5} {a['two']:13} {a['false']:14} {a['unconfirmed']+a['handoff']:11}")
    print("\nwhy it double booked (commit delay seconds, what the retry returned):")
    for k,v in why.items(): print(" ",k,collections.Counter(x[1] for x in v),"delays",min(x[0] for x in v),"to",max(x[0] for x in v))
if __name__=="__main__": asyncio.run(main())