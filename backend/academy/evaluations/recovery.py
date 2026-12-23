"""Crash an isolated worker after commit but before ack. Observe genuine Redis redelivery."""
from __future__ import annotations

import argparse
import json
import os
import time
from uuid import UUID

from sqlalchemy import text
from .. import jobs
from ..settings import ROOT, Settings
from ..delivery import application, QUEUE, TASK
from ..db import row,rows
from .lab import isolated, database, trial_db, redis_trial, launch, serve


def child(trial,unit):
    assert unit in ("crash","resume")
    settings=Settings.read()
    app=application(settings,trial=trial,visibility=3)
    engine=trial_db(settings,trial)
    cache=redis_trial(settings)

    def operation(run,payload):
        uid=str(run.item["id"])
        saved=run.saved(uid,"已提取资料",1,payload)
        if not saved:run.save(uid,"已提取资料",1,payload,{"rows":7})
        with engine.begin() as c:
            jobs.locked(c,run.item)
            c.execute(text("""INSERT INTO event(scope,entity,action,payload,business_key)
              VALUES ('trial',:uid,'receipt','{}',:uid) ON CONFLICT DO NOTHING"""),{"uid":uid})
            if unit=="crash":
                # Accelerate only the test lease. The worker and broker remain unmodified.
                c.execute(text("""UPDATE job SET lease_until=clock_timestamp()+interval '1 second'
                                  WHERE id=:id"""),{"id":run.item["id"]})
        if unit=="crash":os._exit(73)
        return {"checkpoint":bool(saved)}

    @app.task(name=TASK,bind=True,shared=False)
    def deliver(self,uid):
        taken=jobs.run_once(engine,settings,"batch",{"index":operation},str(UUID(uid)),only=["index"])
        cache.rpush("858:"+trial+":receipts",json.dumps(dict(delivery=self.request.id,
                   redelivered=bool(self.request.delivery_info.get("redelivered")),claimed=taken)))
    try:serve(app,trial,unit,[QUEUE])
    finally:
        cache.close()
        engine.dispose()
        app.close()


def measure():
    with isolated() as (settings,trial,path,cache,app), database(settings,trial) as engine:
        prefix="858:"+trial+":"
        with engine.begin() as c:
            uid=jobs.submit(c,"demo","platform","index","trial",{"item":"synthetic"})
        with launch("recovery",path,"crash") as proc:
            original=app.send_task(TASK,args=[uid],queue=QUEUE,retry=False)
            assert proc.wait(30)==73
        with engine.connect() as c:
            prior=row(c,"SELECT state,attempt FROM job WHERE id=:uid",uid=uid)
            assert prior==dict(state="running",attempt=1)
        pending=cache.hlen(prefix+"unacked")
        assert pending==1
        time.sleep(3.6)
        with app.connection_for_read() as conn:
            channel=conn.channel()
            print("visibility",channel.qos.visibility_timeout,"ready for redelivery",
                    cache.zcount(prefix+"unacked_index",0,time.time()-3),flush=True)
            channel.close()
        with launch("recovery",path,"resume"):
            def receipt():
                limit=time.monotonic()+35
                while time.monotonic()<limit:
                    r=cache.lpop(prefix+"receipts")
                    if r:return json.loads(r)
                    time.sleep(.15)
                raise TimeoutError("no delivery receipt")
            again=receipt()
            assert again["delivery"]==original.id and again["redelivered"] and again["claimed"]
            duplicate=app.send_task(TASK,args=[uid],queue=QUEUE,retry=False)
            ignored=receipt()
            assert ignored["delivery"]==duplicate.id and not ignored["claimed"]
        with engine.connect() as c:
            final=row(c,"SELECT state,attempt,result FROM job WHERE id=:uid",uid=uid)
            events=rows(c,"SELECT step,state FROM job_event WHERE job_id=:uid ORDER BY seq",uid=uid)
            count=row(c,"SELECT count(*) AS n FROM event WHERE business_key=:uid",uid=uid)["n"]
        assert count==1 and final==dict(state="succeeded",attempt=2,result={"checkpoint":True})
        assert cache.hlen(prefix+"unacked")==0
        return dict(type="Celery solo / Redis acknowledgements / PostgreSQL",visibility_s=3,
                test_lease_s=1,initial=prior,exit_code=73,unacked=pending,recovered=again,
                duplicate=ignored,final=final,receipts=count,events=events)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--child",nargs=2)
    opt=p.parse_args()
    if opt.child:child(*opt.child)
    else:
        result=measure()
        report=ROOT/"docs"/"evidence"/"queue-recovery.json"
        report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        print(result)
