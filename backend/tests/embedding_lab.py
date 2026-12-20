"""BGE-SIM 1.0, 2026-12-20. Synthetic admissions and math, W11-SIM 1.0 as separate controls."""
from contextlib import contextmanager
from dataclasses import asdict, replace
import os
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app import bge, gateway as gw, vector_search as pg
from app.admissions import inventory
from app.admissions_api import DraftAccess
from app.claims import claim
from app.embedding_index import brief_for, build, publish
from app.retrieval import Document, Query, Insufficient, assemble, check_draft, rank
from app.snapshots import COOKIE
from call_lab import service, setup, begin
from vector_lab import vectors, database, register, register_case
from postgres_lab import migrated, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting, serve
from retrieval_lab import search, accepted_input
from test_w11 import cases, compare, observe


@pytest.fixture(scope="module")
def model():
    home = Path(os.environ["APP858_BGE_HOME"])
    start = perf_counter()
    encoder = bge.Bge(home / "model")
    print("encoder", bge.ENCODER, "load ms", round(1000*(perf_counter()-start)))
    yield encoder
    import subprocess
    peak = subprocess.check_output([
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
        f"(Get-Process -Id {os.getpid()}).PeakWorkingSet64"
    ])
    print("pytest peak working set MiB", round(int(peak)/1048576, 1))


def test_encoder_contract_and_latency(model):
    phrase = "有几次老师集中解惑"
    q = model.query(phrase)
    assert q != model.passages([phrase])[0]
    assert q == model.passages([bge.PREFIX+phrase])[0]
    times = []
    for _ in range(20):
        start = perf_counter()
        assert model.query(phrase) == q
        times.append(1000*(perf_counter()-start))
    print("query ms n=20 median/p95", round(median(times), 2), round(sorted(times)[18], 2))
    assert len(model.passages(["答"*510])[0]) == 512
    for texts in ([], [" "], ["答"*511], ["题"]*9):
        with pytest.raises(Insufficient):
            model.passages(texts)
    with pytest.raises(Insufficient):
        model.query("答"*510)


def new_index(db, scope, permit, data, items, model):
    raw = [replace(doc, vector=()) for doc in items]
    ids, docs, src, members = register_case(db, scope, permit, data, raw)
    frozen, features = build(db, (src,), members, docs.__getitem__, model)
    with db.begin() as c:
        release = register(c, data, frozen)
        assert publish(c, release, (src,), members, features) == frozen
    reverse = {v: k for k, v in ids.items()}

    def search_case(q, k):
        local = replace(q, vector=(), target=ids.get(q.target, q.target),
                        conditions=tuple(ids.get(key, key) for key in q.conditions))
        with db.begin() as c:
            brief = brief_for(c, (src,), members, release, frozen, local, model)
        scores, candidate = pg.compare_ties(db, brief, members, k)
        reference = rank(tuple(features.values()), brief.query, k)
        assert scores.lexical == reference.lexical and scores.fused == reference.fused
        assert dict(scores.cosine) == pytest.approx(dict(reference.cosine), abs=1e-6)
        def remap(ranking):
            return type(ranking)(*(tuple((reverse[key], score) for key, score in lane)
                                   for lane in (ranking.lexical, ranking.cosine, ranking.fused)))

        assert dict(candidate.fused) == dict(scores.fused)
        return remap(scores), remap(candidate)
    return search_case


def lanes(scores):
    return [[key.int for key, _ in lane] for lane in (scores.lexical, scores.cosine, scores.fused)]


def test_paired_w11(vectors, file, model):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    ids = cases()
    results = {}
    changed = {}

    def baseline(items, q, k):
        scores = rank(items, q, k)
        changed[name] = [lanes(scores)]
        return assemble(items, q, scores)

    def real(items, q, k):
        scores, candidate = new_index(vectors, scope, permit, data, items, model)(q, k)
        changed[name].extend((lanes(scores), lanes(candidate)))
        if name == "K03":
            assert candidate.fused[0][0] == q.target
        if name == "K05":
            with pytest.raises(Insufficient):
                assemble(items, q, candidate)
        else:
            raw = assemble(items, q, scores)
            assert replace(assemble(items, q, candidate), ranks=scores) == raw
        return assemble(items, q, scores)

    def measure(name, draft, target):
        print("unmodified", name, [(key.int, score) for key, score in draft.ranks.fused])
        assert target in dict(draft.ranks.fused)
        if name == "K03":
            assert lanes(draft.ranks)[2] == [1, 3]
            assert draft.ranks.fused[0][1] == draft.ranks.fused[1][1]
        if name == "K04":
            assert lanes(draft.ranks)[2] == [2, 1]

    for name in ids:
        results[name] = {"fixture": observe(name, 5, baseline),
                         "bge": observe(name, 5, real, rank_probe=measure)}
        print(name, results[name], changed.get(name, "control"))
    assert set(changed) == {"K03", "K04", "K05", "K12", "H01"}
    compare(ids, results, ("fixture", "bge"))


