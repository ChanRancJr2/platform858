"""Provision the local Windows runtime. Do not use a pre-existing project virtualenv."""
from __future__ import annotations
import os
import sys
import shutil
from pathlib import Path
import subprocess
import argparse
import json
import hashlib
from models import MODELS

ROOT=Path(__file__).resolve().parents[1]
LOCAL=ROOT/".local"


def run(cmd, cwd=ROOT,**extra):
    print("安装 ·",Path(cmd[0]).name,cmd[1],flush=True)
    subprocess.run([str(v) for v in cmd],cwd=cwd,env={**os.environ,**extra},check=True,
                   creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--offline",action="store_true",help="Use existing UV/npm caches and model files")
    parser.add_argument("--without-models",action="store_true",help="Prepare dependencies before importing verified weights")
    args=parser.parse_args()
    if sys.version_info[:2]!=(3,12) or os.name!="nt":raise SystemExit("本安装器使用 Windows 和 Python 3.12")
    for name in ("docker","uv","node","npm.cmd","powershell.exe"):
        if not shutil.which(name):raise SystemExit("需要先安装 "+name)
    if not any((base/"Microsoft/Edge/Application/msedge.exe").exists() for base in
               (Path(os.environ.get(k,".")) for k in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA"))):
        raise SystemExit("请先安装 Microsoft Edge")
    (LOCAL/"buildtmp").mkdir(exist_ok=True,parents=True)
    os.environ.update(PYTHONUTF8="1",TMP=str(LOCAL/"buildtmp"),TEMP=str(LOCAL/"buildtmp"),UV_HTTP_TIMEOUT="240",
                      UV_CONCURRENT_DOWNLOADS="2",UV_CONCURRENT_INSTALLS="2",UV_SYSTEM_CERTS="true")
    if args.offline:os.environ["UV_OFFLINE"]="true"
    run(["uv","sync","--locked","--python",sys.executable],ROOT/"backend",UV_PROJECT_ENVIRONMENT=str(LOCAL/"engine"))
    for name,manifest in [("flow","backend/requirements-flow-win.txt"),("inference","inference/requirements-win.txt")]:
        venv=LOCAL/name
        py=venv/"Scripts/python.exe"
        if not py.exists():run(["uv","venv","--python",sys.executable,venv])
        if name=="inference":
            run(["uv","pip","install","--python",py,"--index-url","https://download.pytorch.org/whl/cu124",
                 "torch==2.6.0+cu124","torchaudio==2.6.0+cu124"])
        run(["uv","pip","install","--python",py,"-r",manifest])
        run(["uv","pip","check","--python",py])
    npm=shutil.which("npm.cmd")
    run([npm,"ci","--no-audit","--no-fund"]+(["--offline"] if args.offline else []),ROOT/"web")
    run([npm,"run","build"],ROOT/"web")
    if not args.without_models:
        if args.offline:
            for name,(_,revision,files) in MODELS.items():
                folder=LOCAL/"models"/name
                if not (folder/"origin.json").exists():raise SystemExit("离线环境缺少模型 "+name)
                info=json.loads((folder/"origin.json").read_text(encoding="utf8"))
                if info["commit"]!=revision:raise SystemExit("模型版本不匹配 "+name)
                for file in files.split():
                    record=info["files"][file]
                    ref=folder/file
                    if not ref.is_file() or ref.stat().st_size!=record["size"]:raise SystemExit("模型不完整 "+name)
                    if "lfs" in record:
                        with ref.open("rb") as src:
                            if hashlib.file_digest(src,"sha256").hexdigest()!=record["lfs"]["oid"]:
                                raise SystemExit("模型校验失败 "+name)
        else:
            run([sys.executable,"scripts/models.py"])
    print("安装完成。启动 Docker Desktop 后运行 Start-858.cmd。")


if __name__=="__main__":main()
