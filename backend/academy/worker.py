"""Independent online and offline consumers with durable checkpoints and restart recovery."""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from threading import Thread,Event
from pathlib import Path
from uuid import uuid4
import traceback
from redis import Redis
from sqlalchemy import text

from . import content,sales,tutor,assessment,data,search,jobs,media,local_model
from .inference import media_text,runner
from .db import connect,row,rows
from .settings import Settings,ROOT,LOCAL
from .fixtures import seed,YEAR,put_source,fingerprint
from .bank import setup


def grade(run,payload):
    run.update("本机 Qwen 逐点评阅与程序核算")
    return assessment.grade(run.engine,run.actor,payload["id"],sample=payload.get("sample",False),local=True)


def explain(run,payload):
    run.update("查找讲义与录播，安排复练")
    return tutor.explain(run.engine,run.settings,run.actor,payload["id"],payload.get("person"),local=True)


def grounded_answer(answer,hit):
    # Quotes are verifiable against the parent document, including numbers and units.
    compact=lambda x:re.sub(r"\s","",x)
    if "资料不足" in answer:return "资料不足，请补充关键词或核对课程资料。","资料不足"
    if len(compact(answer))>=4 and compact(answer) in compact(hit["text"]):
        return answer,"已校对原文"
    return hit["passage"],"已改用来源原文"


def retrieve(run,payload):
    from langchain_core.prompts import ChatPromptTemplate
    run.update("检索当前资料")
    result=search.retrieve(run.engine,run.settings,payload["query"],payload.get("module","platform"))
    if payload.get("explain") and result["hits"]:
        run.update("本地模型组织答案")
        first=result["hits"][0]
        prompt=ChatPromptTemplate.from_messages([
            ("system","参考资料回答问题。只摘录与问题相关的一至两句资料原文，回答简短。无关时回答“资料不足”。"),
            ("human","资料：{fact}\n\n问题：{ask}")])
        chain=prompt | local_model.chat_chain(run.engine,run.actor,"platform",str(run.item["id"]),"rag-answer")
        response=chain.invoke(dict(fact=first["text"][:840],ask=payload["query"]))
        answer,method=grounded_answer(response.content,first)
        result.update(answer=answer,method=method,call=response.id,model=response.response_metadata["model"],
                      citation=first["location"],usage=response.response_metadata["usage"])
    return result


def ingest(run,payload):
    run.update("运行 Prefect 导入任务")
    python=LOCAL/"flow"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    env={k:v for k,v in os.environ.items() if not k.startswith("ACADEMY_CLOUD")}
    with (LOCAL/"resume"/"prefect-worker.log").open("ab") as log:
        proc=subprocess.run([str(python),"-X","utf8","-m","academy.data_flow"],cwd=ROOT/"backend",
            env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=180,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if proc.returncode:raise jobs.Conflict("资料导入中断，请检查本机 Prefect 环境")
    run.update("按备考阶段聚合相似咨询")
    data.question_index(run.engine)
    with run.engine.connect() as c:return row(c,"SELECT left(batch,12) AS batch,summary FROM intake ORDER BY received DESC LIMIT 1")


def recognize(run,payload):
    mode=payload["kind"]
    run.update("RapidOCR 提取图文" if mode=="ocr" else "FunASR 解析音频")
    content=media_text(mode,payload["path"])
    if not content.strip():raise jobs.Conflict("未辨认出文字内容")
    return dict(text=content,kind=mode,path=payload["path"])


def rebuild(run,payload):
    run.update("生成向量并更新检索索引")
    return search.rebuild(run.engine,run.settings,payload.get("code"))


HANDLERS={"production":content.production,"edit":content.edit,"reply":sales.reply,"review":grade,
          "diagnosis":explain,"search":retrieve,"ingest":ingest,"recognize":recognize,"index":rebuild}


def initialize(engine):
    with engine.begin() as c:
        seed(c)
        setup(c)
    media.example_media()


def listen(settings,stop,waiting):
    from .migrate import open_db
    while not stop.is_set():
        try:
            with open_db(settings) as db:
                db.execute("LISTEN academy858_ready")
                while not stop.is_set():
                    for signal in db.notifies(timeout=1,stop_after=1):
                        if signal.payload in waiting:waiting[signal.payload].set()
        except Exception:
            traceback.print_exc()
            stop.wait(2)


def consume(engine,settings,stop,lane,waiting):
    from .delivery import OFFLINE,relay,application
    broker=application(settings) if lane=="batch" else None
    last=0
    excluded=()
    while not stop.is_set():
        woken=waiting.is_set()
        waiting.clear()
        try:
            if (broker and woken) or time.monotonic()-last>=(.6 if broker else 4):
                with Redis.from_url(settings.redis,socket_connect_timeout=2,socket_timeout=2) as cache:
                    cache.set("course858:worker:"+lane,str(os.getpid()),ex=600)
                    if broker:
                        excluded=OFFLINE if relay(engine,broker,cache) else ()
                last=time.monotonic()
            if not jobs.run_once(engine,settings,lane,HANDLERS,exclude=excluded):waiting.wait(.32 if lane=="live" else .65)
        except Exception:
            traceback.print_exc()
            stop.wait(2)
    if broker:broker.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--init-only",action="store_true")
    parser.add_argument("--prepare-lectures",action="store_true")
    args=parser.parse_args()
    os.environ.pop("ACADEMY_CLOUD_BATCH",None)
    settings=Settings.read()
    engine=connect(settings)
    initialize(engine)
    if args.prepare_lectures:
        # Admissions and tutoring must be usable before the first published work.
        from .render import recording
        from .fixtures import COURSE
        for topic in COURSE:
            print("核对模拟录播",topic,flush=True)
            recording(topic)
    if args.init_only:
        engine.dispose()
        return
    stop=Event()
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    waiting={lane:Event() for lane in ("live","batch")}
    threads=[Thread(target=consume,args=(engine,settings,stop,lane,wait),name=lane) for lane,wait in waiting.items()]
    threads.append(Thread(target=listen,args=(settings,stop,waiting),name="db-notifications"))
    from .telemetry import background,flush
    traces=Thread(target=background,args=(engine,settings,stop),daemon=True)
    traces.start()
    for t in threads:t.start()
    print("858 • live + batch",flush=True)
    halt=LOCAL/"resume"/f"stop-{os.getpid()}"
    while not stop.wait(1):
        if halt.is_file() or not all(t.is_alive() for t in threads):
            stop.set()
    for t in threads:t.join(timeout=220)
    traces.join(timeout=15)
    runner.close()
    if not traces.is_alive():
        try:
            flush(engine,settings)
        except Exception as error:
            # Unsent observations remain in PostgreSQL and are retried on startup.
            print("追踪稍后补传",type(error).__name__,flush=True)
    with Redis.from_url(settings.redis,socket_connect_timeout=2) as cache:
        for lane in ("live","batch"):
            key="course858:worker:"+lane
            if cache.get(key)==str(os.getpid()).encode():cache.delete(key)
    engine.dispose()


if __name__=="__main__":main()