def test_condition_outside_real_top_five(vectors, file, model):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    texts = ("仅限等宽", "卷积呈三角形", "三角形面积", "三角函数", "三角形边长", "三角形高")
    items = tuple(Document(UUID(int=i), body, ()) for i, body in enumerate(texts, 1))
    q = Query("三角", (), items[1].chunk, (items[0].chunk,), "DY")
    for ranked in new_index(vectors, scope, permit, data, items, model)(q, 5):
        assert 1 not in lanes(ranked)[2] and 2 in lanes(ranked)[2]
        draft = assemble(items, q, ranked)
        assert draft.ranks == ranked and draft.basis == (*q.conditions, q.target)
        with pytest.raises(Insufficient):
            assemble(items[1:], q, ranked)
    print("K04-extra", lanes(ranked), "basis [1, 2]")


def test_retrieval_ablation(vectors, file, model):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    corpus = ("含两节答疑", "限本期基础班", "有三次集中模考", "报名截止时间为周五",
              "宽2和3，完全重叠平顶[2,3]", "宽1和3，完全重叠平顶[1,3]",
              "仅限等宽", "卷积呈三角形", "函数右移写成f(x-4)", "函数左移写成f(x+4)",
              "课程录像可反复观看", "学费分两次缴纳")
    items = tuple(Document(UUID(int=i), body, ()) for i, body in enumerate(corpus, 1))
    search_case = new_index(vectors, scope, permit, data, items, model)
    # One pre-approved target per answerable prompt. 0 means no approved evidence.
    trials = (("S1", "有几次老师集中解惑", 1, (2,)), ("S2", "能回放吗", 11, ()),
              ("L1", "答疑", 1, (2,)), ("M1", "宽2和3平顶", 5, ()),
              ("M2", "f(x+4)", 10, ()), ("M3", "f(x-4)", 9, ()),
              ("C1", "三角形卷积", 8, (7,)), ("N1", "是否保证提分30", 0, ()),
              ("N2", "住宿费能退吗", 0, ()), ("C2", "三角形卷积", 8, (99,)))
    positions = []
    for name, prompt, target, conditions in trials:
        q = Query(prompt, (), UUID(int=target), tuple(UUID(int=x) for x in conditions), "DY")
        scores, candidate = search_case(q, 5)
        top = lanes(scores)
        blocked = not target or 99 in conditions or target not in top[2]
        print(name, top, lanes(candidate)[2], "block" if blocked else "draft", round(scores.cosine[0][1], 4))
        if target and 99 not in conditions:
            positions.append([lane.index(target)+1 if target in lane else 0
                              for lane in [*top, lanes(candidate)[2]]])
        if name in {"M2", "M3"}:
            assert candidate.fused[0][0] == q.target
        if blocked:
            with pytest.raises(Insufficient):
                assemble(items, q, candidate)
            with pytest.raises(Insufficient):
                assemble(items, q, scores)
        else:
            draft = assemble(items, q, scores)
            assert draft.basis == (*q.conditions, q.target)
            assert not check_draft(draft, draft.copy, (UUID(int=77),))
        if name == "L1":
            assert all(lane[0] == 1 for lane in top)
        if name == "S1":
            assert 1 not in top[0] and 1 in top[1]
    totals = [(lane.count(1), len(lane)-lane.count(0)) for lane in zip(*positions, strict=True)]
    print("top1/top5", totals, "out of", len(positions))
    assert totals == [(4, 5), (6, 7), (5, 7), (6, 7)]


@pytest.fixture
def sources(vectors, accepted_input):
    job, original, d = accepted_input
    docs = {ref: replace(doc, vector=()) for ref, doc in original.items()}
    with vectors.begin() as c:
        c.execute(text("UPDATE p032_v1.version_ref SET digest=:hash WHERE id=:ref"),
                  [dict(ref=ref, hash=pg.digest(asdict(doc))) for ref, doc in docs.items()])
        members = inventory(c, job.brief.sources[0])
    return job, docs, d, members


