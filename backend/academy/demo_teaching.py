"""Reproducible synthetic paper, signed review, hint, retest, appeal and amended snapshot."""
from __future__ import annotations
from datetime import datetime,timezone
import json

from . import bank,assessment as test,tutor,data
from .db import row,rows,connect
from .settings import Settings,ROOT
from .fixtures import seed
from .gateway import report_budget


def correct(q):
    a=q["answer"]
    if q["kind"]=="choice":return a["letter"]
    prefix=a["expr"]+"；" if q["kind"]=="proof" else ""
    return prefix+a["value"]+" "+a["unit"]


def run():
    settings=Settings.read()
    engine=connect(settings)
    with engine.begin() as c:
        seed(c)
        bank.setup(c)
    variant=bank.generate(engine)
    evidence={"variant":{k:variant[k] for k in ("prompt","answer","attributes")}}
    print("验算变式",variant["id"],variant["answer"],flush=True)
    label="三专题联合测验 · 基准 B"
    with engine.begin() as c:
        p=row(c,"SELECT * FROM paper WHERE name=:n",n=label)
        if not p:
            chosen=test.assign(c,"teacher",{},label,True)
            p=row(c,"SELECT * FROM paper WHERE id=:i",i=chosen["id"])
        qs=test.items(c,p["questions"])
        print("选题",p["questions"])
        proof=next(q for q in qs if q["kind"]=="proof")
        assert proof["topic"]=="conv"
        answers={q["id"]:correct(q) for q in qs}
        sid=test.receive(c,"S01",p["id"],"S01",{**answers,proof["id"]:"2+1；3 s"})
        # The alternative notation is mathematically correct, but the parser cannot certify it.
        equivalent="区间交集为 [0,"+proof["answer"]["value"]+"]；"+proof["answer"]["value"]+" s"
        other=test.receive(c,"S02",p["id"],"S02",{**answers,proof["id"]:equivalent})
        evidence["paper"]=p["questions"]
    for sub in (sid,other):
        graded=test.grade(engine,"teacher",sub,benchmark=True)
        print("初评",graded)
        with engine.begin() as c:
            record=test.latest(c,sub)
            if record["state"]=="review":
                assert not record["grade"]["final"]
                test.sign(c,"teacher",sub,record["version"],"模拟教师首次签分")
    with engine.begin() as c:
        rec=test.latest(c,sid)
        first=row(c,"SELECT * FROM practice WHERE submission_id=:s AND version=:v",s=sid,v=rec["version"])
        assert first and rec["grade"]["final"]
        assert all(x["suggested"] for d in rec["grade"]["decisions"] for x in d["steps"])
        plan=first["id"]
        evidence["first_grade"]=rec["grade"]["decisions"]
    tutor.explain(engine,settings,"demo",plan,benchmark=True)
    with engine.begin() as c:
        refresh_explanation(c,plan)
        info=tutor.describe(c,plan,"S01")
        if info["state"]=="followup" and info["seq"]==0:
            tutor.interact(c,"S01",plan,0,"draft","0-0","S01")
    # Simulate page disconnect. Subsequent actions reload state from PostgreSQL.
    with engine.begin() as c:
        info=tutor.describe(c,plan,"S01")
        if info["state"]=="followup":
            assert info["seq"]==1
            tutor.interact(c,"S01",plan,1,"hint","0-0","S01")
            tutor.interact(c,"S01",plan,2,"answer","0-0；0 s","S01")
            tutor.interact(c,"S01",plan,3,"hint","0-0；0 s","S01")
            q=test.items(c,[info["current"]["id"]])[0]
            success=tutor.interact(c,"S01",plan,4,"answer",correct(q),"S01")
            assert success["correct"] and not success["independent"]
        info=tutor.describe(c,plan,"S01")
        if info["state"]=="retest":
            q=test.items(c,[info["current"]["id"]])[0]
            success=tutor.interact(c,"S01",plan,info["seq"],"answer",correct(q),"S01")
            assert success["correct"] and success["independent"]
        info=tutor.describe(c,plan,"S01")
        assert info["state"]=="mastered",info["state"]
        questions=tutor.questions(c,tutor.require(c,plan))
        assert len({q["family"] for q in questions})==3
        evidence["diagnosis"]=info["diagnosis"]
        print("诊断",info["diagnosis"]["explanation"],info["diagnosis"].get("adopted"))
        assert info["diagnosis"]["adopted"]
        evidence["path"]=[q["family"] for q in questions]
        evidence["attempts"]=info["history"]
        print("私教",info["state"],evidence["path"])
    with engine.begin() as c:
        current=test.latest(c,other)
        if current["version"]==2:
            prior=data.snapshot(c,datetime.now(timezone.utc))
            test.appeal(c,"S02",other,2,"已写明交集的等价解法","S02")
            signed=test.sign(c,"teacher",other,2,"核实区间写法等价，补回方法分",{proof["id"]+"/0":3})
            assert signed["points"]==10
            assert not tutor.memory(c,"S02") or all(m["value"]["submission"]!=other for m in tutor.memory(c,"S02"))
            print("改判前",prior["counts"])
        previous=row(c,"SELECT * FROM practice WHERE submission_id=:s AND version=2",s=other)
        assert previous["state"]=="superseded"
        grades=rows(c,"SELECT version,points,reason,final,signed_by FROM grade WHERE submission_id=:s ORDER BY version",s=other)
        evidence["appeal"]=grades
        after=data.snapshot(c,datetime.now(timezone.utc))
        evidence["snapshot"]=[{k:v for k,v in r.items() if k!="paper"} for r in after["people"] if r["paper"]==str(p["id"])]
        print("改判后",evidence["snapshot"])
        assert [r["state"] for r in evidence["snapshot"]]==["提示后订正","独立答对","未交","未交"]
    (ROOT/"docs/evidence/teaching.json").write_text(json.dumps(evidence,default=str,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(report_budget())
    engine.dispose()


def refresh_explanation(c,plan):
    """Re-evaluate an existing synthetic receipt after a display policy change."""
    from sqlalchemy import text
    from psycopg.types.json import Jsonb
    from .db import audit
    p=tutor.require(c,plan,"S01",True)
    d=p["diagnosis"]
    if not d.get("adopted") and d.get("call"):
        rec=row(c,"""SELECT output->>'text' AS answer FROM call_receipt WHERE module='tutor'
            AND operation='first-error' AND id=:id AND prompt_version='v2' AND state='completed'""",id=d["call"])
        short=tutor.select_feedback(rec["answer"],d["topic"]) if rec else None
        if short:
            d.update(adopted=True,explanation=short)
            c.execute(text("UPDATE practice SET diagnosis=:d WHERE id=:id"),dict(d=Jsonb(d),id=plan))
            audit(c,"demo","tutor","explanation.recheck",plan,call=d["call"])


if __name__=="__main__": run()
