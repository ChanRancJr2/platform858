"""LEX-SIM 1.0, 2026-12-20. Same approved rows, embeddings and k across six comparisons."""
from dataclasses import replace
from math import log
from unittest.mock import Mock
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import UUID

import pytest
from sqlalchemy import text

from app import lexical_index as lex, lexical_runtime, vector_search as pg
from app.embedding_index import brief_for, build, publish
from app.lexical import Policy
from app.retrieval import Document, Insufficient, Query, assemble, check_draft
from embedding_lab import CORPUS, TRIALS, model, lanes
from vector_lab import vectors, database, register, register_case
from postgres_lab import migrated, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting
from retrieval_lab import search
from test_w11 import cases, compare, observe

GOLD = json.loads(Path(__file__).with_name("lexical_expected.json").read_text("utf-8-sig"))
VARIANTS = ("char", "protected", "domain", "aliases", "library", "ties", "explicit")

# Separate, predeclared challenge set. Do not tune mappings against its labels.
CHALLENGE = (
    "模考后统一讲评试卷", "周末安排在线答疑", "周末集中模拟考试", "错过直播可看录像",
    "录像设备由教室提供", "区间[-2,3]包含端点", "区间(-2,3)不含端点", "区间[3,5]另算",
    "第12题求f(x+5)", "第21题求f(x-5)", "第12题求f(x-5)", "退费须提交申请",
    "仅限已报名学员", "函数在区间[2,3]有定义", "学费不含食宿", "答疑教室暂未开放",
)
CHALLENGE_Q = (
    ("T1", "周末在线解惑", 2, (13,)), ("T2", "周末模拟考试", 3, ()),
    ("T3", "直播回放", 4, ()), ("T4", "区间[−2，3]", 6, ()),
    ("T5", "区间(-2,3)", 7, ()), ("T6", "第１２题 f(x－5)", 11, ()),
    ("T7", "第12题 f(x+5)", 9, ()), ("T8", "第21题 f(x-5)", 10, ()),
    ("T9", "食宿是否包含在学费", 15, ()), ("T10", "退费当天到账吗", 0, ()),
    ("T11", "能保证考过吗", 0, ()), ("T12", "周末在线答疑", 2, (99,)),
)


# Fresh stress set following the initial six-way observation. No business claims.
STRESS = ("第31题，定义域为[0,4)", "第31题，定义域为(0,4]", "第13题，定义域为[0,4)",
          "每周集中模考一次", "助教集中答疑", "本期不含答疑", "本期提供直播录像",
          "上期课堂录像仅供参考", "课程资料下载", "平移后为f(x+6)", "平移后为f(x-6)")
STRESS_Q = (
    ("F1", "第31题 区间(0,4]", 2, ()), ("F2", "第13题 [0,4)", 3, ()),
    ("F3", "助教集中解惑", 5, ()), ("F4", "每周模考", 4, ()),
    ("F5", "本期不含答疑", 6, ()), ("F6", "直播回放", 7, ()),
    ("F7", "f(x−6)", 11, ()), ("F8", "能下载录像吗", 0, ()),
    ("F9", "模考保证提分吗", 0, ()), ("F10", "助教答疑", 5, (99,)),
)


@pytest.fixture(scope="module")
def analyzer():
    start = perf_counter()
    policy = Policy()
    assert GOLD["variants"] == list(VARIANTS) and GOLD["k"] == 5
    assert GOLD["policy"] == policy.encoder and GOLD["order"] == lex.EXPLICIT_VERSION
    names = [t[0] for t in (*TRIALS, *CHALLENGE_Q, *STRESS_Q)]
    assert len(names) == len(set(names)) and set(names) == set(GOLD["positions"])
    with lexical_runtime.runtime(Path(os.environ["APP858_LEX_HOME"]), policy.words) as (cut, okapi):
        print("policy", policy.encoder, "load ms", round(1000*(perf_counter()-start)))
        yield lex.Analyzer(policy, cut, okapi)


def test_packages_are_verified_first(tmp_path):
    with pytest.raises(Insufficient):
        lexical_runtime.unpack(tmp_path, tmp_path)
    (tmp_path / lexical_runtime.JIEBA[0]).write_bytes(b"substitute")
    with pytest.raises(Insufficient):
        lexical_runtime.unpack(tmp_path, tmp_path)
    assert not (tmp_path / "jieba").exists()


