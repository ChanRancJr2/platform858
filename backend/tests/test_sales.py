import os
from uuid import uuid4

from datetime import datetime,timezone,timedelta
import pytest
from sqlalchemy import text
from academy import sales,data,jobs
from academy.db import connect,row
from academy.fixtures import seed,offers
from academy.settings import Settings


def test_route():
    facts=sales.extract({},[{"content":"我在职，想知道价格，预算一千二百元"}])
    assert facts["budget"]==1200 and sales.decide(facts)=="compare"
    other=sales.extract(facts,[{"content":"能听懂但不会做"}])
    assert sales.decide(other)=="clarify"
    assert sales.decide(sales.extract(other,[{"content":"中途卡住"}]))=="compare"
    assert sales.decide(sales.extract(facts,[{"content":"我要报名"}]))=="confirm"
    assert "budget" not in sales.extract({},[{"content":"原来 860 元的优惠还有效吗"}])
    known=sales.extract(facts,[{"content":"我确认报 2027 届"}])
    assert "哪一届" not in sales.decide_text(known,"confirm",[],[],[])
    assert sales.extract(facts,[{"content":"之前说 860 元，预算改为 1800 元"}])["budget"]==1800


def test_dont_forward_private_instructions_or_wrong_prices():
    text="基础班 980 元，每周批改 1 次。"
    assert sales.suitable(text,text,"compare")
    assert not sales.suitable(text,text+"不能使用历史案例中的优惠。","compare")
    assert not sales.suitable(text,"基础班 1 元，每周批改 980 次。","compare")
    assert not sales.suitable(text,"基础班 860 元，每周批改 1 次。","compare")
    assert not sales.suitable(text,text+"你目前预算多少？","compare",{"budget":1200})


@pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="isolated local postgres")
def test_ordered_turn_and_counterfactual():
    engine=connect(Settings.read())
    start=datetime(2026,12,1,tzinfo=timezone.utc)
    with engine.connect() as c:
        t=c.begin()
        seed(c)
        person=uuid4().hex
        tid=sales.new_thread(c,person,at=start)
        first=sales.incoming(c,tid,person+"1",clip="samples/inquiry.wav")
        old=dict(seq=1,body="不应发",facts={},tools=[],sources=[])
        sales.incoming(c,tid,person+"2",message="现在预算降到一千二百元")
        sales.transcription(c,tid,first["seq"],"起初预算两千元")
        assert sales.dispatch(c,tid,old,"demo") is None
        snapshot=sales.read(c,tid)
        assert not snapshot["replies"]
        facts=sales.extract({},snapshot["messages"])
        assert facts["budget"]==1200
        facts.update(ready=True,cohort=2027,group="starter")
        packet=dict(seq=2,body="更新",facts=facts,tools=[],sources=[])
        ref=sales.dispatch(c,tid,packet,"demo")
        assert ref==sales.dispatch(c,tid,packet,"demo") and len(sales.read(c,tid)["replies"])==1
        bid=sales.confirm(c,tid,"demo",start)["id"]
        sales.settle(c,"demo",bid,person+"in",98000,at=start)
        assert sales.settle(c,"demo",bid,person+"in",98000)["reused"]
        with pytest.raises(jobs.Conflict): sales.settle(c,"demo",bid,person+"in",98001)
        assert not any(x["started"]==start.date() and x["channel"]=="unknown" for x in data.conversions(c,start+timedelta(days=13)))
        eligible=data.conversions(c,start+timedelta(days=14))
        assert any(x["paid"] for x in eligible if x["channel"]=="unknown")
        with pytest.raises(jobs.Conflict): sales.settle(c,"demo",bid,person+"bad",98001,person+"in",at=start)
        sales.settle(c,"demo",bid,person+"out",98000,person+"in",at=start)
        assert all(not x["paid"] for x in data.conversions(c,start+timedelta(days=15)) if x["channel"]=="unknown")
        t.rollback()
    engine.dispose()
