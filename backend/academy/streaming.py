"""The benchmark CLI can mount a fixed-input SSE adapter on an ephemeral loopback server."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
from fastapi import Depends,HTTPException,Request
from fastapi.responses import StreamingResponse
from . import access,gateway
from .fixtures import COURSE

def sample():
    return [dict(role="system",content="你是助教，仅按讲义给出一条中文复习提示，包含页码，最多 60 字。"),
            dict(role="user",content=COURSE["shift"][1]+"\n来源为"+COURSE["shift"][2])]


def mount_verified_batch(app,ticket):
    if os.environ.get("ACADEMY_CLOUD_BATCH")!=gateway.TRIAL or len(ticket)<32:
        raise gateway.Blocked("cloud_disabled")

    @app.post("/api/platform/sample-stream/{model}",include_in_schema=False)
    async def stream(model:str,request:Request,user=Depends(access.current)):
        user.require("platform","admin")
        if not hmac.compare_digest(request.headers.get("x-batch-ticket",""),ticket):
            raise HTTPException(403)
        if model not in gateway.LIMITS or request.query_params or await request.body():
            raise HTTPException(422,"仅可运行固定的小样本")
        events=asyncio.Queue()
        loop=asyncio.get_running_loop()
        def send(event,data):
            loop.call_soon_threadsafe(events.put_nowait,(event,data))
        def invoke():
            try:
                result=gateway.call(app.state.engine,module="platform",operation="stream-summary",model=model,
                         version="sse-v1",task=gateway.TRIAL+"/sse",messages=sample(),
                         max_tokens=180,emit=lambda x:send("delta",x))
                if result["cached"]:send("cache",result["text"])
                send("receipt",dict(id=result["id"],usage=result["usage"],cached=result["cached"],
                         model=model,upstream_events=result["events"]))
            except Exception as exc:
                send("failed",type(exc).__name__)

        async def relay():
            worker=asyncio.create_task(asyncio.to_thread(invoke))
            index=0
            try:
                while True:
                    event,payload=await events.get()
                    index+=1
                    encoded=json.dumps(payload,ensure_ascii=False,separators=(",",":"))
                    yield f"id: {index}\nevent: {event}\ndata: {encoded}\n\n"
                    if event in ("receipt","failed"):break
            finally:
                # The provider request keeps its durable receipt even if the browser disconnects.
                await asyncio.shield(worker)
        return StreamingResponse(relay(),media_type="text/event-stream",
                headers={"X-Accel-Buffering":"no","Cache-Control":"no-store"})
