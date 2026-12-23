"""M06. Exercise both real hub projections and independently check known changes in the cohort."""
from uuid import uuid4
from sqlalchemy import text
from .. import data,assessment,tutor,bank,dashboard,access
from ..demo_teaching import correct
from ..db import row
from ..settings import Settings
from .lab import database
from .files import save


def observe(c,phase,expected):
    instant=row(c,"SELECT clock_timestamp() AS cutoff")["cutoff"]
    snapshot=data.snapshot(c,instant)
    observer=access.User("teacher","演示教师","teacher")
    a=dashboard.gradebook(c,observer)["learning"]
    b=dashboard.plans(c,observer)["learning"]
    assert a["id"]==b["id"]==snapshot["id"] and a["counts"]==b["counts"]==expected
    assert a["denominator"]==b["denominator"]==4
    def read(x,state):
        return dict(numerator=x["counts"][state],denominator=x["denominator"],digest=x["digest"],cutoff=x["cutoff"])
    records=[dict(id=f"{phase}-{i+1}",indicator=state,scope="四名模拟学员，同一班级与任务，按末轮",
              amended=phase=="after",source="隔离数据库，真实组卷、签发、复练、改判与两入口读取",phase=phase,
              assessment=read(a,state),tutor=read(b,state),expected=expected[state]) for i,state in enumerate(data.STATES)]
    return snapshot,records


def run():
    with database(Settings.read(),uuid4().hex) as engine,engine.begin() as c:
        bank.setup(c)
        qspec=dict(topics=["shift"],choice=0,number=1,proof=0,total=3)
        item=assessment.assign(c,"teacher",qspec,"一致性复放")
        q=assessment.items(c,item["selected"])[0]
        right=correct(q)
        wrong="模糊"
        def accept(person,answer,round_num=1):
            sid=assessment.receive(c,"teacher",item["id"],person,{q["id"]:answer},round_no=round_num)
            sub=assessment.latest(c,sid,lock=True)
            decision=assessment.check(q,answer)
            assessment.write(c,"teacher",sub,[decision],"模拟独立签发",True,True)
            return sid
        sid=accept("S01",wrong)
        accept("S02",wrong)
        accept("S02",right,2)
        third=accept("S03",wrong)
        plan=row(c,"SELECT id FROM practice WHERE submission_id=:s AND version=1",s=third)
        follow=assessment.unseen(c,"S03",q["topic"],q["kind"],[q["family"]])
        c.execute(text("UPDATE practice SET state='followup',followup_id=:q WHERE id=:id"),
                    dict(q=follow["id"],id=plan["id"]))
        tutor.interact(c,"demo",plan["id"],0,"hint")
        tutor.interact(c,"demo",plan["id"],1,"answer",correct(assessment.items(c,[follow["id"]])[0]))
        old,first=observe(c,"before",dict(zip(data.STATES,(1,0,1,1,1))))
        assert any(x["round"]==2 for x in old["people"])
        assessment.appeal(c,"S01",sid,1,"模拟学员提交清晰原图","S01")
        assessment.sign(c,"teacher",sid,1,"模拟教师核对原图与答案",{q["id"]+"/0":3})
        new,second=observe(c,"after",dict(zip(data.STATES,(1,0,0,1,2))))
        assert old["digest"]!=new["digest"]
        changes=[a["person"] for a,b in zip(old["people"],new["people"],strict=True) if a!=b]
        assert changes==["S01"]
        assert data.snapshot(c,old["cutoff"])["digest"]==old["digest"]
        for r in second:r["changed_people"]=changes
        return first+second


if __name__=="__main__":save("M06",run())
