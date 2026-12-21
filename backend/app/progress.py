"""Short, read-only refresh hints. An event id is never a replay grant."""
import asyncio
import json
from hashlib import sha256

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool


def mark(task, revision, state, *dependencies):
    # Reviews and suggestions can change without creating a new work revision.
    raw = json.dumps([str(task), revision, state, *dependencies], separators=(",", ":"), default=str)
    return {"task_id": str(task), "revision": revision, "cursor": sha256(raw.encode()).hexdigest()}


async def events(request, current, *, interval=1.0, limit=90):
    """Pull one current projection at a time. No DB session survives a yield or sleep."""
    previous = None
    for n in range(limit):
        if n:
            await asyncio.sleep(interval)
        if await request.is_disconnected():
            return
        try:
            view = await run_in_threadpool(current)
        except HTTPException as exc:
            if exc.status_code in (401, 403, 404):
                yield "event: access.lost\ndata: {}\n\n"
            else:
                yield "event: task.unavailable\ndata: {}\n\n"
            return
        cursor = view["cursor"]
        if cursor != previous:
            name = "ready" if previous is None else "changed"
            previous = cursor
            yield f"id: {cursor}\nevent: task.{name}\ndata: {json.dumps(view, separators=(',', ':'))}\n\n"
        elif n % 10 == 0:
            yield "event: task.alive\ndata: {}\n\n"
