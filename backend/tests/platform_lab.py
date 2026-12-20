"""Offline by default. Exact search, 0007, authenticated draft read and revocation."""
from contextlib import nullcontext
from dataclasses import replace
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from app import gateway as gw, vector_search as pg
from app.admissions import inventory, publish_index
from app.admissions_api import DraftAccess
from app.call_ledger import Conflict, configure
from app.claims import claim
from app.cloud_contracts import EMBED, CHAT, DIM, _vectors
from app.metering import Cost
from app.platform_run import CASES, Request, LIMIT, facts, execute
from app.retrieval import Query, Insufficient
from app.snapshots import COOKIE
from call_lab import begin, service
from vector_lab import vectors, database, register
from postgres_lab import migrated, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting, serve
from retrieval_lab import search, seed_input


def simulated(case, model, gate, action=None):
    with gate():
        if model == EMBED:
            return {"data": [{"index": i, "embedding": [1., float(i)] + [0.] * (DIM - 2)}
                             for i in range(3)]}
        return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant",
                "content": json.dumps({"facts": facts(case)})}}], "usage": {"completion_tokens": 40}}


def prepare(vectors, service, file, sample, case, send):
    # Fixed constants only, before the creation of the temporary business records.
    spec = CASES[case]
    query, *coords = _vectors(send(case, EMBED, nullcontext)["data"])
    pair = [(body, v) for (_, body), v in zip(spec.evidence, coords, strict=True)]
    job, docs, d = seed_input(vectors, file, sample, pair=pair)
    labels = {doc.chunk: label for (label, _), doc in zip(spec.evidence, docs.values(), strict=True)}
    ids = {label: chunk for chunk, label in labels.items()}
    *conditions, target = [ids[label] for label in spec.required]
    q = Query(spec.question, query, target, tuple(conditions), spec.channel)
    encoder = ("sim" if send is simulated else "cn-beijing") + f":{EMBED}:{DIM}:v1"
    with vectors.begin() as c:
        members = inventory(c, job.brief.sources[0])
        pin = pg.pin(members, docs, encoder, DIM)
        release = register(c, d, pin)
        assert publish_index(c, release, job.brief.sources, docs, encoder, DIM) == pin
        brief = replace(job.brief, release=release, query=q, gateway=True, index=pin)
        c.execute(text("UPDATE p032_v1.version_ref SET digest=:hash WHERE id=:ceiling"),
                  dict(d, hash=brief.ceiling))
        assert claim(c, job.task, job.recovery, job.attempt, 1, admissions=True)
        configure(c, job.task.task, job.task.step, Cost(1, 4096, LIMIT), Cost(1, 4096, LIMIT))
    req = Request(**vars(gw.prepare(service, replace(job, brief=brief), docs.__getitem__,
                                   mode="final", limit=LIMIT)), case=case)
    assert tuple(labels[k] for k in req.draft.basis) == spec.required
    lanes = {key: [labels[k] for k, _ in lane] for key, lane in vars(req.draft.ranks).items()}
    return req, begin(service, req), lanes


def run_case(vectors, service, file, sample, roles, case, send):
    req, ticket, lanes = prepare(vectors, service, file, sample, case, send)
    out = execute(service, req, ticket, send)
    with pytest.raises(Conflict):
        execute(service, req, ticket, send)
    assert gw.inspect_call(service, ticket.call)["usage"].state == "settled"
    handoff = gw.stage(service, req, ticket, out)
    url = f"/api/v1/drafts/{ticket.retrieval}"
    with serve(drafts=DraftAccess(roles["lab_view"], req.job, out)) as client:
        client.headers.update({"Cookie": f"{COOKIE}={sample[2]}"})
        assert client.get(url).status_code == 404
        receipt = uuid4()
        assert gw.acknowledge(service, req, ticket, out, handoff, receipt)
        assert not gw.acknowledge(service, req, ticket, out, handoff, receipt)
        assert client.get(url).json()["copy"] == out
        with vectors.begin() as c:
            change(c, file[0], file[1], 1, False)
        assert client.get(url).status_code == 404
    print(case, lanes, "basis", CASES[case].required, "404/200/404")
    return dict(case=case, ranks=lanes, refs=CASES[case].required, copy=out,
                read=[404, 200, 404], action=str(ticket.call))


@pytest.mark.parametrize("case", CASES)
def test_platform(vectors, service, file, sample, roles, case):
    run_case(vectors, service, file, sample, roles, case, simulated)


@pytest.mark.parametrize("fault", ["timeout", "claim", "revoked", "late"])
def test_closed(vectors, service, file, sample, fault):
    req, ticket, _ = prepare(vectors, service, file, sample, "K04", simulated)
    sent = []

    def revoke():
        with vectors.begin() as c:
            change(c, file[0], file[1], 1, False)

    def broken(case, model, gate, action):
        if fault == "revoked":
            revoke()
        with gate():
            sent.append(action)
        if fault == "timeout":
            raise TimeoutError
        data = simulated(case, model, nullcontext)
        if fault == "late":
            revoke()
        else:
            data["choices"][0]["message"]["content"] = json.dumps({"facts": facts(case)[1:]})
        return data

    if fault == "late":
        execute(service, req, ticket, broken)
    else:
        with pytest.raises(TimeoutError if fault == "timeout" else Insufficient):
            execute(service, req, ticket, broken)
    with pytest.raises((Insufficient, Conflict)):
        gw.stage(service, req, ticket, req.draft.copy)
    with pytest.raises((Insufficient, Conflict)):
        execute(service, req, ticket, broken)
    snapshot = gw.inspect_call(service, ticket.call)
    assert len(sent) == (0 if fault == "revoked" else 1) and not snapshot["handoff"]
    if fault == "timeout":
        assert snapshot["state"] == "unknown" and snapshot["usage"].charged == LIMIT
