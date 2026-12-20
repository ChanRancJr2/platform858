"""P06.6 / GEN-CPU 1.0 / 2026-12-20. Real local Qwen, synthetic inputs only."""
from contextlib import contextmanager
from dataclasses import replace
import multiprocessing
import os
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import text

from app import gateway as gw, generation_gateway as local
from app.admissions_api import DraftAccess
from app.claims import claim
from app.call_ledger import Conflict, configure
from app.embedding_index import build, publish, brief_for
from app.generation import Input, MAX_TOKENS, PROFILE, prompt, validate
from app.local_process import CpuRunner
from app.metering import Cost
from app.retrieval import Insufficient, prepare
from app.snapshots import COOKIE
from call_lab import service, begin
from embedding_lab import sources
from vector_lab import vectors, database, register
from postgres_lab import migrated, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting, serve
from retrieval_lab import search, accepted_input
from test_w11 import cases, compare, observe


def _embedding_worker(pipe, path):
    from app.bge import Bge
    try:
        encoder = Bge(path)
        pipe.send("ready")
        while True:
            op, arg = pipe.recv()
            if op == "stop":
                break
            assert op in {"passages", "query"}
            pipe.send(encoder.passages(arg) if op == "passages" else encoder.query(arg))
    finally:
        pipe.close()


@contextmanager
def encoding_worker():
    """Unload Torch and its native dependencies before starting the CPU generator."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=_embedding_worker,
                       args=(child, Path(os.environ["APP858_BGE_HOME"]) / "model"))
    proc.start()
    child.close()

    def receive():
        if not parent.poll(100):
            raise TimeoutError("embedding worker")
        return parent.recv()

    class Remote:
        def passages(self, texts):
            parent.send(("passages", texts))
            return receive()

        def query(self, query):
            parent.send(("query", query))
            return receive()

    try:
        assert receive() == "ready"
        yield Remote()
        parent.send(("stop", None))
        proc.join(12)
        assert proc.exitcode == 0
    finally:
        parent.close()
        if proc.is_alive():
            proc.kill()
            proc.join()
        proc.close()


@pytest.fixture(scope="module")
def runner():
    start = monotonic()
    runtime = CpuRunner(Path(os.environ["APP858_QWEN_HOME"]))
    print("GEN-CPU", PROFILE, "verification ms", round(1000*(monotonic()-start)))
    return runtime


def test_real_w11(runner):
    launched = []
    results = {}

    def extract(items, query, k):
        approved = prepare(items, query, k)
        docs = {doc.chunk: doc.body for doc in items}
        evidence = Input(query.terms, query.channel, tuple(docs[key] for key in approved.basis))
        payload = prompt(evidence)
        result = runner.run(payload)
        launched.append(case)
        print("GEN-W11", case, len(payload), result.first_json_ms, result.elapsed_ms, result.peak_bytes)
        try:
            validate(evidence, result.raw)
        except Insufficient:
            pytest.fail("CPU response failed the evidence gate: " + case)
        return approved

    for case in cases():
        results[case] = {"reference": observe(case, 5), "cpu": observe(case, 5, extract)}
    assert set(launched) == {"K03", "K04", "K12", "H01"} and len(launched) == 4
    compare(cases(), results, ("reference", "cpu"))


def test_bge_to_cpu_to_candidate(vectors, service, sources, runner, sample, roles):
    job, docs, data, rows = sources
    src, = job.brief.sources
    with encoding_worker() as model:
        frozen, features = build(service, (src,), rows, docs.__getitem__, model)
        q = replace(job.brief.query, vector=(), terms="有几次老师集中解惑")
        with vectors.begin() as c:
            release = register(c, data, frozen)
            assert publish(c, release, (src,), rows, features) == frozen
            brief = brief_for(c, (src,), rows, release, frozen, q, model)
            c.execute(text("UPDATE p032_v1.version_ref SET digest=:hash WHERE id=:ceiling"),
                      dict(data, hash=brief.ceiling))
            assert claim(c, job.task, job.recovery, job.attempt, 1, admissions=True)
            configure(c, job.task.task, job.task.step, Cost(1,2048,MAX_TOKENS), Cost(1,2048,MAX_TOKENS))
    job = replace(job, brief=brief)
    req = local.prepare(service, job, docs.__getitem__, PROFILE)
    assert req.evidence.facts == ("限本期基础班", "含两节答疑")
    ticket = begin(service, req)
    report = local.execute(service, req, ticket, runner)
    print("GEN-CHAIN", len(req.payload), report)
    assert report.state == "verified"
    with pytest.raises(Conflict):
        local.execute(service, req, ticket, runner)
    assert gw.inspect_call(service, ticket.call)["usage"].actual is None
    output = req.draft.copy
    handoff = gw.stage(service, req, ticket, output)
    path = f"/api/v1/drafts/{ticket.retrieval}"
    with serve(drafts=DraftAccess(roles["lab_view"], job, output)) as client:
        client.headers.update({"Cookie": f"{COOKIE}={sample[2]}"})
        assert client.get(path).status_code == 404
        assert gw.acknowledge(service, req, ticket, output, handoff, uuid4())
        assert client.get(path).json()["copy"] == output
        with vectors.begin() as c:
            change(c, src.scope, data, 1, False)
        assert client.get(path).status_code == 404
    assert gw.recovery_plan(service, ticket.call)["charged"] == MAX_TOKENS
