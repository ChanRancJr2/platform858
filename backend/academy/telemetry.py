"""Export only trace metadata to local Langfuse. Event and observation IDs are stable on retries."""
from __future__ import annotations

from datetime import datetime,timedelta,timezone
import json
from uuid import uuid5,NAMESPACE_URL
from time import perf_counter
from threading import Event

import httpx
from sqlalchemy import text

from .settings import Settings,LOCAL,ROOT
from .db import connect,row,rows
from .fixtures import fingerprint
from . import jobs

def stable(value):
    return str(uuid5(NAMESPACE_URL,"urn:academy858/"+value))


def instant(value):
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")


def event(kind,stamp,**body):
    return {"id":stable(kind+"/"+body["id"]+"/"+fingerprint(body)),"type":kind,
            "timestamp":instant(stamp),"body":body}


def job_events(c,j):
    uid=str(j["id"])
    name=j["module"]+"/"+j["kind"]
    trace=event("trace-create",j["created_at"],id=uid,timestamp=instant(j["created_at"]),name=name,
           tags=[j["module"],j["lane"],"local"],metadata={"state":j["state"],"revision":j["revision"]},
           output={"status":j["state"]},release="858.1")
    events=[trace]
    stages=rows(c,"SELECT seq,step,state,at FROM job_event WHERE job_id=:id ORDER BY seq",id=uid)
    for i,stage in enumerate(stages):
        end=(stages[i+1] if i+1<len(stages) else stage)["at"]
        events.append(event("span-create",stage["at"],id=stable(uid+"/"+str(stage["seq"])),traceId=uid,
             name=stage["step"],startTime=instant(stage["at"]),endTime=instant(end),metadata={"status":stage["state"]},
             level="ERROR" if stage["state"] in {"failed","blocked"} else "DEFAULT"))
    for entry in rows(c,"""SELECT entity,at,detail FROM audit
        WHERE action='tool.end' AND trace=:id ORDER BY seq""",id=uid):
        data=entry["detail"]
        at=entry["at"]
        start=at-timedelta(milliseconds=data["duration_ms"])
        events.append(event("span-create",start,id=stable("tool/"+entry["entity"]),traceId=uid,
            name="MCP/"+data["name"],startTime=instant(start),endTime=instant(at),
            metadata=dict(receipt=entry["entity"],status=data["status"],count=data["count"]),
            level="DEFAULT" if data["status"]=="completed" else "ERROR"))
    return events


def receipt_events(c,r):
    uid=str(r["id"])
    link=row(c,"""SELECT j.id FROM audit a JOIN job j ON a.trace=j.id::text
                      WHERE a.entity=:id AND a.action IN ('llm.completed','llm.failed','local.completed','local.failed')
                      ORDER BY a.seq DESC LIMIT 1""",id=uid)
    trace=str(link["id"]) if link else stable("request/"+uid)
    at=r["started_at"]
    items=[]
    if not link:
        items.append(event("trace-create",at,id=trace,timestamp=instant(at),name=r["module"]+"/"+r["operation"],
                           tags=[r["module"],"model"],metadata={"version":r["prompt_version"]},release="858.1"))
    used=dict(input=r["tokens_in"] or 0,output=r["tokens_out"] or 0,unit="TOKENS",
              totalCost=(r["cost_micro_yuan"] or 0)/1e6)
    items.append(event("generation-create",at,id=uid,traceId=trace,name=r["operation"],
        model=r["model"],startTime=instant(at),endTime=instant(at+timedelta(milliseconds=r["duration_ms"] or 0)),
        version=r["prompt_version"],usage=used,metadata={"application":r["module"],"status":r["state"]},
        level="DEFAULT" if r["state"]=="completed" else "ERROR"))
    return items


def send(client,batch):
    response=client.post("/api/public/ingestion",json={"batch":batch})
    if response.status_code not in (200,207):
        raise RuntimeError("trace upload HTTP "+str(response.status_code))
    result=response.json()
    if result.get("errors") or len(result["successes"])!=len(batch):
        codes=[(e.get("status"),str(e.get("message",""))[:95]) for e in result.get("errors",[])]
        raise RuntimeError("Langfuse 拒收 "+str(codes[:3]))
    return len(batch)


