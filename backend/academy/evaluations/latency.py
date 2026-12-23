"""M08. Same API, local model, workers and inputs. Only queue assignment changes."""
from __future__ import annotations

from contextlib import ExitStack, closing
from time import perf_counter, sleep
import argparse
import json

import httpx
from sqlalchemy import text

from ..settings import Settings
from ..db import connect, row
from ..delivery import application
from .lab import isolated, redis_trial, launch, serve
from .files import save,EVIDENCE

TASK="course858.test.latency"
REQUESTS=["在职每周学习量","理想采样讲义","时移试听资料","基础班回放天数","入门试听反馈","成绩样本覆盖范围"]
OFFLINE=8
LIMIT_MS=30000


def index(engine):
    # Each job builds a real, transaction-local HNSW index on 512-dimensional vectors.
    # The corpus, repetition factor and PostgreSQL parallelism are identical in both arms.
    with engine.begin() as c:
        c.execute(text("SET LOCAL max_parallel_maintenance_workers=0"))
        c.execute(text("""CREATE TEMPORARY TABLE load858 ON COMMIT DROP AS
              SELECT k.embedding FROM chunk k JOIN source s ON s.id=k.source_id
              CROSS JOIN generate_series(1,48) WHERE s.code IN ('sample-note','shift-note','weekly','score')
              AND s.active AND k.embedding IS NOT NULL"""))
        c.execute(text("CREATE INDEX ON load858 USING hnsw (embedding public.vector_cosine_ops)"))
        info=row(c,"SELECT count(*) AS n FROM load858")
        assert info["n"]>0
        return dict(vectors=info["n"])


def answer(client,tag,i):
    uid=client.post("/api/search",json=dict(query=REQUESTS[i],explain=True,key=tag)).raise_for_status().json()["job"]
    deadline=perf_counter()+180
    while perf_counter()<deadline:
        item=client.get("/api/jobs/"+uid).raise_for_status().json()
        if item["state"]=="succeeded":
            r=item["result"]
            assert r["answer"] and r["usage"]["completion_tokens"]>0
            return dict(job=uid,model=r["model"],usage=r["usage"],call=r["call"],query=REQUESTS[i],
                        citation=r["citation"],search_ms=r["ms"],release=r["release"])
        if item["state"] not in ("queued","running"):raise RuntimeError(item["state"])
        sleep(.07)
    raise TimeoutError("answer timeout")


def client_for(settings):
    c=httpx.Client(base_url=settings.origin,headers={"X-858":"desktop"},trust_env=False,timeout=25)
    c.post("/api/session",json={"account":"demo"}).raise_for_status()
    return c


def child(trial,unit):
    settings=Settings.read()
    engine=connect(settings)
    client=client_for(settings)
    cache=redis_trial(settings)
    app=application(settings,trial=trial,visibility=240)
    queue="mixed" if unit.startswith("shared") else ("questions" if unit.endswith("a") else "builds")
    prefix="858:"+trial+":"
    @app.task(name=TASK,shared=False)
    def handle(tag,kind,i):
        start=perf_counter()
        try:
            result=answer(client,trial+"-"+tag,i) if kind=="live" else index(engine)
            packet=dict(result=result)
        except Exception as exc:
            packet=dict(error=type(exc).__name__)
        packet.update(tag=tag,worker=unit,service_ms=round((perf_counter()-start)*1000,2))
        cache.rpush(prefix+"finished",json.dumps(packet))
    try:serve(app,trial,unit,[queue])
    finally:
        client.close()
        cache.close()
        app.close()
        engine.dispose()


def burst(cache,app,trial,arm,wave):
    # Start the clock on the client just before enqueue. Include message delivery and reply collection.
    issued={}
    for kind,count in (("batch",OFFLINE),("live",len(REQUESTS))):
        queue="mixed" if arm=="shared" else ("questions" if kind=="live" else "builds")
        for i in range(count):
            tag=f"{arm}-{wave}-{kind}-{i}"
            issued[tag]=(perf_counter(),kind,i)
            app.send_task(TASK,args=[tag,kind,i],queue=queue,retry=False)
    output=[]
    while issued:
        entry=cache.blpop("858:"+trial+":finished",timeout=3)
        if not entry:
            if perf_counter()-min(v[0] for v in issued.values())>240:raise TimeoutError("worker timeout")
            continue
        rec=json.loads(entry[1])
        started,kind,i=issued.pop(rec["tag"])
        elapsed=round((perf_counter()-started)*1000,2)
        if rec.get("error"):raise RuntimeError(rec["tag"]+" "+rec["error"])
        output.append(dict(id=rec.pop("tag"),arm=arm,kind=kind,wave=wave,position=i,
              source="本机 Celery、Redis、pgvector、FastAPI、混合检索与 Qwen 实测",
              threshold_ms=LIMIT_MS,ms=elapsed,timeout=elapsed>LIMIT_MS,**rec))
    print(arm,wave,[r["ms"] for r in output if r["kind"]=="live"],flush=True)
    return output


def measure():
    with isolated(visibility=240) as (settings,trial,path,cache,app):
        with closing(client_for(settings)) as client:
            for i in range(len(REQUESTS)):answer(client,trial+"-warm-"+str(i),i)
        e=connect(settings)
        print("prewarm",index(e),flush=True)
        e.dispose()
        data=[]
        for wave,arm in enumerate(("shared","split","split","shared")):
            with ExitStack() as workers:
                for unit in ("a","b"):
                    workers.enter_context(launch("latency",path,arm+str(wave)+unit))
                data.extend(burst(cache,app,trial,arm,wave))
        assert len({r["result"]["vectors"] for r in data if r["kind"]=="batch"})==1
        assert len({r["result"]["release"] for r in data if r["kind"]=="live"})==1
        return data


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--child",nargs=2)
    p.add_argument("--followup",action="store_true",help="Keep initial measurements and store a separate retest")
    opt=p.parse_args()
    if opt.child:child(*opt.child)
    elif opt.followup:
        from .scoring import m08
        records=measure()
        save("M08",records,EVIDENCE/"retest")
        print(m08(records))
    else:save("M08",measure())
