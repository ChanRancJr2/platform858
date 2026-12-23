"""Practice plans are derived only from issued grades. History is append-only."""
from __future__ import annotations

from typing import TypedDict
import json
import re
from psycopg.types.json import Jsonb
from sqlalchemy import text
from . import assessment, bank, jobs, search
from .db import row, rows, audit
from .fixtures import TOPICS, COURSE
from .gateway import TRIAL, call
from .content import verify_sources


def memory(c,person):
    return rows(c,"""SELECT key,value,updated_at FROM memory WHERE module='tutor'
        AND person=:p AND confirmed ORDER BY updated_at DESC""",p=person)


def sync(c,sub,version,decisions):
    """Atomic propagation of grade revisions to mistakes, plans and confirmed long-term memory."""
    person=sub["person"]
    c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:p,858))"),{"p":person})
    c.execute(text("""UPDATE practice SET state='superseded'
        WHERE submission_id=:sid AND version<:v AND state<>'superseded'"""),dict(sid=sub["id"],v=version))
    c.execute(text("""UPDATE memory SET confirmed=false,updated_at=clock_timestamp()
        WHERE person=:p AND module='tutor' AND value->>'submission'=:ref"""),dict(p=person,ref=str(sub["id"])))
    for d in decisions:
        missed=[x for x in d["steps"] if x["score"]<x["maximum"]]
        if not missed: continue
        q=assessment.items(c,[d["question"]])[0]
        original=sub["original"].get(q["id"],"")
        diagnosis=dict(first=missed[0]["label"],root=missed[0]["error"],
               propagated=[v["label"] for v in missed[1:]],
               quote=missed[0]["quote"],advice=missed[0]["advice"],family=q["family"],
               original=original,topic=q["topic"],location=q["attributes"]["location"],
               video=q["attributes"]["video"],step=missed[0]["start"])
        plan=row(c,"""INSERT INTO practice(person,submission_id,version,question_id,mistake,diagnosis)
             VALUES(:p,:s,:v,:q,:m,:d) RETURNING id""",
             p=person,s=sub["id"],v=version,q=q["id"],m=missed[0]["error"],d=Jsonb(diagnosis))
        value=dict(submission=str(sub["id"]),version=version,topic=q["topic"],family=q["family"],
                   mistake=missed[0]["error"],step=missed[0]["label"],plan=str(plan["id"]))
        c.execute(text("""INSERT INTO memory(module,person,key,value,confirmed) VALUES('tutor',:p,:key,:v,true)
          ON CONFLICT(module,person,key) DO UPDATE SET value=excluded.value,confirmed=true,
          updated_at=clock_timestamp()"""),dict(p=person,key=str(sub["id"])+"/"+q["id"],v=Jsonb(value)))
        audit(c,"assessment","tutor","plan.derived",plan["id"],
            version=version,question=q["id"])


def require(c,uid,person=None,lock=False):
    rec=row(c,"SELECT * FROM practice WHERE id=:id"+(" FOR UPDATE" if lock else ""),id=uid)
    if not rec or person and person!=rec["person"]:raise PermissionError("计划不可见")
    if rec["state"]=="superseded":raise jobs.Conflict("成绩已改判，原计划已撤销")
    return rec


def questions(c,rec):
    ids=[rec["question_id"]]+[rec[key] for key in ("followup_id","retest_id") if rec[key]]
    qs=assessment.items(c,ids)
    verify_sources(c,[q["source_id"] for q in qs],"tutor")
    return qs


def describe(c,uid,person=None):
    p=require(c,uid,person)
    # Never show an old explanation that predates the source-vs-problem guard.
    if p["diagnosis"].get("call") and (not p["diagnosis"].get("revision") or
            p["diagnosis"].get("local") and p["diagnosis"].get("revision")!="grounded-v3"):
        p["diagnosis"].update(explanation=p["diagnosis"]["advice"],adopted=False)
    qs=questions(c,p)
    p["question"]=assessment.public_item(qs[0])
    p["history"]=rows(c,"""SELECT seq,phase,question_id,draft,hint,message,correct,independent,created_at
        FROM attempt WHERE practice_id=:p ORDER BY seq""",p=uid)
    p["seq"]=len(p["history"])
    p["current"]=None
    if p["state"] in ("followup","retest"):
        active=p[p["state"]+"_id"]
        p["current"]=assessment.public_item(next(q for q in qs if q["id"]==active))
    for key in ("followup_id","retest_id"):p.pop(key)
    if p["diagnosis"].get("refs"):
        verify_sources(c,[r["id"] for r in p["diagnosis"]["refs"]],"tutor")
    return p


