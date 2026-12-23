"""Manage one background component using an instance-specific stop file."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
from threading import Thread,Event
from .settings import Settings,LOCAL


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("unit",choices=["api","worker","celery"])
    parser.add_argument("instance")
    args=parser.parse_args()
    if not re.fullmatch("[a-f0-9]{32}",args.instance):raise RuntimeError("instance id")
    os.environ.pop("ACADEMY_CLOUD_BATCH",None)
    state=LOCAL/"resume"/"process"
    state.mkdir(exist_ok=True,parents=True)
    current=state/(args.unit+".json")
    marker=state/("stop-"+args.instance)
    done=Event()
    def pulse():
        while not done.is_set():
            tmp=current.with_suffix("."+args.instance+".tmp")
            tmp.write_text(json.dumps(dict(instance=args.instance,pid=os.getpid(),unit=args.unit,at=time.time())))
            try:os.replace(tmp,current)
            except PermissionError:pass
            if done.wait(2):return
    heart=Thread(target=pulse,daemon=True)
    heart.start()
    def watch(callback):
        while not done.wait(.45):
            if marker.exists():
                callback()
                return
    try:
        if args.unit=="api":
            import uvicorn
            from .api import create
            config=Settings.read()
            app=uvicorn.Server(uvicorn.Config(create(config),host="127.0.0.1",port=config.web_port,
                    access_log=False,log_level="info",timeout_graceful_shutdown=5))
            Thread(target=watch,args=(lambda:setattr(app,"should_exit",True),),daemon=True).start()
            app.run()
        elif args.unit=="worker":
            from . import worker
            halt=LOCAL/"resume"/f"stop-{os.getpid()}"
            halt.unlink(missing_ok=True)
            Thread(target=watch,args=(halt.touch,),daemon=True).start()
            sys.argv=sys.argv[:1]
            worker.main()
            halt.unlink(missing_ok=True)
        else:
            from .delivery import serve
            serve(marker)
    finally:
        done.set()
        heart.join(3)
        if current.exists() and json.loads(current.read_text())["instance"]==args.instance:
            current.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)


if __name__=="__main__":main()
