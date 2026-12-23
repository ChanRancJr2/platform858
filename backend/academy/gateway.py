"""Streaming model gateway. Cloud is opt-in and restricted to the synthetic benchmark."""
from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import re
import sqlite3
from time import perf_counter
from uuid import UUID, uuid4
from typing import Callable

import httpx
from sqlalchemy import text
from psycopg.types.json import Jsonb

from . import vault
from .db import row, audit
from .settings import LOCAL


@dataclass(frozen=True)
class Tariff:
    count: int
    output: int
    input_rate: int  # nano-yuan per token, peak list price
    output_rate: int

    def cost(self, source, result):
        return (source*self.input_rate+result*self.output_rate+999)//1000  # round up, micro-yuan


QWEN="qwen-flash"
DEEPSEEK="deepseek-v4.1-flash-1214"
LIMITS={QWEN:Tariff(240,1536,150,1500),DEEPSEEK:Tariff(12,1024,2000,8000)}
INPUT_BOUND=8192
TOTAL=1_200_000  # micro-yuan
TRIAL="course858-synthetic-v1"
BUDGET=LOCAL/"model-usage"/"run-01.sqlite"
ALLOWED={"content","admissions","data","platform","assessment","tutor"}


class Blocked(RuntimeError):
    pass


def packet_digest(packet) -> str:
    return sha256(json.dumps(packet,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest()


def ledger(path: Path):
    path.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(path,timeout=8)
    c.execute("""CREATE TABLE IF NOT EXISTS reservations(
        ref TEXT PRIMARY KEY, model TEXT NOT NULL, packet TEXT NOT NULL,
        held INTEGER NOT NULL, spent INTEGER, state TEXT NOT NULL, sent TEXT DEFAULT CURRENT_TIMESTAMP)""")
    return c


def reserve(path: Path, ref: str, model: str, packet: dict):
    if model not in LIMITS: raise Blocked("model_not_approved")
    rule=LIMITS[model]
    # The request must fit even under the conservative byte-token bound.
    packed=json.dumps(packet,ensure_ascii=False).encode()
    if len(packed)+512>INPUT_BOUND: raise Blocked("input_budget")
    if packet.get("model")!=model or not 0<packet.get("max_tokens",0)<=rule.output:
        raise Blocked("output_budget")
    if re.search(rb"sk-[\w.-]{10,}|[\w.-]+@[\w.-]+\.\w+|(?<!\d)1[3-9]\d{9}(?!\d)",packed):
        raise Blocked("sensitive_input")
    held=rule.cost(INPUT_BOUND,packet["max_tokens"])
    with closing(ledger(path)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        n,total=c.execute("SELECT count(*) FILTER (WHERE model=?),coalesce(sum(held),0) FROM reservations",
                          (model,)).fetchone()
        if n>=rule.count or total+held>TOTAL:
            raise Blocked("batch_budget")
        try:
            c.execute("INSERT INTO reservations(ref,model,packet,held,state) VALUES(?,?,?,?,'reserved')",
                      (ref,model,packet_digest(packet),held))
        except sqlite3.IntegrityError:
            raise Blocked("duplicate_call") from None


def settle(path: Path, ref: str, state: str, cost: int|None):
    with closing(ledger(path)) as c,c:
        c.execute("UPDATE reservations SET state=?,spent=? WHERE ref=? AND state='reserved'",(state,cost,ref))


def report_budget(path: Path=BUDGET):
    if not path.exists(): return []
    with closing(ledger(path)) as c:
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute("""SELECT model,state,count(*) calls,sum(held) reserved_micro_yuan,
                         sum(spent) estimated_micro_yuan FROM reservations GROUP BY model,state""")]


def parse_stream(lines, emit: Callable[[str],None]|None=None):
    words=[]
    functions={}
    usage={}
    reference=None
    done=False
    finish=None
    events=0
    for raw in lines:
        if not raw.startswith("data:"): continue
        data=raw[5:].strip()
        if data=="[DONE]":
            done=True
            break
        item=json.loads(data)
        if item.get("error"): raise Blocked("provider_stream_error")
        events+=1
        reference=reference or item.get("id")
        usage=item.get("usage") or usage
        for choice in item.get("choices",[]):
            finish=choice.get("finish_reason") or finish
            delta=choice.get("delta") or {}
            content=delta.get("content")
            if content:
                words.append(content)
                if emit: emit(content)
            for call in delta.get("tool_calls") or []:
                tool=functions.setdefault(call.get("index",0),{"id":"","name":"","arguments":""})
                f=call.get("function") or {}
                tool["id"]=call.get("id") or tool["id"]
                tool["name"]+=f.get("name") or ""
                tool["arguments"]+=f.get("arguments") or ""
    if not done or not (words or functions) or not {"prompt_tokens","completion_tokens"}<=usage.keys():
        raise Blocked("incomplete_stream")
    return dict(text="".join(words),tools=list(functions.values()),usage=usage,provider_ref=reference,
                finish=finish,events=events)


def call(engine, *, module:str, task:str, operation:str, messages:list[dict], model=QWEN,
         version="v1", tools=None, max_tokens=680, emit=None, actor="demo", json_output=False):
    """Called from the local operator's benchmark, never directly from chat or attachment text."""
    if os.getenv("ACADEMY_CLOUD_BATCH")!=TRIAL or module not in ALLOWED or model not in LIMITS:
        raise Blocked("cloud_disabled")
    if not task.startswith(TRIAL+"/"):
        raise Blocked("unapproved_dataset")
    payload={"model":model,"messages":messages,"max_tokens":max_tokens,"stream":True,
             "stream_options":{"include_usage":True},"enable_thinking":False}
    if model==QWEN: payload["temperature"]=0.1
    if tools: payload.update(tools=tools,tool_choice="auto")
    if json_output: payload["response_format"]={"type":"json_object"}
    digest=packet_digest(payload)
    uid=uuid4()
    with engine.begin() as c:
        args=dict(m=module,a=actor,t=task,op=operation,model=model,v=version,d=digest,uid=uid)
        claim=row(c,"""INSERT INTO call_receipt(id,module,actor,task_ref,operation,model,prompt_version,
              input_digest,state) VALUES (:uid,:m,:a,:t,:op,:model,:v,:d,'reserved')
              ON CONFLICT DO NOTHING RETURNING id""",**args)
        if not claim:
            existing=row(c,"""SELECT id,state,output FROM call_receipt WHERE module=:m AND actor=:a
                AND task_ref=:t AND operation=:op AND model=:model AND prompt_version=:v AND input_digest=:d""",**args)
            if existing and existing["state"]=="completed":
                return dict(existing["output"],id=str(existing["id"]),cached=True)
            raise Blocked("check_original_receipt")
    started=perf_counter()
    state="denied"
    error=None
    cost=inp=out=None
    response={}
    sent=False
    reserved=False
    try:
        url,key=vault.endpoint()
        reserve(BUDGET,str(uid),model,payload)
        reserved=True
        with engine.begin() as c:
            c.execute(text("UPDATE call_receipt SET state='running' WHERE id=:id"),{"id":uid})
        with httpx.Client(timeout=httpx.Timeout(90,connect=12),trust_env=False,follow_redirects=False) as client:
            sent=True
            with client.stream("POST",url,headers={"Authorization":"Bearer "+key},json=payload) as r:
                if r.status_code!=200:
                    code=""
                    try:
                        body=json.loads(r.read())
                        code=str(body.get("error",{}).get("code",""))
                        if not re.fullmatch("[a-zA-Z0-9_.-]{1,64}",code): code=""
                    except (ValueError,TypeError,AttributeError): pass
                    error=f"http_{r.status_code}_{code}"
                    state="failed" if 400<=r.status_code<500 else "unknown"
                else:
                    response=parse_stream(r.iter_lines(),emit=emit)
                    inp=int(response["usage"]["prompt_tokens"])
                    out=int(response["usage"]["completion_tokens"])
                    cost=LIMITS[model].cost(inp,out)
                    state="completed" if response["finish"] in ("stop","tool_calls") else "failed"
                    if state!="completed": error="truncated_or_filtered"
    except Exception as exc:
        state="unknown" if sent else "denied"
        error=str(exc) if isinstance(exc,Blocked) else type(exc).__name__
    elapsed=round(1000*(perf_counter()-started))
    if reserved: settle(BUDGET,str(uid),state,cost)
    with engine.begin() as c:
        c.execute(text("""UPDATE call_receipt SET state=:s,duration_ms=:ms,tokens_in=:i,tokens_out=:o,
                     cost_micro_yuan=:cost,provider_ref=:ref,failure=:err,output=:out WHERE id=:uid"""),
                  dict(s=state,ms=elapsed,i=inp,o=out,cost=cost,ref=response.get("provider_ref"),
                       err=error,out=Jsonb(response),uid=uid))
        audit(c,actor,module,"llm."+state,str(uid),model=model,ms=elapsed)
    if state!="completed":
        raise Blocked(f"{state}:{error}:{uid}")
    return dict(response,id=str(uid),cached=False)
