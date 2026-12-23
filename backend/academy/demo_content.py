"""Produce and inspect a fresh, fixed synthetic brief through the real Worker."""
from __future__ import annotations
from datetime import datetime, timezone
from sqlalchemy import text
from .settings import Settings
from .db import connect,row,rows
from .fixtures import seed
from . import content,jobs
from .gateway import report_budget
from .media import file,digest


def run():
    config=Settings.read()
    engine=connect(config)
    with engine.begin() as c:
        seed(c)
        ids=content.create(c,"demo",dict(topic="conv",mode="recording"),"launch-demo-v2")
        c.execute(text("""UPDATE job SET input=input||jsonb_build_object('benchmark',true)
                  WHERE id=:j AND state='queued'"""),dict(j=ids["job"]))
        existing=row(c,"SELECT state FROM job WHERE id=:id",id=ids["job"])
        if existing["state"] in ("failed","blocked"): jobs.retry(c,ids["job"],"demo")
    print(ids,flush=True)
    jobs.run_once(engine,config,"batch",{"production":content.production},ids["job"])
    with engine.connect() as c:
        state=row(c,"SELECT state,error FROM job WHERE id=:id",id=ids["job"])
        print(state)
        for event in rows(c,"SELECT step,state FROM job_event WHERE job_id=:id ORDER BY seq",id=ids["job"]):
            print(event["step"],event["state"])
        works=rows(c,"SELECT id,channel,revision FROM work WHERE project_id=:p",p=ids["project"])
        for work in works:
            if work["revision"]:
                item=content.work_detail(c,work["id"])
                for f in item["files"]: assert digest(file(f["path"]))==f["sha256"]
                print(work["channel"],item["title"],len(item["body"]),len(item["files"]),item["digest"][:10])
        print(report_budget())
        assert state["state"]=="succeeded" and len(works)==5
    engine.dispose()


if __name__=="__main__":
    run()
