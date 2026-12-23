import os
from datetime import datetime,timezone
from uuid import uuid4
import pytest
from pydantic import ValidationError
from sqlalchemy import text

from academy import assessment as exam,bank,tutor,jobs,data
from academy.fixtures import seed
from academy.db import row,connect
from academy.settings import Settings
from academy.demo_teaching import correct


def proposal(q,content):
    return [dict(**span,score=p["max"],basis="通过",error="",advice="")
              for span,p in zip(exam.evidence(q,content),q["rubric"],strict=True)]


def test_structured_validation_and_unit_conversion():
    q=bank.question("sample","number",3)
    raw=" 14000 Hz "
    obj=proposal(q,raw)
    rec=exam.check(q,raw,obj)
    assert rec["points"]==3 and not rec["flags"]
    assert rec["steps"][0]["start"]==1 and rec["steps"][0]["end"]==9
    assert exam.check(q,"14 s")["points"]==0
    assert exam.check(q,"14 kHz",{"bad":1})["flags"]
    obj[0].update(quote="14 kHz",score=5)
    fraud=exam.check(q,raw,{"steps":obj})
    assert "初评超出分值上限" in fraud["flags"] and "引文或位置与原答不符" in fraud["flags"]
    assert fraud["points"]==q["points"]
    obj[0].update(score="3")
    with pytest.raises(ValidationError):exam.Review.model_validate(obj)


def test_alternative_and_missing_step_or_image_conflict():
    q=bank.question("shift","proof",3)
    assert exam.check(q,"7+5；12000 ms")["points"]==5
    absent=exam.check(q,"12 s")
    assert absent["points"]==2 and absent["steps"][0]["error"]=="缺少步骤"
    assert "图文不符，复核原图" in exam.check(q,"7+5;12 s",image=dict(readable=True,transcript="1 s"))["flags"]
    assert "原答识别不清" in exam.check(q,"模糊")["flags"]
    suspicious=exam.check(q,"t/t;12 s")
    assert suspicious["flags"] and suspicious["points"]==2
    multi=exam.check(q,"2-1;1 s")
    assert [part["cause"] for part in multi["steps"]]==["首错","连带待核"]


def test_existing_assignment_replays_across_candidate_review_upgrade():
    from academy.api import Assignment
    from academy.fixtures import fingerprint
    old=dict(key="tutor-standalone-v1",name="私教体验 · 模拟练习",formal=False,roster=["S02"],
             blueprint=dict(topics=["sample"],choice=0,number=1,proof=0,total=3,minutes=6,difficulty=3))
    receipt=fingerprint(old)
    assert Assignment(**old).request_digest()==receipt
    assert Assignment(**old,approved=None).request_digest()==receipt
    assert Assignment(**old,approved="f"*64).request_digest()!=receipt
    assert Assignment(**{**old,"roster":["S01"]}).request_digest()!=receipt


def test_variant_and_diagnosis_constraints():
    v=bank.Variant(prompt="原支撑区间 [3,8]，求 x(t-7) 的左端点。",expression="7+3",value=10,unit="s",
        criteria=["列式","单位"],explanation="向右平移七秒使左端点变大。")
    bank.validate_variant(v)
    for field in [dict(value=-4),dict(expression="2+8"),dict(prompt="丢失前提与原区间不得入库"),dict(unit="Hz")]:
        with pytest.raises(ValueError): bank.validate_variant(v.model_copy(update=field))
    assert not tutor.valid_explanation("首错在误将支撑区间当作[0,5]，实际应为[0,2]。","conv")
    assert tutor.valid_explanation("先找交集，再检查重叠区间长度的求法。","conv")
    assert tutor.select_feedback("应取 [0,5] 的交集。\n\n先找交集，再检查重叠区间长度的求法。","conv")=="先找交集，再检查重叠区间长度的求法。"


db=pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="local postgres")


