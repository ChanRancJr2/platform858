"""Explicit operator-only run, bound to the three immutable synthetic cases."""
from http.client import HTTPSConnection
import json
from pathlib import Path
import re
from time import monotonic
from uuid import uuid4

from . import cloud_vault
from .cloud_contracts import CHAT, EMBED, _vectors
from .cloud_probe import LIMIT, _host, _record
from .platform_run import CASES, encode, extract, unique
from .retrieval import Insufficient
from .vector_search import digest

ROOT = Path(__file__).resolve().parents[2] / ".local" / "p0610"


def validate(case, model, body):
    rid = body["id"]
    usage = body["usage"]
    total = usage["total_tokens"]
    if (body.get("model") != model or "error" in body or type(rid) is not str
            or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", rid) or rid.startswith("sk-")
            or type(total) is not int or total < 1):
        raise Insufficient
    if model == EMBED:
        _vectors(body["data"])
    elif model == CHAT:
        if extract(case, body) > total:
            raise Insufficient
    else:
        raise Insufficient
    return total


class Batch:
    """Exclusive directory is the durable run lock. Never unlink it on error."""
    def __init__(self, *, free_only_confirmed=False):
        if free_only_confirmed is not True:
            raise PermissionError("explicit free-only confirmation required")
        ROOT.mkdir(parents=True, exist_ok=False)
        self.pending = [(case, model) for case in CASES for model in (EMBED, CHAT)]
        self.ids = set()

    def __call__(self, case, model, gate, action=None):
        if not self.pending or self.pending[0] != (case, model):
            raise PermissionError("out of order")
        path, payload = encode(case, model)
        state = dict(case=case, model=model, action=str(action or uuid4()),
                     input=digest(payload.decode()), status="unknown")
        with (ROOT / f"{case}-{model}.jsonl").open("x", encoding="utf8") as stream:
            self.pending = self.pending[1:]
            _record(stream, state)
            start = monotonic()
            try:
                data = self._post(path, payload, gate, state)
                state["check"] = "identity"
                if data["id"] in self.ids:
                    raise Insufficient
                self.ids.add(data["id"])
                state["check"] = "contract"
                state.update(tokens=validate(case, model, data), status="verified",
                             request_id=data["id"], result=digest(data), check="ok")
            except Exception:
                self.pending = []
                failed = True
            else:
                failed = False
            state["ms"] = round((monotonic() - start) * 1000)
            _record(stream, state)
        if failed:
            raise OSError("stopped, check original action") from None
        return data

    @staticmethod
    def _post(path, payload, gate, state):
        __tracebackhide__ = True
        state["check"] = "vault"
        workspace, key = cloud_vault.load()
        conn = HTTPSConnection(_host(workspace), timeout=30)
        try:
            state["check"] = "connect"
            conn.connect()
            state["check"] = "send"
            with gate():
                conn.request("POST", path, body=payload, headers={
                    "Authorization": "Bearer " + key, "Content-Type": "application/json",
                    "Accept-Encoding": "identity",
                })
            response = conn.getresponse()
            state["http"] = response.status
            if response.status != 200:
                if response.status in (400, 401, 403, 404, 429):
                    state["status"] = "blocked"
                raise Insufficient
            state["check"] = "decode"
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise Insufficient
            body = json.loads(raw, object_pairs_hook=unique)
            if key in body["id"]:
                raise Insufficient
            return body
        finally:
            conn.close()
