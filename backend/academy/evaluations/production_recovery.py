"""Interrupt actual five-channel production immediately after its first durable edition.

Run on a bootstrapped desktop. Only a new trial PostgreSQL database can be selected
by the child. It reads the installed synthetic search index and uses local inference.
"""
from __future__ import annotations

import argparse
import json
import os
from uuid import UUID, uuid4

from sqlalchemy import text

from .. import content, jobs, media
from ..db import connect, row, rows
from ..inference import runner
from ..settings import LOCAL, Settings
from .lab import database, launch, trial_db
from .verify_desktop import require


def child(trial,unit):
    os.environ.pop("ACADEMY_CLOUD_BATCH",None)
    cfg=Settings.read()
    engine=trial_db(cfg,trial)
    folder=LOCAL/"resume"/"lab"/UUID(trial).hex
    if unit=="interrupt":
        original=content.commit_work

        def exit_after_commit(run,*args,**kwargs):
            original(run,*args,**kwargs)
            # Only this worker is stopped. The parent advances its lease after observing the exit.
            runner.close()
            os._exit(73)
        content.commit_work=exit_after_commit
    (folder/(unit+".ready")).touch()
    try:
        require(jobs.run_once(engine,cfg,"batch",{"production":content.production}),"未领取制作任务")
    finally:
        runner.close()
        engine.dispose()


def copy_index(cfg,engine):
    primary=connect(cfg)
    try:
        with primary.connect() as c:
            items=rows(c,"""SELECT k.id,k.body,k.embedding::text AS vec,k.encoder FROM chunk k
               JOIN source s ON s.id=k.source_id WHERE s.active AND s.code IN ('sample-note','sample-clip')""")
        require(items and all(x["vec"] for x in items),"请先启动工作台建立索引")
        with engine.begin() as c:
            for item in items:
                written=c.execute(text("""UPDATE chunk SET embedding=CAST(:vec AS public.vector),encoder=:encoder
                    WHERE id=:id AND body=:body"""),item)
                require(written.rowcount==1,"已安装的合成资料与演示版本不同")
    finally:
        primary.dispose()


def state(engine):
    with engine.connect() as c:
        task=row(c,"SELECT id,state,attempt,error FROM job WHERE kind='production'")
        editions=rows(c,"""SELECT w.channel,e.digest,e.files FROM edition e JOIN work w ON w.id=e.work_id
                      ORDER BY w.channel""")
        calls=rows(c,"SELECT id FROM call_receipt WHERE state='completed' ORDER BY id")
        reused=rows(c,"SELECT step FROM job_event WHERE state='reused' ORDER BY seq")
    for edition in editions:
        for f in edition["files"]:
            require(media.digest(media.file(f["path"]))==f["sha256"],"成品校验不一致")
    return dict(job=str(task["id"]),attempt=task["attempt"],state=task["state"],
                channels={e["channel"]:e["digest"] for e in editions},editions=len(editions),
                calls=[str(x["id"]) for x in calls],reused=[x["step"] for x in reused])


def run():
    cfg=Settings.read()
    trial=uuid4().hex
    path=LOCAL/"resume"/"lab"/trial
    path.mkdir(parents=True)
    with database(cfg,trial) as engine:
        copy_index(cfg,engine)
        with engine.begin() as c:
            content.create(c,"demo",dict(topic="sample",mode="slides"),trial)
        with launch("production_recovery",path,"interrupt") as process:
            code=process.wait(timeout=360)
            require(code==73,"进程没有停在首份成品提交后")
        before=state(engine)
        require(before["state"]=="running" and before["attempt"]==1 and before["editions"]==1
                and len(before["calls"])==5,"中断前的任务状态")
        print("已确认首份成品与五次模型回执，准备重启")
        with engine.begin() as c:
            c.execute(text("UPDATE job SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:id"),
                      {"id":before["job"]})
        with launch("production_recovery",path,"resume") as process:
            require(process.wait(timeout=360)==0,"恢复进程异常")
        after=state(engine)
        require(before["job"]==after["job"] and after["attempt"]==2 and after["state"]=="succeeded","恢复后状态")
        require(after["editions"]==5 and set(after["channels"])==set(content.CHANNELS),"五渠道版本数")
        require(before["channels"].items()<=after["channels"].items(),"重复生成了已完成的渠道")
        require(before["calls"]==after["calls"] and len(after["reused"])==5,"重复生成文案或丢失检查点")
        result=dict(synthetic=True,cloud_calls=0,lease_advanced=True,exit_code=code,before=before,after=after)
        dest=LOCAL/"resume"/"proof"/"production-recovery.json"
        dest.parent.mkdir(exist_ok=True,parents=True)
        dest.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
        print("通过 · 两个进程共制作五份成品，同一任务、五份模型回执、五个检查点")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child",nargs=2)
    args=parser.parse_args()
    if args.child:
        if args.child[1] not in {"interrupt","resume"}:raise ValueError("未知的实验阶段")
        child(*args.child)
    else:run()