def flush(engine,settings,limit=110):
    sent=0
    with httpx.Client(base_url=settings.trace,auth=settings.trace_keys,trust_env=False,timeout=12) as client:
        status=client.get("/api/public/health").raise_for_status().json()
        with engine.connect() as c:
            tasklist=rows(c,"""SELECT id,module,kind,lane,created_at,revision,state FROM job j WHERE
               state IN ('succeeded','failed','blocked','cancelled') AND NOT EXISTS(
                  SELECT 1 FROM event WHERE business_key='lf-job-'||j.id::text||'-'||j.revision::text)
               ORDER BY created_at LIMIT :limit""",limit=limit)
            calls=rows(c,"""SELECT id,module,operation,model,prompt_version,started_at,duration_ms,
                 tokens_in,tokens_out,cost_micro_yuan,state FROM call_receipt r WHERE
                 state IN ('completed','failed','unknown','denied') AND NOT EXISTS(
                 SELECT 1 FROM event WHERE business_key='lf-call-'||r.id::text)
                 ORDER BY started_at LIMIT :limit""",limit=limit)
            pending=[]
            for j in tasklist:pending.append(("lf-job-"+str(j["id"])+"-"+str(j["revision"]),job_events(c,j)))
            for r in calls:pending.append(("lf-call-"+str(r["id"]),receipt_events(c,r)))
        for start in range(0,len(pending),8):
            group=pending[start:start+8]
            packet=[item for _,items in group for item in items]
            for n in range(0,len(packet),64):sent+=send(client,packet[n:n+64])
            with engine.begin() as c:
                for key,items in group:
                    c.execute(text("""INSERT INTO event(scope,entity,action,payload,business_key)
                        VALUES('platform',:id,'langfuse',jsonb_build_object('events',CAST(:n AS int)),:key)
                        ON CONFLICT DO NOTHING"""),dict(id=items[0]["body"].get("traceId",items[0]["body"]["id"]),
                                                       n=len(items),key=key))
        return dict(version=status.get("version"),sent=sent,jobs=len(tasklist),calls=len(calls))


def verify(engine,settings):
    with engine.connect() as c:
        records=rows(c,"""WITH latest AS (
             SELECT DISTINCT ON (kind) id,kind FROM job WHERE state='succeeded'
             ORDER BY kind,created_at DESC,id DESC)
             SELECT j.id,j.kind,count(e.seq) AS stages,
             (SELECT count(*) FROM audit WHERE action='tool.end' AND trace=j.id::text) AS tools FROM latest j
             JOIN job_event e ON e.job_id=j.id GROUP BY j.id,j.kind ORDER BY j.kind""")
        counters=rows(c,"""SELECT module,count(*) calls,coalesce(sum(tokens_in+tokens_out),0) AS tokens,
            coalesce(sum(cost_micro_yuan),0) AS micro_yuan FROM call_receipt GROUP BY module ORDER BY module""")
    output=[]
    with httpx.Client(base_url=settings.trace,auth=settings.trace_keys,trust_env=False,timeout=10) as client:
        for r in records:
            remote=client.get("/api/public/traces/"+str(r["id"])).raise_for_status().json()
            nodes=remote.get("observations",[])
            spans=[n["name"] for n in nodes if n["type"]=="SPAN"]
            if len(spans)!=r["stages"]+r["tools"]:raise AssertionError("trace count mismatch")
            output.append(dict(trace=str(r["id"]),kind=r["kind"],stages=r["stages"],spans=spans,
                       tool_calls=r["tools"],generations=sum(n["type"]=="GENERATION" for n in nodes)))
        samples=client.get("/api/public/observations",params={"type":"GENERATION","limit":3}).raise_for_status().json()
        if not samples["data"]:raise AssertionError("no model observation")
        observations=[dict(model=x["model"],operation=x["name"],usage=x.get("usage"))
                      for x in samples["data"]]
    return dict(samples=output,models=observations,usage=counters)


def background(engine,settings,stop):
    while not stop.wait(12):
        try:flush(engine,settings)
        except (httpx.HTTPError,RuntimeError,ValueError,OSError):
            if stop.wait(15):return


if __name__=="__main__":
    config=Settings.read()
    engine=connect(config)
    report=flush(engine,config)
    print(report,flush=True)
    evidence=verify(engine,config)
    print("verified",len(evidence["samples"]),len(evidence["models"]))
    (ROOT/"docs/evidence/traces.json").write_text(json.dumps(dict(version=report["version"],**evidence),
        default=str,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    engine.dispose()
