"""Observe SSE over a real socket, one fixed synthetic summary per authorized model."""
from __future__ import annotations

from time import perf_counter,sleep
from threading import Thread
from contextlib import contextmanager
import json
import secrets
import socket

import httpx
import uvicorn
from ..api import create
from ..gateway import LIMITS,report_budget
from ..settings import Settings
from ..db import row
from ..streaming import sample
from .files import EVIDENCE


@contextmanager
def serve():
    ticket=secrets.token_hex(32)
    app=create(Settings.read(),benchmark_ticket=ticket)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1",0))
        address="http://127.0.0.1:"+str(sock.getsockname()[1])
        server=uvicorn.Server(uvicorn.Config(app,log_level="error",access_log=False))
        thread=Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            t=perf_counter()
            while not server.started:
                if not thread.is_alive() or perf_counter()-t>10:raise TimeoutError("startup")
                sleep(.04)
            with httpx.Client(base_url=address,trust_env=False,timeout=120,
                headers={"X-858":"desktop","X-Batch-Ticket":ticket}) as client:
                client.post("/api/session",json={"account":"demo"}).raise_for_status()
                yield client,app.state.engine
        finally:
            server.should_exit=True
            thread.join(12)


def measure(client,engine,model):
    start=perf_counter()
    pieces=[]
    stamps=[]
    receipt=None
    event=None
    with client.stream("POST","/api/platform/sample-stream/"+model) as response:
        response.raise_for_status()
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("event: "):event=line[7:]
            if not line.startswith("data: "):continue
            value=json.loads(line[6:])
            if event in ("delta","cache"):
                pieces.append(value)
                stamps.append(round((perf_counter()-start)*1000,2))
            if event=="failed":raise RuntimeError(value)
            if event=="receipt":receipt=value
    assert receipt and pieces and receipt["model"]==model
    with engine.connect() as c:
        saved=row(c,"SELECT output->>'text' AS answer,state FROM call_receipt WHERE id=:id",id=receipt["id"])
    assert saved["state"]=="completed" and saved["answer"]=="".join(pieces)
    if not receipt["cached"]:assert len(pieces)>1
    return dict(receipt=receipt,output=saved["answer"],matches_database=True,pieces=len(pieces),
                cited_page="9" in saved["answer"] or "九" in saved["answer"],arrivals_ms=stamps)


def main():
    target=EVIDENCE/"model-streams.json"
    results=json.loads(target.read_text(encoding="utf8")) if target.exists() else {}
    with serve() as (client,engine):
        for model in LIMITS:
            observation=measure(client,engine,model)
            print(model,observation["pieces"],"cached",observation["receipt"]["cached"],flush=True)
            old=results.get(model)
            if old and observation["receipt"]["cached"] and old["receipt"]["id"]==observation["receipt"]["id"]:
                assert observation["output"]==old["output"]
                continue
            results[model]=dict(input=sample(),**observation)
            target.write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(report_budget())


if __name__=="__main__":main()
