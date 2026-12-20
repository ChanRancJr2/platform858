"""GEN-SIM 1.0, 2026-12-20. Local child process, synthetic evidence, 0007 only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import sys
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import text

from app import gateway as gw, generation_gateway as local
from app.call_ledger import Conflict, configure
from app.generation import CONTROL, PROFILE, MAX_TOKENS
from app.local_process import _one_process, ProcessFault
from app.metering import Cost
from app.retrieval import Insufficient
from call_lab import begin, service
from vector_lab import vectors, database, indexed
from postgres_lab import migrated, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting
from retrieval_lab import search, accepted_input

pytestmark = pytest.mark.parametrize("indexed", [True], indirect=True)


class Sim:
    profile = CONTROL

    def __init__(self, mode="valid"):
        self.mode = mode
        self.launched = Event()
        self.calls = 0

    def check(self):
        if self.mode == "low":
            raise ProcessFault("memory_low")

    def run(self, payload, gate):
        self.calls += 1

        @contextmanager
        def observed():
            with gate():
                yield
            self.launched.set()

        return _one_process([sys.executable, "-I", "-X", "utf8",
                             str(Path(__file__).with_name("generation_child.py")), self.mode],
                            payload, .25 if self.mode == "timeout" else 12, observed)


def prepare(vectors, service, indexed, profile=CONTROL, cap=2048):
    job, docs, _, _ = indexed
    with vectors.begin() as c:
        configure(c, job.task.task, job.task.step, Cost(2,4096,500), Cost(1,cap,MAX_TOKENS))
    return local.prepare(service, job, docs.__getitem__, profile)


def test_extraction_exactly_once(vectors, service, indexed):
    req = prepare(vectors, service, indexed)
    ticket = begin(service, req)
    with pytest.raises(Conflict):
        gw.execute_fixture(service, req, ticket)
    with pytest.raises(Conflict):
        gw.reserve(service, replace(req, profile=PROFILE), uuid4())
    with pytest.raises(Insufficient):
        gw.reserve(service, replace(req, limit=1), uuid4())
    with pytest.raises(ProcessFault):
        local.execute(service, req, ticket, Sim("low"))
    assert "started" not in gw.inspect_call(service, ticket.call)["events"]
    runner = Sim()
    report = local.execute(service, req, ticket, runner)
    assert report.state == "verified" and report.output_digest
    with pytest.raises(Conflict):
        local.execute(service, req, ticket, runner)
    assert runner.calls == 1
    assert gw.inspect_call(service, ticket.call)["usage"].actual is None
    j = gw.stage(service, req, ticket, req.draft.copy)
    assert gw.acknowledge(service, req, ticket, req.draft.copy, j, uuid4())
    assert gw.recovery_plan(service, ticket.call)["charged"] == MAX_TOKENS


@pytest.mark.parametrize("fault,reason", [
    ("timeout", "timeout"), ("partial", "transcript"), ("broken", "encoding"),
    ("missing", "transcript"), ("exit", "exit"), ("flood", "overflow"),
    ("omit", "rejected"), ("wrong", "rejected"), ("claim", "rejected"),
])
def test_fault_never_dispatched_twice(vectors, service, indexed, fault, reason):
    req = prepare(vectors, service, indexed)
    ticket = begin(service, req)
    runner = Sim(fault)
    report = local.execute(service, req, ticket, runner)
    assert report.state == reason
    snapshot = gw.inspect_call(service, ticket.call)
    assert snapshot["state"] == ("failed" if reason in ("exit", "rejected") else "unknown")
    assert not snapshot["handoff"] and snapshot["usage"].actual is None
    with pytest.raises((Insufficient, Conflict)):
        local.execute(service, req, ticket, runner)
    with pytest.raises((Insufficient, Conflict)):
        gw.stage(service, req, ticket, req.draft.copy)
    assert runner.calls == 1


def test_revoke_after_spawn(vectors, service, indexed):
    req = prepare(vectors, service, indexed)
    ticket = begin(service, req)
    runner = Sim("delay")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(local.execute, service, req, ticket, runner)
        assert runner.launched.wait(5)
        with vectors.begin() as c:
            change(c, req.job.brief.sources[0].scope, indexed[2], 1, False)
        assert gw.close_revoked(service, req.job)
        report = future.result(timeout=15)
    assert report.state == "verified"
    snap = gw.inspect_call(service, ticket.call)
    assert "completed" in snap["events"] and snap["state"] == "invalid"
    with pytest.raises(Insufficient):
        gw.stage(service, req, ticket, req.draft.copy)
    assert not gw.inspect_call(service, ticket.call)["handoff"]


def test_budget_counts_actual_prompt(vectors, service, indexed):
    req = prepare(vectors, service, indexed, cap=100)
    assert len(req.payload) > 100 and gw.reserve(service, req, uuid4()) is None
    with vectors.begin() as c:
        assert not c.scalar(text("SELECT count(*) FROM p032_v1.model_call WHERE step_id=:s"),
                            dict(s=req.job.task.step))
