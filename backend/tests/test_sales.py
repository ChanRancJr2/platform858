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
    assert sales.concern("基础班多少钱")=="预算"
    assert sales.concern("我基础薄弱")=="基础薄弱"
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


@pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="isolated local postgres")
def test_messaging_and_settlement_share_the_simulated_clock():
    e=connect(Settings.read())
    with e.connect() as c:
        tx=c.begin()
        seed(c)
        future=datetime.now(timezone.utc)+timedelta(days=1)
        learner=uuid4().hex
        tid=sales.new_thread(c,learner)
        sales.incoming(c,tid,learner,message="确认报名",at=future)
        sales.dispatch(c,tid,dict(seq=1,body="请确认",sources=[],tools=[],
                       facts=dict(ready=True,group="starter",cohort=2027)),"demo")
        bid=sales.confirm(c,tid,"demo")["id"]
        sales.settle(c,"demo",bid,learner+"1",98000)
        sales.settle(c,"demo",bid,learner+"2",10000,refund_of=learner+"1")
        chron=row(c,"""SELECT max(o.at) AS answered,b.confirmed_at,min(p.verified_at) AS paid,
            max(p.verified_at) AS refunded FROM booking b JOIN outbound o ON o.thread_id=b.thread_id
            JOIN payment p ON p.booking_id=b.id WHERE b.id=:b GROUP BY b.id""",b=bid)
        assert future < chron["answered"] < chron["confirmed_at"] < chron["paid"] < chron["refunded"]
        tx.rollback()
    e.dispose()

@pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="isolated local postgres")
def test_delivery_feedback_uses_version_first_receipt_and_incoming_turns():
    from academy.evaluations.lab import database
    clock=datetime(2026,12,1,tzinfo=timezone.utc)
    with database(Settings.read(),uuid4().hex) as e,e.begin() as c:
        doc=row(c,"SELECT id::text,code,revision,name,location FROM source WHERE code='weekly' AND active")
        for person in ("S01","S02"):
            tid=sales.new_thread(c,person,at=clock)
            sales.incoming(c,tid,person+"-1",message="我在职",at=clock)
            sales.dispatch(c,tid,dict(seq=1,sources=[doc],body="学习安排",facts={"concern":"时间安排"},tools=[]),"demo")
            sales.incoming(c,tid,person+"-2",message="收到",at=clock+timedelta(hours=1))
            sales.dispatch(c,tid,dict(seq=2,sources=[doc],body="再发一次",facts={"concern":"时间安排"},tools=[]),"demo")
            delay=timedelta(days=7,seconds=1 if person=="S01" else 2)
            sales.incoming(c,tid,person+"-3",message="晚上能看回放吗",at=clock+delay)
        [group]=data.material_feedback(c)
        assert (group["received"],group["repeated"],group["ratio"])==(2,1,.5)
        assert group["rev"]==str(doc["revision"]) and all(s["through"]==1 for s in group["examples"])
        assert [s["followup"]["seq"] for s in group["examples"] if "followup" in s]==[3]


@pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="isolated local postgres")
def test_publication_attribution_handles_duplicate_interest_and_windows():
    e=connect(Settings.read())
    start=datetime(2026,11,1,tzinfo=timezone.utc)
    end=start+timedelta(days=7)
    with e.connect() as c:
        tx=c.begin()
        seed(c)
        project=row(c,"""INSERT INTO project(topic,headline,audience,aim,evidence,author)
            VALUES('sample','测试','模拟','试听','{}','demo') RETURNING id""")["id"]
        work=row(c,"""INSERT INTO work(project_id,channel,revision,views,published_at)
            VALUES(:p,'red',1,800,:t) RETURNING id""",p=project,t=start)["id"]
        c.execute(text("""INSERT INTO edition(work_id,revision,title,body,sources,author,digest)
            SELECT :w,1,'演示','演示',ARRAY[id],'demo','local' FROM source
            WHERE active AND 'content'=ANY(permitted) LIMIT 1"""),dict(w=work))
        c.execute(text("UPDATE work SET published_revision=1 WHERE id=:w"),dict(w=work))
        for messages in [[("课程",start),("报名",start)], [("你好",start),("报名",end)], [("预算",end)]]:
            visit=sales.new_thread(c,uuid4().hex,work=work,at=messages[0][1])
            for msg,at in messages:sales.incoming(c,visit,uuid4().hex,message=msg,at=at)
        def result(cutoff):
            return next(r for r in data.performance(c,cutoff) if r["id"]==work)
        assert result(start)["per_thousand"] is None
        r=result(end)
        assert (r["contacts"],r["qualified"],r["views"],float(r["per_thousand"]))==(2,1,800,1.25)
        c.execute(text("UPDATE work SET views=0 WHERE id=:w"),dict(w=work))
        assert result(end)["per_thousand"] is None
        tx.rollback()
    e.dispose()