@db
def test_grade_revision_history_and_guards():
    engine=connect(Settings.read())
    with engine.connect() as c:
        transaction=c.begin()
        seed(c)
        bank.setup(c)
        pid=exam.assign(c,"teacher",{},"回滚测试",True,["S02"])["id"]
        with pytest.raises(PermissionError):exam.paper(c,pid,"S01")
        p=exam.paper(c,pid,"S02")
        assert all("answer" not in q and "rubric" not in q for q in p["questions"])
        sid=exam.receive(c,"S02",pid,"S02",{})
        assert exam.receive(c,"S02",pid,"S02",{})==sid
        with pytest.raises(jobs.Conflict): exam.receive(c,"S02",pid,"S02",{p["questions"][0]["id"]:"A"})
        sub=exam.latest(c,sid)
        d=[exam.check(q,"") for q in exam.items(c,sub["questions"])]
        with pytest.raises(PermissionError):exam.write(c,"teacher",sub,d,"不可绕过签分",True)
        exam.write(c,"teacher",sub,d,"待签",False)
        assert exam.latest(c,sid,"S02")["grade"] is None
        with pytest.raises(PermissionError):exam.sign(c,"S02",sid,1,"冒签")
        with pytest.raises(jobs.Conflict):exam.sign(c,"teacher",sid,1,"超分",{d[0]["question"]+"/0":200})
        assert exam.sign(c,"teacher",sid,1,"签分")["points"]==0
        with pytest.raises(jobs.Conflict):exam.sign(c,"teacher",sid,1,"重复签分")
        start=datetime.now(timezone.utc)
        baseline=data.snapshot(c,start)
        plan=row(c,"SELECT id FROM practice WHERE submission_id=:s LIMIT 1",s=sid)["id"]
        with pytest.raises(PermissionError):tutor.describe(c,plan,"S01")
        exam.appeal(c,"S02",sid,2,"复核","S02")
        update={g["question"]+"/"+str(i):part["maximum"] for g in d for i,part in enumerate(g["steps"])}
        assert exam.sign(c,"teacher",sid,2,"模拟线下证据复核",update)["points"]==10
        with pytest.raises(jobs.Conflict):tutor.describe(c,plan,"S02")
        assert not any(v["value"]["submission"]==sid for v in tutor.memory(c,"S02"))
        assert data.snapshot(c,start)["digest"]==baseline["digest"]
        after=data.snapshot(c,datetime.now(timezone.utc))
        assert after["digest"]!=baseline["digest"]
        assert next(r for r in after["people"] if r["paper"]==pid)["state"]=="独立答对"
        transaction.rollback()
    engine.dispose()


@db
def test_hints_and_unseen_retest():
    engine=connect(Settings.read())
    with engine.connect() as c:
        tx=c.begin()
        seed(c)
        bank.setup(c)
        pid=exam.assign(c,"teacher",dict(topics=["sample"],proof=0,choice=0,number=1,total=3),
                        "复习课",False,["S02"])["id"]
        sid=exam.receive(c,"S02",pid,"S02",{})
        sub=exam.latest(c,sid)
        q=exam.items(c,sub["questions"])[0]
        exam.write(c,"teacher",sub,[exam.check(q,"")],"练习复核",True)
        pid=row(c,"SELECT id FROM practice WHERE submission_id=:s",s=sid)["id"]
        alt=exam.unseen(c,"S02",q["topic"],q["kind"],[q["family"]])
        c.execute(text("UPDATE practice SET followup_id=:q,state='followup' WHERE id=:id"),dict(id=pid,q=alt["id"]))
        info=tutor.describe(c,pid,"S02")
        assert "answer" not in info["current"] and q["family"]!=alt["family"]
        tutor.interact(c,"S02",pid,0,"hint","","S02")
        with pytest.raises(jobs.Conflict): tutor.interact(c,"S02",pid,0,"hint","","S02")
        ref=exam.items(c,[alt["id"]])[0]
        done=tutor.interact(c,"S02",pid,1,"answer",correct(ref),"S02")
        assert done["state"]=="retest" and done["correct"] and not done["independent"]
        with pytest.raises(jobs.Conflict): tutor.interact(c,"S02",pid,2,"hint","","S02")
        info=tutor.describe(c,pid,"S02")
        fresh=exam.items(c,[info["current"]["id"]])[0]
        assert fresh["family"] not in (q["family"],alt["family"])
        done=tutor.interact(c,"S02",pid,2,"answer",correct(fresh),"S02")
        assert done["independent"] and done["correct"] and done["state"]=="mastered"
        tx.rollback()
    engine.dispose()

@db
def test_teacher_reviews_verified_shortage_before_assigning():
    from academy.evaluations.lab import database
    from uuid import uuid4
    with database(Settings.read(),uuid4().hex) as e,e.begin() as c:
        bank.setup(c)
        config=dict(topics=["shift"],choice=0,number=0,proof=7,total=35,minutes=50,difficulty=3)
        preview=exam.assign(c,"teacher",config,"补题核对",False,["S01"])
        assert preview["status"]=="conflict" and "id" not in preview
        detail=preview["candidate"]
        assert detail["points"]==35 and detail["minutes"]==49 and len(detail["criteria"])==2
        assert not any(q["id"]=="variant-shift-1" for q in exam.pool(c))
        approval=detail["token"]
        with pytest.raises(jobs.Conflict,match="变化"):
            exam.assign(c,"teacher",config,"补题核对",False,["S02"],approved=approval)
        ready=exam.assign(c,"teacher",config,"补题核对",False,["S01"],approved=approval)
        assert ready["status"]=="feasible" and ready["selected"].count("variant-shift-1")==1
        assert len({q["family"] for q in exam.items(c,ready["selected"])})==7
        assert all("answer" not in q for q in exam.paper(c,ready["id"],"S01")["questions"])
        impossible=exam.assign(c,"teacher",dict(config,minutes=10),"时长冲突",False,["S01"])
        assert impossible["status"]=="conflict" and not impossible.get("candidate")
