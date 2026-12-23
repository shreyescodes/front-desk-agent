"""Test 1: does the database really stop a double booking, and what does the obvious idempotent INSERT do?"""
import asyncio, pathlib, collections
import psycopg
from psycopg_pool import AsyncConnectionPool
DSN="postgresql://spike:spike@localhost/spike"
SQL=pathlib.Path("schema.sql").read_text()
A="2027-01-12 15:00+00"; B="2027-01-12 15:30+00"; C="2027-01-12 16:00+00"

async def reset(pool):
    async with pool.connection() as c: await c.execute("TRUNCATE appointment RESTART IDENTITY")
async def count(pool):
    async with pool.connection() as c:
        return (await (await c.execute("select count(*) from appointment where status='booked'")).fetchone())[0]

async def ins(pool, prov, pat, s, e, key, conflict):
    q=f"INSERT INTO appointment(provider_id,patient_id,starts_at,ends_at,idempotency_key) VALUES(%s,%s,%s,%s,%s) {conflict} RETURNING id"
    try:
        async with pool.connection() as c:
            r=await (await c.execute(q,(prov,pat,s,e,key))).fetchone()
            return ("row",r[0]) if r else ("no_row",None)
    except psycopg.errors.ExclusionViolation as ex: return ("exclusion:"+ex.diag.constraint_name,None)
    except psycopg.errors.UniqueViolation: return ("unique",None)
    except psycopg.errors.DeadlockDetected: return ("deadlock",None)

async def main():
    async with AsyncConnectionPool(DSN,min_size=50,max_size=50) as pool:
        async with pool.connection() as c: await c.execute(SQL)
        # 1. 50 different callers, same slot
        worst=0; kinds=collections.Counter()
        for _ in range(20):
            await reset(pool)
            res=await asyncio.gather(*[ins(pool,1,100+i,A,B,f"k{i}","") for i in range(50)])
            kinds.update(k for k,_ in res); worst=max(worst,await count(pool))
        print("1. 50 parallel callers x20 rounds, max active rows for the slot:",worst,dict(kinds))
        # 2. back to back slots are fine, cancelled frees the slot
        await reset(pool)
        r1=await ins(pool,1,1,A,B,"a",""); r2=await ins(pool,1,2,B,C,"b","")
        async with pool.connection() as c: await c.execute("update appointment set status='cancelled' where idempotency_key='a'")
        r3=await ins(pool,1,3,A,B,"c","")
        print("2. adjacent:",r1[0],r2[0]," rebook after cancel:",r3[0])
        # 3. same key retried 50x in parallel
        await reset(pool)
        res=await asyncio.gather(*[ins(pool,1,7,A,B,"same","ON CONFLICT (idempotency_key) DO NOTHING") for _ in range(50)])
        print("3. same key x50 with ON CONFLICT (idempotency_key):",dict(collections.Counter(k for k,_ in res)),"rows:",await count(pool))
        # 4. THE TRAP: bare ON CONFLICT DO NOTHING hides a slot conflict
        await reset(pool)
        await ins(pool,1,1,A,B,"other-caller","")
        bare=await ins(pool,1,2,A,B,"my-key","ON CONFLICT DO NOTHING")
        targeted=await ins(pool,1,2,A,B,"my-key","ON CONFLICT (idempotency_key) DO NOTHING")
        print("4. slot already taken by someone else -> bare ON CONFLICT DO NOTHING:",bare[0],"| targeted:",targeted[0])
        # 5. same patient, two doctors, same time
        await reset(pool)
        await ins(pool,1,9,A,B,"p1",""); print("5. same patient, other doctor, same time:",(await ins(pool,2,9,A,B,"p2",""))[0])
asyncio.run(main())
