"""Serialized child process for real BGE, cross-encoder, OCR and ASR inference."""
from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import sys

from .settings import LOCAL,ROOT

MEDIA=LOCAL/"resume"/"media"
WEIGHTS=LOCAL/"models"


class OfflineRunner:
    def __init__(self):
        self.proc=None
        self.lock=threading.RLock()
        self.results=None
        self.model_devices={}

    def start(self):
        if self.proc and self.proc.poll() is None: return
        python=LOCAL/"inference"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
        (LOCAL/"resume").mkdir(parents=True,exist_ok=True)
        with (LOCAL/"resume"/"inference.log").open("ab") as log:
            self.proc=subprocess.Popen([str(python),"-X","utf8","-u",str(ROOT/"inference"/"worker.py")],
                cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,
                env={**os.environ,"PYTHONIOENCODING":"utf-8"},encoding="utf-8",
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.results=queue.Queue()
        def pump(stream,q):
            try:
                for line in stream:
                    q.put(line)
            finally:
                q.put(None)
        threading.Thread(target=pump,args=(self.proc.stdout,self.results),daemon=True).start()

    def run(self,name,**params):
        with self.lock:
            self.start()
            self.proc.stdin.write(json.dumps(dict(name=name,**params))+"\n")
            self.proc.stdin.flush()
            try: data=self.results.get(timeout=180)
            except queue.Empty:
                self.close()
                raise TimeoutError("本机模型加载超时") from None
            if data is None: raise RuntimeError("模型进程退出，请检查推理环境")
            packet=json.loads(data)
            if "error" in packet:
                raise RuntimeError(f"本地推理失败 {name}: {packet['error']}")
            result=packet["result"]
            self.model_devices[name]=result.get("device")
            return result

    def close(self):
        with self.lock:
            if self.proc:
                if self.proc.poll() is None:
                    self.proc.stdin.close()
                    try: self.proc.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        self.proc.terminate()
                        self.proc.wait(timeout=8)
                self.proc=None


runner=OfflineRunner()
atexit.register(runner.close)


def embed(texts):
    return runner.run("encoder",entries=texts)["values"]


def rerank(query,texts):
    return runner.run("reranker",entries=[[query,text] for text in texts])["values"]


def media_text(name,relative):
    return runner.run(name,file=relative)["text"]