def valid_explanation(value,topic):
    keywords={"conv":("交集","端点","重叠","卷积"),"shift":("时移","移动","平移","左移","右移"),
              "sample":("采样","频率","带限","混叠")}
    return (12<=len(value)<=250 and not re.search(r"\d|https?://|讲义第|参考资料中|原信号应为",value)
            and any(k in value for k in keywords[topic]))


def select_feedback(raw,topic):
    # Preserve complete model-authored paragraphs, not fragments of a formula.
    choices=[raw.strip(),*[part.strip() for part in re.split(r"\n+",raw)]]
    return next((part for part in choices if valid_explanation(part,topic)),None)


def explain(engine,settings,actor,uid,person=None,*,benchmark=False,local=False):
    """Gather source locations and choose unseen practice. Never fall back to invented citations."""
    with engine.connect() as c:
        rec=require(c,uid,person)
        q=questions(c,rec)[0]
        if rec["state"] not in ("diagnosed","wait"):
            return {"plan":str(uid),"state":rec["state"],"reused":True}
    diagnosis=rec["diagnosis"]
    result=search.investigate(engine,settings,q["prompt"][:140]+" "+rec["mistake"],"tutor",q["family"])
    allowed=[v for v in result["hits"] if v["kind"] in ("note","video") and v["topic"]==q["topic"]]
    refs=[{k:v[k] for k in ("id","title","code","kind","revision","location")} for v in allowed]
    graph=result.get("graph",[])
    ready={"note","video"}<=set(r["kind"] for r in refs)
    engine_id=None
    if ready:
        teaching=diagnosis["advice"]+" 先检查「"+diagnosis["first"]+"」，再复核后续运算。"
        if benchmark:
            prompt=[dict(role="system",content="你是信号与系统私教。解释当前题目的首错造成的影响。"
                "讲义例题仅用于参考解题方法，例题和当前题目的参数完全不同，绝不把例题条件代入当前题目。"
                "只用中文文字说明方法与观察建议。禁止出现任何数字、例题数值、时间、页码和公式。"
                "不要给新题答案。只说可验证的问题，不对学生动机做假设。"),
                dict(role="user",content=json.dumps(dict(problem=q["prompt"],original=diagnosis["original"],
                    first=rec["mistake"],step=diagnosis["first"],propagated=diagnosis["propagated"],
                    checked_method=q["rubric"][0]["tip"],evidence=[v["text"] for v in allowed][:1]),ensure_ascii=False))]
            response=call(engine,module="tutor",task=TRIAL+"/diagnose",operation="first-error",
                         messages=prompt,max_tokens=360,actor=actor,version="v2")
            safe=select_feedback(response["text"],q["topic"])
            diagnosis["adopted"]=bool(safe)
            if safe:teaching=safe
            engine_id=response["id"]
        elif local:
            from .local_model import choose
            lesson=next(v for v in allowed if v["kind"]=="note")
            clip=next(v for v in allowed if v["kind"]=="video")
            choices=[prompt_for(q,1,None),
                     "先回看"+lesson["location"]+"，对照自己的「"+diagnosis["first"]+"」，标出漏用的条件。",
                     "回放 "+clip["location"]+"，在关键步骤前暂停，尝试自己写出下一步。"]
            response=choose(engine,actor,"tutor","plan/"+str(uid),"diagnosis",
                           "根据错误类型、原答和可查阅材料选择有帮助的第一步，优先给能具体操作的提示。",
                           dict(topic=TOPICS[q["topic"]],mistake=rec["mistake"],quote=diagnosis["quote"],
                                first=diagnosis["first"],advice=diagnosis["advice"],reference=lesson["text"]),
                           choices,version="grounded-local-3")
            diagnosis.update(adopted=True,local=True,selected_step=response["index"])
            teaching=diagnosis["advice"]+"\n"+response["selected"]
            engine_id=response["id"]
    else:
        teaching="缺少讲义页或录播时间码，请老师补充可查证的材料。"
    with engine.begin() as c:
        rec=require(c,uid,person,True)
        if rec["state"] not in ("diagnosed","wait"):return {"plan":str(uid),"state":rec["state"],"reused":True}
        c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:p,858))"),{"p":rec["person"]})
        questions(c,rec)
        if refs:verify_sources(c,[r["id"] for r in refs],"tutor",True)
        follow=None
        state="wait"
        if ready:
            follow=assessment.unseen(c,rec["person"],q["topic"],q["kind"],[q["family"]],preferred=q["difficulty"])
            if follow:state="followup"
            else:teaching+=" 当前没有可用的未见母题，已请求教师补题。"
        diagnosis.update(refs=refs,graph=graph,trace=result["trace"],rounds=result.get("rounds",[]),explanation=teaching,
                         revision="grounded-v3" if local else "method-v2",call=engine_id)
        c.execute(text("""UPDATE practice SET state=:s,diagnosis=:d,followup_id=:q WHERE id=:id"""),
                  dict(s=state,d=Jsonb(diagnosis),q=follow["id"] if follow else None,id=uid))
        audit(c,actor,"tutor","explain",uid,call=engine_id,state=state,sources=len(refs))
        return {"plan":str(uid),"state":state,"evidence":refs,"call":engine_id}


