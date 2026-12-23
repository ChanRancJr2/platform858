"""Local launcher. Never kills processes by name, opens firewall rules or removes data."""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4
import webbrowser

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from academy.settings import Settings,LOCAL,CONFIG

RUNTIME=LOCAL/"resume"
STATE=RUNTIME/"process"
PYTHON=Path(sys.executable)
HIDDEN=getattr(subprocess,"CREATE_NO_WINDOW",0)


def env():
    tmp=LOCAL/"buildtmp"
    tmp.mkdir(parents=True,exist_ok=True)
    initial={k:v for k,v in os.environ.items() if k not in ("ACADEMY_CLOUD_BATCH","DATABASE_URL","PREFECT_API_URL")}
    initial.update(PYTHONUTF8="1",TMP=str(tmp),TEMP=str(tmp),PYTHONIOENCODING="utf-8",APP858_ENV="local",
                   HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
    return initial


def active(name):
    f=STATE/(name+".json")
    if not f.is_file():return None
    try:
        data=json.loads(f.read_text())
        if data["unit"]==name and 0<=time.time()-data["at"]<15 and len(data["instance"])==32:
            return data
    except (OSError,ValueError,KeyError):return None


def start(name):
    if active(name):return
    nonce=uuid4().hex
    with (RUNTIME/(name+".log")).open("ab") as log:
        handle=subprocess.Popen([PYTHON,"-X","utf8","-u","-m","academy.server",name,nonce],
                  cwd=ROOT/"backend",stdin=subprocess.DEVNULL,stdout=log,stderr=log,env=env(),
                  creationflags=HIDDEN|getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0),
                  start_new_session=os.name!="nt")
    for _ in range(80):
        alive=active(name)
        if alive and alive["instance"]==nonce:
            print("已启动",name,flush=True)
            return
        if handle.poll() is not None:break
        time.sleep(.3)
    raise RuntimeError(f"{name} 启动中断，请查看 .local/resume/{name}.log")


def stop(name):
    current=active(name)
    if not current:return
    request=STATE/("stop-"+current["instance"])
    request.touch()
    for _ in range(520):
        check=active(name)
        if not check or check["instance"]!=current["instance"]:
            print("已停止",name,flush=True)
            return
        time.sleep(.5)
    raise RuntimeError(f"{name} 仍在处理任务，已保留数据库服务")


def docker(action,trial=False):
    args=[str(PYTHON),str(ROOT/"scripts/services.py"),action,"--search","--trace"]
    if trial:args.append("--trial")
    subprocess.run(args,cwd=ROOT,env=env(),creationflags=HIDDEN,check=True)


def invoke(module,*args,python=PYTHON):
    subprocess.run([str(python),"-X","utf8","-m","academy."+module,*args],
          cwd=ROOT/"backend",creationflags=HIDDEN,check=True,env=env())


def health(retries=1):
    import httpx
    cfg=Settings.read()
    with httpx.Client(base_url=cfg.origin,trust_env=False,timeout=8) as c:
        for _ in range(retries):
            try:
                state=c.get("/api/health").raise_for_status().json()
                if all(state[k] for k in ("ok","redis","live","batch","celery")) and all(active(n) for n in ("api","worker","celery")):
                    return state
            except (httpx.HTTPError,ValueError,KeyError):pass
            if retries>1:time.sleep(.7)
    raise RuntimeError("服务未全部就绪，请检查 .local/resume 下的 api.log 和 worker.log")


def check():
    import httpx
    from academy.search import INDEX,elastic
    cfg=Settings.read()
    state=health(5)
    with httpx.Client(base_url=cfg.origin,trust_env=False,timeout=12) as c:
        html=c.get("/").raise_for_status().text
        assert 'id="root"' in html
        module=re.search(r'src="(/assets/[^"]+\.js)"',html)
        if not module or "javascript" not in c.get(module[1]).raise_for_status().headers.get('content-type',''):
            raise RuntimeError("前端脚本类型错误")
        s=c.post("/api/session",headers={"X-858":"desktop"},json={"account":"demo"}).raise_for_status().json()
        assert len(s["modules"])==6
        for x in s["modules"]:
            r=c.get("/api/hub/"+x["slug"]).raise_for_status().json()
            if not r:raise RuntimeError(x["title"])
            print("通过",str(x["ordinal"]).zfill(2),x["title"])
    with elastic(cfg) as es:
        n=es.count(index=INDEX)["count"]
        if not n:raise RuntimeError("检索索引为空")
    with httpx.Client(base_url=cfg.trace,auth=cfg.trace_keys,trust_env=False,timeout=8) as traces:
        version=traces.get("/api/public/health").raise_for_status().json()["version"]
        traces.get("/api/public/projects").raise_for_status()
        print("通过　Langfuse",version)
    print(f"通过　数据库 {state['version']}，Redis，Elasticsearch {n} 个片段，在线队列与 Celery 后台任务")


def bootstrap():
    from academy.db import connect,row
    from academy.search import INDEX,elastic,rebuild
    cfg=Settings.read()
    invoke("migrate")
    invoke("worker","--init-only")
    e=connect(cfg)
    with e.connect() as c:
        intake=row(c,"SELECT count(*) AS n FROM intake")["n"]
        scores=row(c,"SELECT count(DISTINCT code) AS n FROM experiment")["n"]
        missing=row(c,"SELECT count(*) AS n FROM chunk k JOIN source s ON s.id=k.source_id WHERE s.active AND k.embedding IS NULL")["n"]
    if scores<11 and (ROOT/"docs/evidence/metrics.json").is_file():
        invoke("evaluations.report","--verify","--publish")
    if not intake:
        py=LOCAL/"flow"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
        invoke("data_flow",python=py)
    with elastic(cfg) as es:exists=es.indices.exists(index=INDEX)
    if missing or not exists:print(rebuild(e,cfg))
    e.dispose()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["start","stop","check","status","restart"])
    parser.add_argument("--existing",action="store_true",help="keep Docker services, manage the app only")
    parser.add_argument("--no-open",action="store_true")
    parser.add_argument("--trial",action="store_true",help="first installation in a separate checkout on 19580")
    opts=parser.parse_args()
    if opts.trial and CONFIG.exists() and Settings.read().stack!="course858test":
        raise RuntimeError("此目录已有正式演示数据。验证实例请使用独立副本。")
    STATE.mkdir(parents=True,exist_ok=True)
    if opts.action=="status":
        for n in ("api","worker","celery"):print(n,"运行中" if active(n) else "已停止")
        if CONFIG.exists() and not opts.existing:docker("status")
    if opts.action in ("stop","restart"):
        for n in ("api","worker","celery"):stop(n)
        if not opts.existing and CONFIG.exists() and opts.action=="stop":docker("stop")
    if opts.action in ("start","restart"):
        if not (ROOT/"web/dist/index.html").is_file():raise RuntimeError("请先在 web 目录运行 npm run build")
        if not opts.existing:docker("up",opts.trial)
        cfg=Settings.read()
        if not active("api"):
            try:
                with socket.create_connection(("127.0.0.1",cfg.web_port),timeout=.4):
                    raise RuntimeError("工作台端口被其他程序占用，未接管")
            except OSError:pass
        if not opts.existing:bootstrap()
        for n in ("celery","worker","api"):start(n)
        health(90)
        print(cfg.origin,flush=True)
        if not opts.no_open:webbrowser.open(cfg.origin)
    if opts.action=="check":check()


if __name__=="__main__":
    try:main()
    except (RuntimeError,subprocess.CalledProcessError) as exc:
        print("未完成 ·",exc,file=sys.stderr)
        raise SystemExit(1)
