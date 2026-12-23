from copy import deepcopy
from datetime import timedelta
import json
import os

import pytest

from academy.evaluations import scoring as metrics
from academy.evaluations.cohorts import BASE, DAY, marketing, enrollment, retention
from academy.evaluations.report import compile_results
from academy.evaluations.files import DEFAULT,EVIDENCE,read
from academy.evaluations.dialogues import rescore
from academy.evaluations.drafts import recheck
from academy.evaluations.review import LABELS
from academy import assessment,bank,gateway


def test_frozen_report_replay_without_gateway(monkeypatch):
    monkeypatch.delenv("ACADEMY_CLOUD_BATCH",raising=False)
    expected=json.loads((EVIDENCE/"metrics.json").read_text(encoding="utf8"))
    report=compile_results()
    assert report==expected and len(report["metrics"])==11
    for code in metrics.METRICS:
        items=read(DEFAULT/(code+".jsonl"))
        assert metrics.score(code,items)==metrics.score(code,items+[deepcopy(items[0])])
        assert all(r["source"] for r in items)
        metrics.score(code,[])
    assert metrics.ratio(0,0) is None and metrics.quantile([]) is None


def test_first_week_window_and_unattributed_contacts():
    doc=next(marketing())
    doc["cutoff"]=(BASE+DAY*7).isoformat()
    outcome=metrics.consultation([doc])
    assert outcome["numerator"]==1 and outcome["unknown"]==1
    assert outcome["exclusions"]["outside_7d"]==1
    doc["cutoff"]=(BASE+DAY*7-timedelta(microseconds=1)).isoformat()
    assert metrics.consultation([doc])["value"] is None
    doc["views_7d"]=0
    doc["cutoff"]=(BASE+DAY*8).isoformat()
    assert metrics.consultation([doc])["value"] is None
    doc["contacts"][1]["intent"]=False
    with pytest.raises(ValueError):metrics.consultation([doc])


def test_mature_cohort_refund_with_duplicate_receipts():
    records=list(enrollment("basic"))
    observed=[metrics.payment_outcome(r) for r in records]
    assert observed[0]["duplicate_receipts"]==1
    assert observed[4]["state"]=="refunded" and observed[5]["net_cents"]==88000
    assert observed[8]["state"]=="no_payment" and observed[9]["state"]=="immature"
    records.append(dict(records[0],id="follow"))
    assert metrics.score("M03",records)["basic"]["denominator"]==9
    records[0]["payments"][1]["cents"]=1
    with pytest.raises(ValueError):metrics.score("M03",records)


def test_corrected_output_replays_and_no_gold_leakage():
    drafts=read(DEFAULT/"M02.jsonl")
    assert recheck(drafts)==drafts
    for item in drafts:
        if item["arm"]=="checked":
            before=next(r for r in drafts if r["arm"]=="workflow" and r["id"]==item["id"])
            assert item["call"]==before["call"] and item["raw"]==before["raw"]
    sessions=read(DEFAULT/"M04.jsonl")
    assert rescore(deepcopy(sessions))==sessions
    for r in sessions:
        assert [t["seq"] for t in r["turns"]]==[1,2]
        assert not any(t.get("error") for t in r["turns"])
        assert all(r["id"] not in t["cases"] for t in r["turns"])


def test_manual_timing_and_synchronized_metrics():
    scenario=dict(id="s",arm="manual",required=["a"],located=["a"],current=True,seconds=180)
    assert metrics.m05([scenario])["manual"]["numerator"]==1
    for changes in [dict(seconds=180.001),dict(seconds=None),dict(current=False),dict(located=[])]:
        assert metrics.m05([{**scenario,**changes}])["manual"]["numerator"]==0
    control=dict(numerator=1,denominator=2,cutoff="day",digest="d")
    invalid=[dict(id="a",tutor=control),dict(id="b",tutor=control,assessment={**control,"denominator":3}),
             dict(id="c",tutor=control,assessment={**control,"digest":"v2"})]
    result=metrics.m06(invalid)
    assert result["missing"]==["a"] and result["mismatches"]==["b","c"] and result["value"]==0


def test_search_rank_and_timeouts():
    ranks=[dict(code=str(i),location="a") for i in range(6)]
    item=dict(id="g",bm25=ranks,hybrid=ranks,hits=list(reversed(ranks)),gold=["5"],locations=["a"])
    out=metrics.m07([item])
    assert out["bm25"]["value"]==0 and out["hits"]["first_citation"]["value"]==1
    assert metrics.quantile(list(range(1,21)))==19
    r=metrics.m08([dict(arm="shared",wave=0,kind="live",ms=v,threshold_ms=10) for v in [11,3,4,10]])
    assert r["shared"]["p95_ms"]==11 and r["shared"]["timeouts"]==1
    assert metrics.m09([dict(solver=dict(status="timeout"))])["reduction"] is None


def test_synthetic_second_reader_and_union():
    pool={q["id"]:q for q in bank.bank()}
    records=read(DEFAULT/"M10.jsonl")
    for case,(key,text,expected,must,audit) in zip(records,LABELS,strict=True):
        assert (key,text,expected,must,audit)==tuple(case[k] for k in ("bank_id","original","expected","must_inspect","sampled"))
        verified=assessment.check(pool[key],text,case["proposal"],image=case["image"])
        assert case["flags"]==verified["flags"] and case["points"]==verified["points"]
    result=metrics.m10(records)
    assert result["verified"]["numerator"]==len(set(result["flagged"])|set(result["sampled"]))
    assert not result["serious_misses"]
    records[0]["points"]=0
    assert records[0]["id"] in metrics.m10(records)["serious_misses"]


def test_followup_requires_unseen_unaided_first_answer_and_group_denominator():
    group=list(retention())
    outcome=metrics.m11(group)["tutor"]
    assert outcome["denominator"]==8 and outcome["numerator"]==5
    assert set(outcome["states"].values())>={"assisted","missing","seen"}
    group[0]["attempt"]["at"]=(BASE+DAY*8).isoformat()
    assert metrics.m11(group)["standard"]["states"][group[0]["id"]]=="outside_day7"
    group[0]["minutes"]=90
    with pytest.raises(ValueError):metrics.m11(group)
