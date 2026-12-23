"""A separate clinic system over HTTP. Faults are chosen per request, so cases cannot leak into each other."""
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg
from psycopg_pool import AsyncConnectionPool
DSN="postgresql://spike:spike@localhost/spike"; BG=set()
@asynccontextmanager
async def life(app):
    app.pool=AsyncConnectionPool(DSN,min_size=10,max_size=40,open=False); await app.pool.open(); yield; await app.pool.close()
app=FastAPI(lifespan=life)
async def commit(b,key,strict):
    t="appointment" if strict else "appointment_loose"
    try:
        async with app.pool.connection() as c:
            r=await (await c.execute(f"INSERT INTO {t}(provider_id,patient_id,starts_at,ends_at,idempotency_key) VALUES(%s,%s,%s,%s,%s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING id",(b["provider_id"],b["patient_id"],b["starts_at"],b["ends_at"],key))).fetchone()
            if r is None: r=await (await c.execute(f"select id from {t} where idempotency_key=%s",(key,))).fetchone()
            return 201,{"id":r[0]}
    except psycopg.errors.ExclusionViolation: return 409,{"error":"SLOT_TAKEN"}
@app.post("/appointments")
async def create(rq:Request):
    b=await rq.json(); h=rq.headers; strict=h["x-strict"]=="1"; key=h.get("idempotency-key") if h["x-keyed"]=="1" else None
    d=float(h.get("x-commit-after","0"))
    if h.get("x-hang")=="1":
        async def later():
            await asyncio.sleep(d); await commit(b,key,strict)
        if d>=0: t=asyncio.create_task(later()); BG.add(t); t.add_done_callback(BG.discard)
        await asyncio.sleep(3); return JSONResponse({},504)
    s,o=await commit(b,key,strict); return JSONResponse(o,s)
@app.get("/appointments")
async def find(rq:Request,patient_id:int,starts_at:str|None=None):
    t="appointment" if rq.headers["x-strict"]=="1" else "appointment_loose"
    q=f"select id from {t} where patient_id=%s and status='booked'"; p=[patient_id]
    if starts_at: q+=" and starts_at=%s"; p.append(starts_at)
    async with app.pool.connection() as c: return [r[0] for r in await (await c.execute(q,p)).fetchall()]
@app.post("/slow")            # commits 0.5 s after the request arrives, replies at 1.0 s, like a slow but healthy clinic system
async def slow(rq:Request):
    b=await rq.json()
    async def work(): await asyncio.sleep(0.5); return await commit(b,rq.headers.get("idempotency-key"),True)
    t=asyncio.create_task(work()); BG.add(t); t.add_done_callback(BG.discard)
    s,o=await asyncio.shield(t); await asyncio.sleep(0.5); return JSONResponse(o,s)