def prompt_for(q,level,last):
    topic=q["topic"]
    first={"conv":"先在纸上标出第一个矩形的左右端点，再写翻转、平移后第二个矩形的范围。",
           "sample":"先找最高普通频率，确认单位是 Hz 还是 kHz，暂时别代数字。",
           "shift":"把原区间左端点写在等号右侧，思考新信号的自变量必须等于几。"}
    second={"conv":"画出两段区间。左端点取两者较大值，右端点取两者较小值。相减后先检查符号。",
            "sample":"先写 fₛ = 2 fₘ 计算临界值。若要实际避开混叠，还需留出过渡带。",
            "shift":"对于 x(t−b)，若原左端点是 a，先解 t−b=a。再用平移前后宽度不变检查方向。"}
    if level==1:return first[topic]
    if level==2:return second[topic]
    if last and last.get("draft"):
        outcome=assessment.check(q,last["draft"])
        failure=next((x for x in outcome["steps"] if x["error"]),None)
        if failure:return "对照你刚才的「"+(failure["quote"] or "空缺步骤")+"」检查"+failure["label"]+"。"+failure["advice"]
    return "先列式 "+q["answer"]["step"]+"，再独立计算并补全单位。"


def feedback(c,actor,uid,seq,comment):
    p=require(c,uid,lock=True)
    if p["state"] not in ("teacher","revisit"):raise jobs.Conflict("当前无需教师跟进")
    counter=row(c,"SELECT count(*) AS n FROM attempt WHERE practice_id=:p",p=uid)
    if counter["n"]!=seq:raise jobs.Conflict("请先刷新学习进度")
    q=questions(c,p)[0]
    fresh=assessment.unseen(c,p["person"],q["topic"],q["kind"],[q["family"]],preferred=q["difficulty"])
    if not fresh:raise jobs.Conflict("本组未见题已用完，请先补充题库")
    c.execute(text("""INSERT INTO attempt(practice_id,seq,phase,question_id,hint,message,independent)
            VALUES(:id,:s,'teacher',:q,0,:message,false)"""),
            dict(id=uid,s=seq+1,q=p["question_id"],message=comment))
    c.execute(text("""UPDATE practice SET followup_id=:q,state='followup',retest_id=NULL WHERE id=:p"""),
              dict(q=fresh["id"],p=uid))
    audit(c,actor,"tutor","teacher.feedback",uid,seq=seq+1)
    return dict(state="followup",seq=seq+1)


class Dialog(TypedDict,total=False):
    level:int
    message:str
    correct:bool|None
    independent:bool
    stage:str
    retest:str|None


