"""Independent online and offline consumers with durable checkpoints and restart recovery."""
from __future__ import annotations

import argparse
import json
import os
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
    run.update("核对原答与评分点")
    return assessment.grade(run.engine,run.actor,payload["id"],sample=payload.get("sample",False))


def explain(run,payload):
    run.update("查找讲义与录播，安排复练")
    return tutor.explain(run.engine,run.settings,run.actor,payload["id"],payload.get("person"))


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
        result.update(answer=response.content,call=response.id,model=response.response_metadata["model"],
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


def consume(engine,settings,stop,lane):
    from .delivery import OFFLINE,relay,application
    broker=application(settings) if lane=="batch" else None
    last=0
    excluded=()
    while not stop.is_set():
        try:
            if time.monotonic()-last>=(.6 if broker else 4):
                with Redis.from_url(settings.redis,socket_connect_timeout=2,socket_timeout=2) as cache:
                    cache.set("course858:worker:"+lane,str(os.getpid()),ex=600)
                    if broker:
                        excluded=OFFLINE if relay(engine,broker,cache) else ()
                last=time.monotonic()
            if not jobs.run_once(engine,settings,lane,HANDLERS,exclude=excluded):stop.wait(.32 if lane=="live" else .65)
        except Exception:
            traceback.print_exc()
            stop.wait(2)
    if broker:broker.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--init-only",action="store_true")
    args=parser.parse_args()
    os.environ.pop("ACADEMY_CLOUD_BATCH",None)
    settings=Settings.read()
    engine=connect(settings)
    initialize(engine)
    if args.init_only:
        engine.dispose()
        return
    stop=Event()
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    threads=[Thread(target=consume,args=(engine,settings,stop,lane),name=lane) for lane in ["live","batch"]]
    from .telemetry import background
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
    with Redis.from_url(settings.redis,socket_connect_timeout=2) as cache:
        for lane in ("live","batch"):
            key="course858:worker:"+lane
            if cache.get(key)==str(os.getpid()).encode():cache.delete(key)
    engine.dispose()


if __name__=="__main__":main()
