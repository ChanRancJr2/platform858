"""Process-isolated trials. Never change the desktop database or consume its broker queue."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from threading import Thread, Event
from types import SimpleNamespace
from uuid import uuid4,UUID
import os
import sys
import time
import subprocess

from psycopg import sql
from redis import Redis

from ..settings import Settings, LOCAL, ROOT
from ..db import connect
from ..migrate import migrate, open_db
from ..delivery import application, consume
from ..fixtures import seed


def trial_db(settings,trial):
    return connect(SimpleNamespace(db=settings.db.set(database="trial_"+UUID(trial).hex)))


@contextmanager
def database(settings,trial):
    name="trial_"+UUID(trial).hex
    identifier=sql.Identifier(name)
    with open_db(settings) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
        try:
            with open_db(settings,name) as conn:migrate(conn)
            e=trial_db(settings,trial)
            try:
                with e.begin() as c:seed(c)
                yield e
            finally:e.dispose()
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(identifier))


def redis_trial(settings):
    return Redis.from_url(settings.redis.rsplit("/",1)[0]+"/12",socket_timeout=6)


@contextmanager
def isolated(visibility=3):
    settings=Settings.read()
    trial=uuid4().hex
    path=LOCAL/"resume"/"lab"/trial
    path.mkdir(parents=True)
    with redis_trial(settings) as cache:
        app=application(settings,trial=trial,visibility=visibility)
        try:yield settings,trial,path,cache,app
        finally:
            app.close()
            keys=list(cache.scan_iter(match="858:"+trial+":*"))
            if keys:cache.delete(*keys)


@contextmanager
def launch(module,path,unit,*,timeout=100):
    assert UUID(path.name).hex==path.name and unit.isalnum()
    ready=path/(unit+".ready")
    stop=path/(unit+".stop")
    env={k:v for k,v in os.environ.items() if k!="ACADEMY_CLOUD_BATCH"}
    env.update(PYTHONUTF8="1",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
    with (path/(unit+".log")).open("ab") as log:
        worker=subprocess.Popen([sys.executable,"-X","utf8","-m","academy.evaluations."+module,
                   "--child",path.name,unit],cwd=ROOT/"backend",env=env,stdin=subprocess.DEVNULL,
                   stdout=log,stderr=log,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            t=time.monotonic()
            while not ready.exists():
                if worker.poll() is not None or time.monotonic()-t>timeout:
                    raise RuntimeError(f"worker {unit} unavailable, see {path.name}/{unit}.log")
                time.sleep(.08)
            yield worker
        finally:
            stop.touch()
            if worker.poll() is None:
                try:worker.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    worker.terminate()
                    worker.wait(8)
                    raise


def serve(app,trial,unit,queues):
    assert unit.isalnum()
    folder=LOCAL/"resume"/"lab"/UUID(trial).hex
    ready=Event()
    def mark():
        if ready.wait(100):(folder/(unit+".ready")).touch()
    Thread(target=mark,daemon=True).start()
    consume(app,folder/(unit+".stop"),ready,queues=queues,name=unit)