def interact(c,actor,uid,seq,action,draft="",person=None):
    from langgraph.graph import StateGraph,START,END
    p=require(c,uid,person,True)
    phase=p["state"]
    if phase not in ("followup","retest"): raise jobs.Conflict("本轮练习尚未开始或已经结束")
    if action not in ("hint","answer","draft","handoff"): raise ValueError("未知练习动作")
    if action=="answer" and not draft.strip(): raise jobs.Conflict("请填写作答")
    if len(draft)>480:raise jobs.Conflict("作答过长")
    if action=="hint" and phase=="retest":raise jobs.Conflict("独立复测不能提示，请作答或交老师")
    history=rows(c,"SELECT * FROM attempt WHERE practice_id=:p ORDER BY seq",p=uid)
    if seq!=len(history):raise jobs.Conflict("练习进度已变化，请刷新后继续")
    previous=[a for a in history if a["phase"]==phase and a["question_id"]==p[phase+"_id"]]
    q=next(q for q in questions(c,p) if q["id"]==p[phase+"_id"])
    level=max((a["hint"] for a in previous),default=0)
    last=next((a for a in reversed(previous) if a["draft"]),None)
    prior_answers=sum(a["correct"] is not None for a in previous)

    def route(state):
        return dict(level=level,correct=None,stage=phase,independent=False,retest=p["retest_id"])

    def hint(state):
        tier=min(level+1,3)
        return dict(level=tier,message=prompt_for(q,tier,{"draft":draft} if draft else last))

    def answer(state):
        result=assessment.check(q,draft)
        ok=result["points"]==q["points"] and not result["flags"]
        independent=level==0 and prior_answers==0
        if result["flags"]:return dict(stage="teacher",message="这份解法需要老师核对，已转交。")
        if phase=="retest":
            return dict(correct=ok,independent=independent,stage="mastered" if ok else "revisit",
                 message="未见题首答正确，完成独立复测。" if ok else "本次复测未通过，已加入下轮复习。")
        if not ok:
            return dict(correct=False,independent=independent,stage="teacher" if prior_answers>=3 else phase,
                message="已保留四次尝试，转教师讲解。" if prior_answers>=3 else
                     "请再核一下"+next(x["label"] for x in result["steps"] if x["error"])+"，可以修改草稿或查看下一层提示。")
        c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:p,858))"),{"p":p["person"]})
        fresh=assessment.unseen(c,p["person"],q["topic"],q["kind"],[q["family"]],preferred=q["difficulty"])
        if not fresh:return dict(correct=True,independent=independent,stage="teacher",message="复练已通过，请老师补充未见复测题。")
        return dict(correct=True,independent=independent,stage="retest",retest=fresh["id"],
             message=("提示后订正" if level else "复练正确")+"。组卷系统已换母题，下一题独立作答。")

    def other(state):
        if action=="handoff":return dict(stage="teacher",message="原题、尝试和提示记录已一并交给教师。")
        return dict(message="草稿已保存，下次从这里继续。")

    graph=StateGraph(Dialog)
    graph.add_node("route",route)
    graph.add_edge(START,"route")
    for name,fn in [("hint",hint),("answer",answer),("record",other)]:
        graph.add_node(name,fn)
        graph.add_edge(name,END)
    graph.add_conditional_edges("route",lambda _:action if action in ("hint","answer") else "record",
                                 {"hint":"hint","answer":"answer","record":"record"})
    outcome=graph.compile().invoke({})
    c.execute(text("""INSERT INTO attempt(practice_id,seq,phase,question_id,draft,hint,message,correct,independent)
        VALUES(:id,:seq,:phase,:q,:draft,:level,:message,:correct,:independent)"""),
        dict(id=uid,seq=seq+1,phase=phase,q=q["id"],draft=draft,**{k:outcome[k] for k in ("level","message","correct","independent")}))
    c.execute(text("UPDATE practice SET state=:stage,retest_id=:q WHERE id=:id"),
              dict(stage=outcome["stage"],q=outcome["retest"],id=uid))
    audit(c,actor,"tutor","attempt."+action,uid,phase=phase,seq=seq+1,level=outcome["level"])
    return dict(seq=seq+1,state=outcome["stage"],message=outcome["message"],correct=outcome["correct"],
                independent=outcome["independent"],hint=outcome["level"])
