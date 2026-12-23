"""Deliver real TTS audio twice, add messages while processing it and recover a lost ack.

Uses a new local scratch database, the project Redis with a random thread key,
and local ASR, reranking and Qwen. No provider or public messenger is contacted.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import json
import time
from uuid import uuid4

from redis import Redis

from .. import data,jobs,media,sales,protocols
from ..db import row,rows
from ..settings import Settings,ROOT
from ..inference import runner
from .lab import database
from .verify_desktop import require


def execute(engine,settings,tid,key):
    with engine.begin() as c:
        uid=jobs.submit(c,"demo","admissions","reply",key,dict(thread=tid),"live")
    require(jobs.run_once(engine,settings,"live",{"reply":sales.reply},uid),"领取咨询")
    with engine.connect() as c:
        result=row(c,"SELECT state,result,error FROM job WHERE id=:u",u=uid)
    require(result["state"]=="succeeded",str(result["error"])[:110])
    return result["result"]


def until(engine,step,future):
    deadline=time.monotonic()+160
    while time.monotonic()<deadline:
        with engine.connect() as c:
            if row(c,"SELECT seq FROM job_event WHERE step=:step LIMIT 1",step=step):return
        if future.done():
            future.result()
            break
        time.sleep(.02)
    raise RuntimeError("未观察到任务节点 "+step)


def exercise(engine,cfg):
    day=datetime(2026,12,5,12,0,tzinfo=timezone.utc)
    with engine.begin() as c:
        data.ingest(c)
        tid=sales.new_thread(c,"模拟咨询重投",at=day)
        sales.incoming(c,tid,"msg01",message="在职，晚上才能听课。",at=day)
        delivery=dict(clip="samples/inquiry.wav",at=day+timedelta(seconds=3))
        sales.incoming(c,tid,"msg02",**delivery)
        repeated=sales.incoming(c,tid,"msg02",**delivery)
    require(repeated=={"seq":2,"duplicate":True},"重复语音")
    with ThreadPoolExecutor(max_workers=1) as pool:
        task=pool.submit(execute,engine,cfg,tid,"voice-reply")
        until(engine,"FunASR 转写语音",task)
        with engine.begin() as c:
            require(row(c,"SELECT content FROM inbound WHERE seq=2")["content"] is None,"延迟转写")
            sales.incoming(c,tid,"msg03",message="只能周末集中复习。",at=day+timedelta(seconds=5))
        until(engine,"合并消息并检索当前资料",task)
        with engine.begin() as c:
            sales.incoming(c,tid,"msg04",message="预算改为 1500 元，想看当期价格。",at=day+timedelta(seconds=7))
        result=task.result(timeout=210)
    with engine.connect() as c:
        state=sales.read(c,tid)
        old=rows(c,"SELECT detail FROM audit WHERE action='reply.obsolete' ORDER BY seq")
        first=state["replies"][0]
        contrast=next(v["matches"] for v in first["tools"] if v["type"]=="相似咨询重排")
        require({m["outcome"] for m in contrast}>={"won","lost"},"对照咨询")
        fact=first["facts"]
        require(state["messages"][1]["content"] and fact["available"]=="周末"
                and fact["budget"]==1500 and "860" not in first["body"],"以最后一条消息为准")
        require(len(state["messages"])==4 and len(state["replies"])==1 and first["through"]==4 and
                len(old)==1 and old[0]["detail"]==dict(through=2,latest=4),"合并回复")
        require(sales.remembered(cfg,state)=="redis","热缓存")
        price=next(t for t in first["tools"] if t["type"]=="MCP")
        receipt=protocols.tool_receipt(c,"demo","admissions",price["id"])
        require(receipt["count"]==3 and receipt["status"]=="completed","查价回执")
    # Simulate losing the transport acknowledgement, then resubmit from a new consumer.
    retry=execute(engine,cfg,tid,"retry-no-ack")
    with engine.connect() as c:
        ack=row(c,"SELECT receipt FROM outbound WHERE thread_id=:tid AND through=4",tid=tid)
        require(retry["reused"] and ack["receipt"]==result["receipt"]==first["receipt"],"原发送回执")
    key=f"sales:{tid}:4"
    with Redis.from_url(cfg.redis,socket_timeout=3) as r:
        ttl=r.ttl(key)
        require(0<ttl<=3600 and r.pexpire(key,80),"过期时间")
        time.sleep(.125)
        require(not r.exists(key),"键已过期")
    with engine.begin() as c:
        sales.incoming(c,tid,"msg05",message="试听听懂了，自己还是做不出来。",at=day+timedelta(days=1))
    follow=execute(engine,cfg,tid,"follow-up")
    with engine.connect() as c:
        state=sales.read(c,tid)
        new=state["replies"][-1]
        require(len(state["replies"])==2 and follow["memory"]=="postgres" and new["facts"]["budget"]==1500
                and "方法" in new["body"] and "推导" in new["body"] and "预算多少" not in new["body"],"次日接续")
        actions=rows(c,"SELECT step,detail FROM job_event WHERE detail<>'{}'::jsonb ORDER BY seq")
        calls=rows(c,"""SELECT model,operation,state,tokens_in,tokens_out,duration_ms
               FROM call_receipt ORDER BY started_at""")
        require(len(calls)==3 and all(x["state"]=="completed" and "本机" in x["model"] for x in calls),"本机调用")
    return dict(synthetic=True,channel="模拟企业微信",audio_sha256=media.digest(media.file("samples/inquiry.wav")),
                transcript=state["messages"][1]["content"],input_ids=["msg01","msg02","msg02","msg03","msg04","msg05"],
                deliveries=6,unique=5,suppressed=old[0]["detail"],day_one_replies=1,
                accepted_through=[t["through"] for t in state["replies"]],receipt=ack["receipt"],duplicate_ack_recovered=True,
                current_budget=1500,availability=fact["available"],price=dict(result_count=receipt["count"],
                  duration_ms=receipt["duration_ms"],digest=receipt["result_digest"]),cases=contrast,
                ttl_seconds=ttl,forced_expiry_ms=80,followup_memory=follow["memory"],followup=new["body"],
                calls=calls,events=actions)


def main():
    cfg=Settings.read()
    try:
        with database(cfg,str(uuid4())) as engine:
            proof=exercise(engine,cfg)
    finally:runner.close()
    (ROOT/"docs/evidence/dialogue-recovery.json").write_text(
        json.dumps(proof,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(proof["deliveries"],proof["unique"],proof["accepted_through"],proof["followup_memory"])


if __name__=="__main__":main()
