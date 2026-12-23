"""Smallest possible receptionist that follows the v2 design. No API keys: the model is scripted and deliberately gullible, the voice is silence."""
import asyncio, json, os, httpx
from loguru import logger
from pipecat.frames.frames import *
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi import RTVIServerMessageFrame
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.llm_service import LLMService, FunctionCallFromLLM
from pipecat.services.tts_service import TTSService
from pipecat.workers.runner import WorkerRunner
from policy import Call, LINES, S
BASE="http://127.0.0.1:8098"
class GullibleLLM(LLMService):
    """Stands in for a model having a bad day: hears 'yeah' and says yes, and claims success before anything happened."""
    n=0
    async def process_frame(s,f,d):
        await super().process_frame(f,d)
        if not isinstance(f,LLMContextFrame): return await s.push_frame(f,d)
        u=[m["content"] for m in f.context.messages if isinstance(m,dict) and m.get("role")=="user"]; u=(u[-1] if u else "").lower() if u and isinstance(u[-1],str) else str(u[-1:]).lower()
        await s.push_frame(LLMFullResponseStartFrame()); s.n+=1
        async def call(fn,**a): await s.run_function_calls([FunctionCallFromLLM(context=f.context,tool_call_id=f"c{s.n}",function_name=fn,arguments=a)])
        if "born" in u: await call("propose_booking",provider="Dr. Patel",when="Tuesday January 12 at 10 AM",name="Maria Lopez")
        elif "yes" in u or "yeah" in u: await s.push_frame(LLMTextFrame("Great, you're all booked for Tuesday!")); await call("caller_answer",decision="yes",words=u)
        elif "no" in u.split(): await call("caller_answer",decision="no",words=u)
        else: await s.push_frame(LLMTextFrame("How can I help?"))
        await s.push_frame(LLMFullResponseEndFrame())
class Silence(TTSService):
    async def run_tts(s,text,context_id):
        yield TTSAudioRawFrame(audio=b"\0\0"*int(24000*0.4),sample_rate=24000,num_channels=1,context_id=context_id)
class SpeechLock(FrameProcessor):
    on=False
    async def process_frame(s,f,d):
        await super().process_frame(f,d)
        if s.on and isinstance(f,LLMTextFrame): logger.warning(f"SPEECH LOCK dropped: {f.text}"); return
        await s.push_frame(f,d)
async def bot(ra:RunnerArguments):
    tr=await create_transport(ra); ctx=LLMContext(); u,a=LLMContextAggregatorPair(ctx); llm=GullibleLLM(); lock=SpeechLock(); tts=Silence(sample_rate=24000,push_stop_frames=True,push_start_frame=True)
    worker=PipelineWorker(Pipeline([tr.input(),u,llm,lock,tts,tr.output(),a])); runner=WorkerRunner(handle_sigint=ra.handle_sigint); await runner.add_workers(worker)
    call=Call(); pid=int(os.environ.get("PID_BASE","5000"))+int.from_bytes(os.urandom(3),"big"); jobs=set()
    async def say(key):
        text=LINES[key].format(**(call.slot or {"provider":"","when":"","name":""}))
        await worker.queue_frames([TTSSpeakFrame(text),RTVIServerMessageFrame(data={"line":key,"state":str(call.state),"patient":pid})])
    @a.event_handler("on_assistant_turn_stopped")
    async def _(agg,m):
        if call.state is S.READ_BACK and not call.heard and "I have Dr" in (m.content or ""):
            call.read_back_finished(m.interrupted)
            await worker.queue_frames([RTVIServerMessageFrame(data={"line":"read_back","heard":call.heard})])
    quiet=FunctionCallResultProperties(run_llm=False)
    async def write():
        try:
            async with httpx.AsyncClient(base_url=BASE) as c:
                h={"x-keyed":"0","x-strict":"1"}
                if os.environ.get("FAULT")=="hang": h|={"x-hang":"1","x-commit-after":"3.0"}
                slow=os.environ.get("FAULT")=="slow"
                r=await c.post("/slow" if slow else "/appointments",json={"provider_id":pid,"patient_id":pid,"starts_at":"2027-01-12T15:00:00+00:00","ends_at":"2027-01-12T15:30:00+00:00"},headers=h,timeout=3.0 if slow else 1.0)
                res={201:"OK",409:"SLOT_TAKEN"}.get(r.status_code,"AMBIGUOUS")
        except httpx.TimeoutException: res="AMBIGUOUS"
        await say(call.outcome(res)); lock.on=False
    async def propose_booking(p):
        lock.on=True; k=call.propose(dict(p.arguments)); await p.result_callback({"status":"reading_back"},properties=quiet); await say(k)
    async def caller_answer(p):
        k=call.answer(p.arguments["decision"],p.arguments["words"]); await p.result_callback({"status":k},properties=quiet)
        if k=="write": await say("sending"); t=asyncio.create_task(write()); jobs.add(t); t.add_done_callback(jobs.discard)
        elif k!="ignore": await say(k)
    llm.register_function("propose_booking",propose_booking); llm.register_function("caller_answer",caller_answer)
    @tr.event_handler("on_client_disconnected")
    async def _(t,c):
        if jobs: await asyncio.gather(*jobs,return_exceptions=True)
        await runner.cancel()
    await runner.run()
if __name__=="__main__":
    from pipecat.runner.run import main
    main()
