"""Desktop-only logic. No cloud calls or model downloads."""
import os
from uuid import uuid4

import pytest
from sqlalchemy import text

from academy import jobs, sales, tutor
from academy.worker import grounded_answer
from academy.db import connect, row
from academy.settings import Settings


def test_answer_requires_literal_evidence():
    fact={"text":"每周 4 小时。回放 90 天。","passage":"每周 4 小时。"}
    assert grounded_answer("每周4小时。",fact)[1]=="已校对原文"
    assert grounded_answer("回放 900 天。",fact)==(fact["passage"],"已改用来源原文")
    assert grounded_answer("资料不足",fact)[1]=="资料不足"


def test_price_variants_preserve_facts():
    approved="按当期资料，基础班 980 元，每周批改 1 次，回放 90 天。\n建议先看基础班，先把基础和节奏稳下来。"
    for draft in sales.wordings(approved,"compare",dict(suggestion="starter")):
        assert sales.suitable(approved,draft,"compare")
    assert all("方法" in x and "推导" in x for x in sales.wordings("先区分方法还是推导？","clarify",{}))


def test_legacy_local_advice_does_not_resurface(monkeypatch):
    def load(*args):
        return dict(diagnosis=dict(call="demo",revision="method-v2",local=True,
               explanation="未经核对的文字",adopted=True,advice="查阅评分点"),
               id="item",person="S01",state="mastered",followup_id=None,retest_id=None)
    monkeypatch.setattr(tutor,"require",load)
    monkeypatch.setattr(tutor,"questions",lambda *args:[{}])
    monkeypatch.setattr(tutor,"rows",lambda *args,**kwargs:[])
    monkeypatch.setattr(tutor.assessment,"public_item",lambda q:q)
    report=tutor.describe(None,"item")
    assert not report["diagnosis"]["adopted"] and report["diagnosis"]["explanation"]=="查阅评分点"


@pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="requires local docker stack")
def test_durable_lane_filter_and_only_one_owner():
    e=connect(Settings.read())
    with e.connect() as c:
        tx=c.begin()
        ident=jobs.submit(c,"demo","platform","index",str(uuid4()),{})
        assert jobs.claim(c,"batch",ident,exclude=["index"]) is None
        assert jobs.claim(c,"live",ident) is None
        assert jobs.claim(c,"batch",ident,only=["ingest"]) is None
        task=jobs.claim(c,"batch",ident,only=["index"])
        assert task and task["attempt"]==1
        assert jobs.claim(c,"batch",ident) is None
        jobs.finish(c,task,"succeeded",{"ok":True})
        assert jobs.claim(c,"batch",ident) is None
        tx.rollback()
    e.dispose()
