"""PostgreSQL work queue, guarded leases and event replay. All identifiers are server scoped."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from hashlib import sha256
import json
from threading import Event,Thread
from time import sleep
from uuid import UUID,uuid4

from sqlalchemy import text
from psycopg.types.json import Jsonb

from .db import row,rows,audit,operation
from .fixtures import fingerprint


class Conflict(ValueError):
    pass


class LostLease(Conflict):
    pass


def emit(c,uid,step,state,**detail):
    c.execute(text("INSERT INTO job_event(job_id,step,state,detail) VALUES(:id,:step,:state,:data)"),
              dict(id=uid,step=step,state=state,data=Jsonb(detail)))


def notify_worker(c,lane):
    # PostgreSQL delivers this only on commit. Idle polling remains the durable fallback.
    c.execute(text("SELECT pg_notify('academy858_ready',:lane)"),{"lane":lane})


def submit(c,actor,module,kind,key,payload,lane="batch"):
    if len(key)>128 or not key: raise ValueError("缺少业务请求号")
    data=dict(a=actor,m=module,k=kind,b=key,x=Jsonb(payload),l=lane)
    created=row(c,"""INSERT INTO job(actor,module,kind,business_key,input,lane)
        VALUES (:a,:m,:k,:b,:x,:l) ON CONFLICT DO NOTHING RETURNING id""",**data)
    if created:
        uid=created["id"]
        emit(c,uid,"受理","queued")
        notify_worker(c,lane)
        audit(c,actor,module,"job.submit",str(uid),kind=kind)
    else:
        match=row(c,"""SELECT id,input,lane FROM job
              WHERE actor=:a AND module=:m AND kind=:k AND business_key=:b""",**data)
        if match["input"]!=payload or match["lane"]!=lane:
            raise Conflict("同一请求号对应的内容已经改变")
        uid=match["id"]
    return str(uid)


def claim(c,lane,uid=None,*,only=None,exclude=()):
    item=row(c,"""WITH candidate AS (
        SELECT id FROM job WHERE lane=:lane AND (CAST(:uid AS uuid) IS NULL OR id=CAST(:uid AS uuid))
          AND kind<>ALL(CAST(:exclude AS text[]))
          AND (CAST(:only AS text[]) IS NULL OR kind=ANY(CAST(:only AS text[])))
          AND (state='queued' OR (state='running' AND lease_until<clock_timestamp()))
          ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
        ) UPDATE job j SET state='running',attempt=attempt+1,lease=gen_random_uuid(),
           lease_until=clock_timestamp()+interval '120 seconds',updated_at=clock_timestamp()
           FROM candidate WHERE j.id=candidate.id RETURNING j.*""",lane=lane,uid=uid,
           only=list(only) if only is not None else None,exclude=list(exclude))
    if not item: return None
    if item["attempt"]>4:
        finish(c,item,"blocked",error="多次中断，需手动检查回执")
        return None
    emit(c,item["id"],"领取" if item["attempt"]==1 else "恢复","running",attempt=item["attempt"])
    return item


def locked(c,item,*,require_active=True):
    current=row(c,"""SELECT j.revision,a.active FROM job j JOIN account a ON a.id=j.actor
             WHERE j.id=:id AND j.lease=:lease AND j.state='running'
             AND j.lease_until>=clock_timestamp() FOR UPDATE OF j""",id=item["id"],lease=item["lease"])
    if not current or item["revision"]!=current["revision"]: raise LostLease("任务已重新领取")
    if require_active and not current["active"]: raise PermissionError("账号已停用")


def finish(c,item,state,result=None,error=None):
    locked(c,item,require_active=state=="succeeded")
    c.execute(text("""UPDATE job SET state=:s,lease=NULL,lease_until=NULL,result=:r,error=:e,
           updated_at=clock_timestamp() WHERE id=:uid"""),
           dict(s=state,r=Jsonb(result) if result is not None else None,e=error,uid=item["id"]))
    emit(c,item["id"],"完成" if state=="succeeded" else "中止",state,reason=error)


def retry(c,uid,actor):
    record=row(c,"""UPDATE job SET state='queued',revision=revision+1,attempt=0,error=NULL,
                    updated_at=clock_timestamp() WHERE actor=:a AND id=:id AND state IN ('failed','blocked')
                    RETURNING id,lane""",a=actor,id=uid)
    if not record: raise Conflict("当前状态无法重试")
    emit(c,uid,"重新排队","queued")
    notify_worker(c,record["lane"])


@dataclass
class Run:
    engine: object
    settings: object
    item: dict

    @property
    def actor(self):
        return self.item["actor"]

    def update(self,step,**data):
        with self.engine.begin() as c:
            locked(c,self.item)
            emit(c,self.item["id"],step,"running",**data)

    def saved(self,scope,node,revision,depends):
        with self.engine.begin() as c:
            locked(c,self.item)
            saved=row(c,"""SELECT output FROM checkpoint WHERE module=:m AND scope=:s AND node=:n
                    AND revision=:r AND dependencies=:d""",m=self.item["module"],s=scope,n=node,
                    r=revision,d=fingerprint(depends))
            if saved:
                emit(c,self.item["id"],node,"reused")
                return saved["output"]

    def save(self,scope,node,revision,depends,output):
        with self.engine.begin() as c:
            locked(c,self.item)
            c.execute(text("""INSERT INTO checkpoint(module,scope,node,revision,dependencies,output)
                     VALUES(:m,:s,:n,:r,:d,:o) ON CONFLICT DO NOTHING"""),
                     dict(m=self.item["module"],s=scope,n=node,r=revision,d=fingerprint(depends),o=Jsonb(output)))
            emit(c,self.item["id"],node,"completed")
        return output


def pulse(engine,item,stop):
    while not stop.wait(25):
        with engine.begin() as c:
            result=c.execute(text("""UPDATE job SET lease_until=clock_timestamp()+interval '120 seconds'
                 WHERE id=:id AND lease=:lease AND lease_until>clock_timestamp()"""),
                 {"id":item["id"],"lease":item["lease"]})
            if result.rowcount!=1: break


def run_once(engine,settings,lane,handlers,uid=None,*,only=None,exclude=()):
    with engine.begin() as c:
        item=claim(c,lane,uid,only=only,exclude=exclude)
    if not item: return False
    stop=Event()
    heartbeat=Thread(target=pulse,args=(engine,item,stop),daemon=True)
    heartbeat.start()
    try:
        with operation(str(item["id"])):
            try:
                handler=handlers[item["kind"]]
                run=Run(engine,settings,item)
                run.update("校验输入")
                result=handler(run,item["input"])
                with engine.begin() as c: finish(c,item,"succeeded",result)
            except LostLease:
                return False
            except Exception as exc:
                import traceback
                traceback.print_exc()
                safe=str(exc)[:120] if isinstance(exc,(Conflict,PermissionError)) else type(exc).__name__
                with engine.begin() as c:
                    finish(c,item,"blocked" if isinstance(exc,(PermissionError,Conflict)) else "failed",error=safe)
    finally:
        stop.set()
        heartbeat.join(timeout=3)
    return True
