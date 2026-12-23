"""Redis delivers opaque job IDs. SQL is the source of truth and the durable outbox."""
from __future__ import annotations

import os
from threading import Event, Thread
from uuid import UUID

from celery import Celery, signals
from celery.worker import state
from redis import Redis
from redis.exceptions import RedisError
from kombu.exceptions import OperationalError

from .db import connect, rows
from .jobs import run_once
from .settings import Settings

OFFLINE=("ingest","index")
READY="course858:worker:celery"
TASK="course858.offline"
QUEUE="course858-index"


def application(settings, *, trial=None, visibility=300):
    """Each destructive test has its own broker prefix and never consumes desktop tasks."""
    suffix=UUID(trial).hex if trial else "desktop"
    app=Celery("academy858",broker=settings.redis.rsplit("/",1)[0]+("/12" if trial else "/2"),
               set_as_current=False)
    app.conf.update(
        accept_content=["json"],task_serializer="json",task_ignore_result=True,
        task_acks_late=True,task_reject_on_worker_lost=True,worker_prefetch_multiplier=1,
        task_default_queue=QUEUE,worker_enable_remote_control=False,
        broker_connection_retry_on_startup=True,broker_connection_timeout=3,
        visibility_timeout=visibility,
        broker_transport_options=dict(visibility_timeout=visibility,global_keyprefix="858:"+suffix+":",
                                      unacked_restore_interval=1 if trial else 10,unacked_restore_throttle=1,
                                      socket_connect_timeout=3,socket_timeout=6))
    return app


def relay(engine,app,cache):
    """Revisit pending rows if publishing fails or the broker loses an unacked message."""
    if not cache.exists(READY):return False
    with engine.connect() as c:
        pending=rows(c,"""SELECT id,revision,attempt FROM job WHERE lane='batch'
                    AND kind=ANY(CAST(:types AS text[]))
                    AND (state='queued' OR (state='running' AND lease_until<clock_timestamp()))
                    ORDER BY created_at LIMIT 48""",types=list(OFFLINE))
    for r in pending:
        uid=str(r["id"])
        key=f"course858:publish:{uid}:{r['revision']}:{r['attempt']}"
        if not cache.set(key,"sent",nx=True,ex=35):continue
        try:
            app.send_task(TASK,args=[uid],queue=QUEUE,retry=False)
        except (OperationalError,RedisError,OSError):
            cache.delete(key)
            return False
    return True


def consume(app,marker,ready,*,queues=(QUEUE,),name="index"):
    """Use solo on Windows. Process exit is cooperative and waits for the current task."""
    def notify(**kwargs):
        ready.set()

    def stop():
        while not done.wait(.4):
            if marker.is_file():
                state.should_stop=0
                return

    done=Event()
    signals.worker_ready.connect(notify,weak=False)
    monitor=Thread(target=stop,daemon=True)
    monitor.start()
    try:
        # A Windows solo process can be idle without an event-loop timer. Recover
        # already expired deliveries before it starts blocking on BRPOP.
        with app.connection_for_read() as connection:
            channel=connection.channel()
            try:channel.qos.restore_visible(interval=1,num=100)
            finally:channel.close()
        worker=app.Worker(pool="solo",concurrency=1,hostname=f"{name}-{os.getpid()}@localhost",
                queues=list(queues),without_mingle=True,without_gossip=True,without_heartbeat=True,
                loglevel="WARNING",send_events=False)
        worker.start()
    finally:
        done.set()
        monitor.join(2)
        signals.worker_ready.disconnect(notify)


def serve(marker):
    from .worker import HANDLERS
    from .inference import runner
    settings=Settings.read()
    engine=connect(settings)
    app=application(settings)
    ready,done=Event(),Event()
    pid=str(os.getpid()).encode()

    @app.task(name=TASK,shared=False)
    def deliver(uid):
        return run_once(engine,settings,"batch",HANDLERS,str(UUID(uid)),only=OFFLINE)

    def heartbeat():
        with Redis.from_url(settings.redis,socket_timeout=3,socket_connect_timeout=3) as cache:
            while not done.is_set():
                if not ready.wait(.5):continue
                try:cache.set(READY,pid,ex=12)
                except RedisError:pass
                done.wait(3)
            try:
                if cache.get(READY)==pid:cache.delete(READY)
            except RedisError:pass

    thread=Thread(target=heartbeat,daemon=True)
    thread.start()
    try:consume(app,marker,ready)
    finally:
        done.set()
        thread.join(5)
        runner.close()
        app.close()
        engine.dispose()