def test_live_gateway_and_revocation(vectors, service, sources, roles, sample, model):
    job, docs, d, members = sources
    src, = job.brief.sources
    start = perf_counter()
    frozen, features = build(service, (src,), members, docs.__getitem__, model)
    print("101 source rows with checks ms", round(1000*(perf_counter()-start)))
    assert len(features) == 101 and d["old_body"] not in features
    q = replace(job.brief.query, vector=(), terms="有几次老师集中解惑")
    with vectors.begin() as c:
        release = register(c, d, frozen)
        assert publish(c, release, (src,), members, features) == frozen
        brief = brief_for(c, (src,), members, release, frozen, q, model)
        c.execute(text("UPDATE p032_v1.version_ref SET digest=:hash WHERE id=:ceiling"),
                  dict(d, hash=brief.ceiling))
        assert claim(c, job.task, job.recovery, job.attempt, 1, admissions=True)
    job = replace(job, brief=brief)
    req = setup(vectors, service, (job, docs, d, members))
    assert not req.draft.ranks.lexical and q.target in dict(req.draft.ranks.cosine)
    assert [body for _, body in req.items] == ["限本期基础班", "含两节答疑"]
    ticket = begin(service, req)
    out = gw.execute_fixture(service, req, ticket)
    handoff = gw.stage(service, req, ticket, out)
    assert gw.acknowledge(service, req, ticket, out, handoff, uuid4())
    with serve(drafts=DraftAccess(roles["lab_view"], job, out)) as client:
        client.headers.update({"Cookie": f"{COOKIE}={sample[2]}"})
        path = f"/api/v1/drafts/{ticket.retrieval}"
        assert client.get(path).json()["copy"] == out
        for rev in (1, 2):
            with vectors.begin() as c:
                change(c, src.scope, d, rev, rev == 2)
            assert client.get(path).status_code == 404


@pytest.mark.parametrize("fault", ["revoked", "regranted", "old", "parser", "purpose",
                                    "inventory", "body", "nan", "short"])
def test_deny_before_encoding_or_publishing(vectors, sources, fault):
    job, docs, d, members = sources
    src, = job.brief.sources
    spy = Mock()
    read = Mock(side_effect=docs.__getitem__)
    if fault in ("revoked", "regranted"):
        with vectors.begin() as c:
            change(c, src.scope, d, 1, False)
            if fault == "regranted":
                change(c, src.scope, d, 2)
    elif fault == "old":
        src = replace(src, scope=replace(src.scope, version=d["old_version"]))
    elif fault == "parser":
        src = replace(src, parser=d["alt"])
    elif fault == "purpose":
        src = replace(src, scope=replace(src.scope, purpose="teaching"))
    elif fault == "inventory":
        members = members[1:]
    elif fault == "body":
        docs[d["body"]] = replace(docs[d["body"]], body="旧版含五节答疑")
    else:
        spy.passages.return_value = [(float("nan"),)*512]*8 if fault == "nan" else []
    with pytest.raises(Insufficient):
        build(vectors, (src,), members, read, spy)
    if fault not in {"nan", "short"}:
        spy.passages.assert_not_called()
        if fault != "body":
            read.assert_not_called()
    with vectors.begin() as c:
        assert not c.scalar(text("SELECT count(*) FROM p032_v1.member_feature WHERE chunk_id=:chunk"), d)


def test_revoke_between_batches(vectors, sources, model):
    job, docs, d, members = sources
    src, = job.brief.sources
    seen = []

    class RevokeBetween:
        @contextmanager
        def begin(self):
            with vectors.begin() as c:
                yield c
            with vectors.begin() as c:
                change(c, src.scope, d, 1, False)

    def read(ref):
        seen.append(ref)
        return docs[ref]

    with pytest.raises(Insufficient):
        build(RevokeBetween(), (src,), members, read, model)
    assert seen == [row[3] for row in members[:bge.BATCH]]


def test_release_rebuild_and_recovery(vectors, sources, model):
    job, docs, d, members = sources
    sources = job.brief.sources
    frozen, features = build(vectors, sources, members, docs.__getitem__, model)
    q = replace(job.brief.query, vector=())
    with vectors.begin() as c:
        original = register(c, d, frozen)
        publish(c, original, sources, members, features)
        brief = brief_for(c, sources, members, original, frozen, q, model)
        with pytest.raises(Insufficient):
            brief_for(c, sources, members, original, frozen, job.brief.query, model)
    expected = pg.rank(vectors, brief, members)
    with vectors.begin() as c:
        c.execute(text("""
            UPDATE p032_v1.member_feature SET embedding=embedding OPERATOR(public.-) embedding OPERATOR(public.-) embedding
            WHERE release_id=:release AND chunk_id=:chunk
        """), dict(d, release=original))
    with pytest.raises(Insufficient):
        pg.rank(vectors, brief, members)
    rebuilt, fresh = build(vectors, sources, members, docs.__getitem__, model)
    assert rebuilt == frozen
    with vectors.begin() as c:
        release = register(c, d, rebuilt)
        assert publish(c, release, sources, members, fresh) == rebuilt
        recovered = brief_for(c, sources, members, release, rebuilt, q, model)
    assert recovered.ceiling != brief.ceiling
    assert pg.rank(vectors, recovered, members) == expected
    with pytest.raises(Insufficient):
        pg.rank(vectors, brief, members)
    with vectors.begin() as c:
        change(c, sources[0].scope, d, 1, False)
    with pytest.raises(Insufficient), vectors.begin() as c:
        publish(c, register(c, d, rebuilt), sources, members, fresh)