class Bench:
    def __init__(self, db, scope, permit, data, items, model, analyzer):
        self.db, self.model, self.analyzer = db, model, analyzer
        raw = [replace(item, vector=()) for item in items]
        ids, docs, src, rows = register_case(db, scope, permit, data, raw)
        self.ids, self.src, self.rows = ids, src, rows
        self.reverse = {v: k for k, v in ids.items()}
        self.base, self.features = build(db, (src,), rows, docs.__getitem__, model)
        with db.begin() as c:
            self.first = register(c, data, self.base)
            assert publish(c, self.first, (src,), rows, self.features) == self.base
            self.pin = lex.freeze(c, (src,), rows, self.features, analyzer)
            self.second = register(c, data, self.pin)
            assert lex.publish(c, self.second, (src,), rows, self.features, analyzer) == self.pin

    def compile(self, q):
        local = replace(q, vector=(), target=self.ids.get(q.target, q.target),
                        conditions=tuple(self.ids.get(key, key) for key in q.conditions))
        with self.db.begin() as c:
            return brief_for(c, (self.src,), self.rows, self.first, self.base, local, self.model)

    def run(self, q):
        brief = self.compile(q)
        result = lex.compare(self.db, brief, self.rows, self.second, self.pin, self.analyzer)
        assert result.rankings["char"] == pg.rank(self.db, brief, self.rows)
        assert tuple(result.rankings) == VARIANTS
        assert all(v.cosine == result.rankings["char"].cosine for v in result.rankings.values())

        def remap(ranking):
            return type(ranking)(*(tuple((self.reverse[key], score) for key, score in lane)
                                   for lane in (ranking.lexical, ranking.cosine, ranking.fused)))

        return {name: remap(r) for name, r in result.rankings.items()}, result


def test_w11_lexical(vectors, file, model, analyzer):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    results = {}
    outputs = {}

    def run_case(items, q, k):
        assert k == 5
        if name not in outputs:
            bench = Bench(vectors, scope, permit, data, items, model, analyzer)
            outputs[name], _ = bench.run(q)
        return assemble(items, q, outputs[name][variant])

    def check_order(case, draft, target):
        assert target in dict(draft.ranks.fused)
        if case == "K03" and variant == "ties":
            assert draft.ranks.fused[0][0] == target

    for name in cases():
        results[name] = {}
        for variant in VARIANTS:
            results[name][variant] = observe(name, 5, run_case, rank_probe=check_order)
        if name in outputs:
            observed = [lanes(r)[2] for r in outputs[name].values()]
            print("LEX-W11", name, observed)
            assert observed == GOLD["w11_fused"][name]
    assert set(outputs) == {"K03", "K04", "K05", "K12", "H01"}
    for variant in VARIANTS[1:]:
        paired = {name: {v: row[v] for v in ("char", variant)} for name, row in results.items()}
        compare(cases(), paired, ("char", variant))


@pytest.mark.parametrize("corpus,trials", [(CORPUS, TRIALS), (CHALLENGE, CHALLENGE_Q),
                                            (STRESS, STRESS_Q)],
                         ids=["original", "challenge", "stress"])
def test_lexical_ablation(vectors, file, model, analyzer, corpus, trials):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    items = tuple(Document(UUID(int=i), body, ()) for i, body in enumerate(corpus, 1))
    bench = Bench(vectors, scope, permit, data, items, model, analyzer)
    matrix = []
    for name, prompt, target, conditions in trials:
        q = Query(prompt, (), UUID(int=target), tuple(UUID(int=x) for x in conditions), "DY")
        start = perf_counter()
        ranked, report = bench.run(q)
        elapsed = round(1000*(perf_counter()-start), 1)
        assert dict(ranked["explicit"].fused) == dict(ranked["ties"].fused)
        positions = []
        for variant, ranking in ranked.items():
            keys = lanes(ranking)[2]
            positions.append(keys.index(target)+1 if target in keys else 0)
            if not target or 99 in conditions or target not in keys:
                with pytest.raises(Insufficient):
                    assemble(items, q, ranking)
            else:
                draft = assemble(items, q, ranking)
                assert draft.basis == (*q.conditions, q.target)
                assert not check_draft(draft, draft.copy, (UUID(int=100),))
        if target and 99 not in conditions:
            matrix.append(positions)
            assert all(positions), (name, "missing target")
            if name in {"S1", "T5", "M2", "T6"}:
                assert positions[-1] == 1
        else:
            positions = ["blocked"] * len(VARIANTS)
        assert GOLD["positions"][name] == (positions if target and 99 not in conditions else "blocked")
        left, dense, _ = lanes(ranked["char"])
        right = lanes(ranked["aliases"])[0]
        hits = [lane.index(target)+1 if target in lane else 0 for lane in (left, dense, right)]
        print("LEX-METRIC", name, hits, elapsed)
        print("LEX-ROW", name, positions, "first", [lanes(r)[2][0] for r in ranked.values()])
        if name in {"S1", "M2", "T1", "T6", "T5", "F5"}:
            print("LEX-TRACE", name, sorted(report.query_terms["aliases"]),
                  {lane: round(v[bench.ids[q.target]], 5) for lane, v in report.scores.items()})
    print("LEX-TOTAL", [(v.count(1), len(v)-v.count(0)) for v in zip(*matrix, strict=True)])
    assert len(matrix) == len(trials)-3


