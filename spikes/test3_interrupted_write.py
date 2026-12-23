"""Test 3: the caller says 'thanks' while the booking write is in flight. Real Pipecat pipeline, scripted model, real HTTP + Postgres."""
import asyncio, sys, time, httpx
from loguru import logger; logger.remove()
from pipecat.frames.frames import *
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import LLMService, FunctionCallFromLLM
from pipecat.tests.utils import run_test, SleepFrame
BASE="http://127.0.0.1:8098"; H={"x-keyed":"1","x-strict":"1"}
T0=0.0
def now(): return round(time.monotonic()-T0,2)
class ScriptedLLM(LLMService):
    """First inference calls confirm_booking. Any later inference is logged with the time it ran."""
    def __init__(s,**k): super().__init__(**k); s.n=0; s.log=[]
    async def process_frame(s,f,d):
        await super().process_frame(f,d)
        if isinstance(f,LLMContextFrame):
            s.n+=1; s.log.append((now(),f"inference {s.n}"))
            await s.push_frame(LLMFullResponseStartFrame())
            if s.n==1: await s.run_function_calls([FunctionCallFromLLM(context=f.context,tool_call_id="c1",function_name="confirm_booking",arguments={})])
            else:
                s.log.append((now(),"model was shown: "+str([m.get("content") for m in f.context.messages if isinstance(m,dict) and m.get("role")=="tool"])[:230])); await s.push_frame(LLMTextFrame("(model speaks here)"))
            await s.push_frame(LLMFullResponseEndFrame())
        else: await s.push_frame(f,d)
async def ehr_write(pid):
    async with httpx.AsyncClient(base_url=BASE) as c:
        r=await c.post("/slow",json={"provider_id":pid,"patient_id":pid,"starts_at":"2027-01-12T15:00:00+00:00","ends_at":"2027-01-12T15:30:00+00:00"},headers={**H,"idempotency-key":f"i{pid}"},timeout=5)
        return r.status_code
async def rows(pid):
    async with httpx.AsyncClient(base_url=BASE) as c: return len((await c.get("/appointments",params={"patient_id":pid},headers=H)).json())
async def scenario(name,pid,interrupt,opts,owned=False,talk=False):
    global T0
    ctx=LLMContext(messages=[{"role":"user","content":"yes, book it"}]); llm=ScriptedLLM(); pair=LLMContextAggregatorPair(ctx)
    ev=[]; ledger={}
    async def owned_write():
        ledger["outcome"]=await ehr_write(pid); ledger["at"]=now()
    async def confirm_booking(params):
        try:
            if owned:                                     # the booking service owns the task, the tool call only waits on it
                t=asyncio.create_task(owned_write()); ledger["task"]=t; await asyncio.shield(t); res=ledger["outcome"]
            else: res=await ehr_write(pid)
            ev.append((now(),f"handler got {res}")); await params.result_callback({"status":res})
        except asyncio.CancelledError: ev.append((now(),"handler CANCELLED mid-write")); raise
    llm.register_function("confirm_booking",confirm_booking,**opts)
    frames=[LLMContextFrame(ctx),SleepFrame(0.25)]+([InterruptionFrame()] if interrupt else [])+([LLMMessagesAppendFrame(messages=[{'role':'user','content':'so am I booked?'}],run_llm=True)] if talk else [])+[SleepFrame(1.6)]
    T0=time.monotonic()
    await run_test(Pipeline([pair.user(),llm,pair.assistant()]),frames_to_send=frames)
    if "task" in ledger: await ledger.pop("task")
    tool=[m.get("content") for m in ctx.messages if isinstance(m,dict) and m.get("role")=="tool"]
    print(f"\n{name}\n   appointments in clinic system: {await rows(pid)}\n   events: {sorted(ev+llm.log)}\n   what the model's context says about the call: {tool}"+(f"\n   booking service ledger: {ledger}" if owned else ""))
async def main():
    await scenario("A. default settings, caller stays quiet",1,False,{})
    await scenario("B. default settings, caller says 'thanks' 0.25 s into the write",2,True,{})
    await scenario("C. cancel_on_interruption=False, caller asks 'so am I booked?' mid-write",3,True,{"cancel_on_interruption":False},talk=True)
    await scenario("D. write owned by the booking service, caller says 'thanks'",4,True,{},owned=True)
asyncio.run(main())