@pytest.mark.parametrize("fault", ["term", "policy", "missing", "regrant", "release", "subset"])
def test_failure_and_explicit_restore(vectors, file, model, analyzer, fault):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    items = tuple(Document(UUID(int=i), body, ()) for i, body in enumerate(CORPUS[:3], 1))
    bench = Bench(vectors, scope, permit, data, items, model, analyzer)
    brief = bench.compile(Query("答疑", (), UUID(int=1), (UUID(int=2),), "DY"))
    before = pg.rank(vectors, brief, bench.rows)
    pin, release, members = bench.pin, bench.second, bench.rows
    original = lex.compare(vectors, brief, members, release, pin, analyzer)
    with pytest.raises(Insufficient):
        pg.rank(vectors, replace(brief, release=release, index=pin), members)
    with vectors.begin() as c:
        if fault == "term":
            c.execute(text("""
                UPDATE p032_v1.member_feature SET term_freq=jsonb_build_object('aliases/错',token_count)
                WHERE release_id=:id
            """), dict(id=release))
        elif fault == "missing":
            c.execute(text("DELETE FROM p032_v1.member_feature WHERE release_id=:id"), dict(id=release))
        elif fault == "policy":
            analyzer = replace(analyzer, policy=Policy(aliases=()))
        elif fault == "regrant":
            change(c, scope, data, 1, False)
            change(c, scope, data, 2)
        elif fault == "subset":
            members = members[:-1]
        else:
            release = bench.first
    with pytest.raises(Insufficient):
        lex.compare(vectors, brief, members, release, pin, analyzer)
    if fault == "regrant":
        with pytest.raises(Insufficient):
            bench.compile(brief.query)
        return
    # Explicit operator check of the complete prior edition. Never mix lanes across releases.
    restored = bench.compile(brief.query)
    assert restored.ceiling == brief.ceiling and pg.rank(vectors, restored, bench.rows) == before
    if fault in ("term", "missing"):
        with vectors.begin() as c:
            fresh = register(c, data, pin)
            assert lex.publish(c, fresh, (bench.src,), members, bench.features, analyzer) == pin
        assert lex.compare(vectors, brief, members, fresh, pin, analyzer) == original


def test_negative_common_term_and_no_shared_statistics(analyzer):
    from collections import Counter
    from app.lexical import score_library
    from app.retrieval import bm25

    docs = {1: Counter({"答疑": 1})}
    assert bm25(docs, ["答疑"])[1] == pytest.approx(log(4/3))
    assert score_library(docs, ["答疑"], analyzer.okapi)[1] == pytest.approx(-log(3)/4)
    twice = score_library(docs, ["答疑", "答疑"], analyzer.okapi)
    assert twice == score_library(docs, ["答疑"], analyzer.okapi)


def test_wrong_scope_and_unapproved_text_never_tokenized(vectors, file, model, analyzer):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    bench = Bench(vectors, scope, permit, data, [Document(UUID(int=1), "招生答疑", ())], model, analyzer)
    spy = Mock(wraps=analyzer.cut)
    observer = replace(analyzer, cut=spy)
    key = bench.rows[0][3]
    forged = {key: replace(bench.features[key], body="跨版干扰")}
    with vectors.begin() as c:
        for invalid, features in [(bench.src, forged),
                                  (replace(bench.src, scope=replace(scope, purpose="teaching")), bench.features)]:
            with pytest.raises(Insufficient):
                lex.freeze(c, (invalid,), bench.rows, features, observer)
    spy.assert_not_called()
    brief = bench.compile(Query("招生答疑", (), UUID(int=1), (), "DY"))
    with vectors.begin() as c:
        change(c, scope, data, 1, False)
    with pytest.raises(Insufficient):
        lex.compare(vectors, brief, bench.rows, bench.second, bench.pin, observer)
    spy.assert_not_called()


def test_coordinate_substitution_cannot_pass_as_tokenizer_change(vectors, file, model, analyzer):
    scope, data = file
    with vectors.begin() as c:
        permit = change(c, scope, data)
    bench = Bench(vectors, scope, permit, data, [Document(UUID(int=1), "答疑", ())], model, analyzer)
    brief = bench.compile(Query("答疑", (), UUID(int=1), (), "DY"))
    changed = {key: replace(doc, vector=doc.vector[::-1]) for key, doc in bench.features.items()}
    with vectors.begin() as c:
        other = lex.freeze(c, (bench.src,), bench.rows, changed, analyzer)
        release = register(c, data, other)
        lex.publish(c, release, (bench.src,), bench.rows, changed, analyzer)
    with pytest.raises(Insufficient):
        lex.compare(vectors, brief, bench.rows, release, other, analyzer)
