"""Operator briefs, parallel channel agents, immutable editions and simulated receipts."""
from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime,timezone
import json
import os
import re
from typing import TypedDict
from uuid import UUID,uuid4

from psycopg.types.json import Jsonb
from pydantic import BaseModel,Field,ConfigDict
from sqlalchemy import text

from . import jobs,protocols,render
from .data import group_stats,performance
from .db import row,rows,audit
from .fixtures import COURSE,TOPICS,DATASET,YEAR,fingerprint,put_source
from .gateway import call,TRIAL

CHANNELS={"wechat":"微信公众号","zhihu":"知乎","red":"小红书","bili":"哔哩哔哩","douyin":"抖音"}
STYLES={"wechat":"课程长文。body 字段要求至少 380 字，分五段，每段 80 至 110 字。"
                 "用导语、读条件、分步推导、排除误解和自测清单五个小标题，用换行隔开，不能只写摘要",
        "zhihu":"开头提出疑问，先给结论，再推导并澄清误区，约 210 字",
        "red":"分成三张知识图卡，每张有一个清晰动作，给简短的配文",
        "bili":"横版教学视频解说，先示范再解释，给三段脚本",
        "douyin":"竖版短视频，用一个常见错误开场，三句连贯的旁白"}


class Card(BaseModel):
    title:str=Field(min_length=1,max_length=36)
    text:str=Field(min_length=1,max_length=120)


class Draft(BaseModel):
    title:str=Field(min_length=1,max_length=60)
    body:str=Field(min_length=10,max_length=2400)
    cards:list[Card]=Field(min_length=2,max_length=4)


class Production(TypedDict,total=False):
    brief:dict
    packet:dict
    candidates:dict
    failures:dict
    published:dict


def options(c,works=None):
    concerns=group_stats(c)
    outcomes=rows(c,"""SELECT facts->>'concern' AS concern,count(*) AS total FROM thread
                   WHERE facts->>'concern' IS NOT NULL AND NOT EXISTS (
                   SELECT 1 FROM booking b WHERE b.thread_id=thread.id AND b.confirmed_at IS NOT NULL)
                   GROUP BY facts->>'concern'""")
    missed=rows(c,"""SELECT q.topic,p.mistake,count(*) AS total FROM practice p
              JOIN question q ON q.id=p.question_id WHERE p.state<>'superseded'
              GROUP BY q.topic,p.mistake ORDER BY total DESC""")
    if works is None:works=performance(c)
    proposals=[]
    for topic,(title,*_) in COURSE.items():
        tag={"conv":"基础薄弱","sample":"时间安排","shift":"课后指导"}[topic]
        concern=max((x for x in concerns if x["concern"]==tag),key=lambda x:x["total"]+x["nearby"],
                    default=dict(stage="基础阶段",total=0,nearby=0))
        feedback=sum(x["total"] for x in outcomes if x["concern"]==tag)
        mistakes=sum(x["total"] for x in missed if x["topic"]==topic)
        traffic=sum(x["qualified"] for x in works if x["topic"]==topic)
        proposals.append(dict(topic=topic,headline=title,stage=concern["stage"],concern=tag,
           audience={"conv":"第一次学卷积的同学","sample":"晚上备考的在职考生","shift":"常把移动方向看反的同学"}[topic],
           aim={"conv":"试看端点与重叠区间演示","sample":"领取一周学习计划","shift":"独立完成一道换题练习"}[topic],
           reason=f"{concern['total']} 个同类咨询，合并 {concern['nearby']} 条近似问法 · {feedback} 条待解决顾虑 · {mistakes} 次关联错因 · 作品带来 {traffic} 位有效咨询",
           score=concern["total"]+concern["nearby"]+feedback*2+mistakes+traffic))
    return sorted(proposals,key=lambda r:-r["score"])


def create(c,actor,payload,key):
    topic=payload["topic"]
    proposal=next(p for p in options(c) if p["topic"]==topic)
    new={k:payload.get(k) or proposal[k] for k in ("headline","audience","aim")}
    pid=uuid4()
    # The request key is scoped to the operator. Business records and the job commit together.
    c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,13))"),{"key":key})
    old=row(c,"SELECT id,input FROM job WHERE module='content' AND actor=:actor AND kind='production' AND business_key=:k",actor=actor,k=key)
    if old:
        if old["input"]["request"]!=fingerprint(payload): raise jobs.Conflict("简报已变化，请重新提交")
        return dict(project=old["input"]["project"],job=str(old["id"]))
    if sid:=payload.get("source_id"):
        source=row(c,"""SELECT id::text,code,name,revision FROM source s
             WHERE id=:sid AND topic=:topic AND kind='note' AND active AND 'content'=ANY(permitted)
             AND cohort=:year AND course='858' AND attributes->>'imported'='true'
             AND EXISTS (SELECT 1 FROM chunk WHERE source_id=s.id AND embedding IS NOT NULL)
             FOR SHARE""",sid=sid,topic=topic,year=YEAR)
        if not source: raise jobs.Conflict("所选讲义已更新或尚未完成索引，请刷新计划")
        if payload.get("mode")!="slides": raise jobs.Conflict("导入讲义没有配套录播，请选择图卡配音")
        proposal["source"]=dict(source)
    c.execute(text("""INSERT INTO project(id,topic,headline,audience,aim,evidence,author)
       VALUES(:id,:t,:headline,:audience,:aim,:e,:a)"""),dict(id=pid,t=topic,e=Jsonb(proposal),a=actor,**new))
    for channel in CHANNELS:
        c.execute(text("INSERT INTO work(project_id,channel) VALUES (:p,:ch)"),dict(p=pid,ch=channel))
    job=jobs.submit(c,actor,"content","production",key,
                    dict(project=str(pid),request=fingerprint(payload),mode=payload.get("mode","recording")))
    return dict(project=str(pid),job=job)


def local_draft(ch,brief,lead=None):
    title=brief["headline"]
    text=brief["fact"].strip()
    if not text:raise ValueError("讲义内容为空")
    sentences=[s.strip() for s in re.split(r"(?<=[。！？；])|\n+",text) if s.strip()]
    intro=lead or "这份讲解面向"+brief["audience"]+"。"
    highlights=[s for s in sentences if len(s)<=90]
    if len(highlights)>=3:
        plan=list(zip(["01 先读条件","02 算清关键一步","03 换个角度检查"],highlights[:3],strict=True))
    else:
        plan=[("01 学习目标",intro),("02 讲义要点",highlights[0] if highlights else title),
              ("03 复习提示",highlights[1] if len(highlights)>1 else brief["aim"])]
    cards=[{"title":t,"text":body} for t,body in plan]
    heading=title.rstrip("？?")
    detail=("\n\n推导关键一步\n"+"".join(sentences[1:])) if len(sentences)>1 else ""
    bodies={"wechat":intro+"\n\n从已知条件开始\n"+sentences[0]+detail+
                  "\n\n复习时，请遮住结果，先用自己的话复述条件，再对照讲义逐步核验。"+
                  "\n\n回看位置\n"+brief.get("page","配套讲义"),
            "zhihu":heading+"？\n\n"+intro+"\n\n"+text+"\n\n可回看"+brief.get("page","配套讲义")+"，核对每一步使用的条件。",
            "red":intro+"\n\n"+"\n".join(card["text"] for card in cards),
            "bili":intro+"\n\n"+"\n".join(c["title"]+"　"+c["text"] for c in cards),
            "douyin":intro+"\n"+text}
    body=bodies[ch]+"\n\n"+brief["aim"]
    if len(body)>2400:body=intro+"\n\n"+text+"\n\n"+brief["aim"]
    return dict(title={"zhihu":"如何理解"+title+"？","red":"3 步看懂 · "+title,
            "bili":"板书精讲｜"+title,"douyin":"别再弄错 · "+title}.get(ch,title),
            body=body,cards=cards,origin="资料编排")


def local_write(run,ch,brief):
    from .local_model import generate
    focus=TOPICS[brief["topic"]]
    prompts=[dict(role="system",content="你是课程编辑。根据读者的学习场景写一句中文开场白，提出复习方向。"
                  "最多三十字，必须提到主题，不用数字，不写计算过程或标题，直接输出一句话。"),
             dict(role="user",content=f"平台为{CHANNELS[ch]}，主题为{focus}，读者为{brief['audience']}。")]
    r=generate(run.engine,run.actor,"content",str(run.item["id"]),"lead-"+ch,prompts,
               version="lead-local-2",max_tokens=44)
    lead=re.split(r"(?<=[。！？])|\n",r["text"].strip())[0].strip(" “ ”")
    vocab={"sample":"采样|频谱|混叠","shift":"时移|平移|移动|波形","conv":"卷积|重叠|端点"}
    valid=(10<=len(lead)<=40 and lead.endswith(("。","？","！")) and re.search(vocab[brief["topic"]],lead)
           and not re.search(r"\d|[=<>#*]|保过|独家|百分|保证|https?://|请输出|以下是|导语|平台|职考|加油",lead))
    draft=local_draft(ch,brief,lead if valid else None)
    draft.update(origin="本机 Qwen 导语 + 讲义" if valid else "讲义编排 · 导语未采用",call=r["id"])
    return draft


def write(run,ch,brief):
    if os.getenv("ACADEMY_CLOUD_BATCH")!=TRIAL or not brief.get("benchmark"):
        return local_write(run,ch,brief)
    from langchain_core.prompts import ChatPromptTemplate
    prompt=ChatPromptTemplate.from_messages([
      ("system","你是 858《信号与系统》编辑。只用给定事实，不编造价格成绩或链接。严格输出 JSON，"
       "字段为 title、body、cards。cards 恰好三个对象，每个含 title 和 text，每个 text 为能单独读懂的 20 到 48 字中文讲解。"
       "标点用中文，公式采用纯文本。"),
      ("human","制作{channel}的{style}。题目为{title}，面向{audience}。希望读者{aim}。事实为{fact}")])
    msgs=prompt.format_messages(channel=CHANNELS[ch],style=STYLES[ch],title=brief["headline"],
                       audience=brief["audience"],aim=brief["aim"],fact=brief["fact"])
    packet=[dict(role="system" if m.type=="system" else "user",content=m.content) for m in msgs]
    resp=call(run.engine,module="content",task=TRIAL+"/production/"+brief["topic"],
              operation="draft-"+ch,messages=packet,json_output=True,max_tokens=1350,actor=run.actor)
    draft=Draft.model_validate_json(resp["text"])
    result=dict(**draft.model_dump(),origin="Qwen",call=resp["id"])
    if ch=="wechat" and len(result["body"])<280:
        result["body"]+="\n\n回到讲义逐步核对\n"+brief["fact"]+"\n\n"+"\n\n".join(
            v.title+"\n"+v.text for v in draft.cards)
        result["origin"]="Qwen + 讲义编排"
    return result


def proofread(candidate):
    validated=Draft.model_validate(candidate)
    copy=validated.title+" "+validated.body+" "+" ".join(x.title+" "+x.text for x in validated.cards)
    if re.search(r"保证录取|保过|百分之百|https?://",copy):raise ValueError("不当宣传")
    return validated


def finalize(candidate,aim):
    """Fit formulas in a card without cutting a sentence or losing a unit."""
    copy={**candidate,"cards":[dict(card) for card in candidate["cards"]]}
    for card in copy["cards"]:
        if len(card["text"])>48:
            card["text"]=re.sub(r"\s*([=+<>×÷/])\s*",r"\1",card["text"])
    if aim and aim not in copy["body"]:
        copy["body"]=copy["body"].rstrip()+"\n\n"+aim.strip().rstrip("。")+"。"
    proofread(copy)
    return copy


def verify_sources(c,ids,module="content",lock=False):
    if not ids: raise PermissionError("没有可用来源")
    found=rows(c,"""SELECT id FROM source WHERE id=ANY(CAST(:ids AS uuid[]))
                  AND active AND :m=ANY(permitted)""" + (" FOR SHARE" if lock else ""),ids=ids,m=module)
    if {str(r["id"]) for r in found}!=set(map(str,ids)): raise PermissionError("资料已撤权或过期")


def commit_work(run,work,candidate,packet,mode,*,changed=None):
    channel=work["channel"]
    previous=work.get("files")
    target=work["revision"]+1
    assets=packet["sources"]
    cards=[dict(title=x["title"],text=x["text"],source=packet["page"]) for x in candidate["cards"]]
    with run.engine.begin() as c:
        jobs.locked(c,run.item)
        verify_sources(c,assets)
    files=render.produce(work["id"],target,channel,CHANNELS[channel],packet["topic"],
        candidate["title"],candidate["body"],cards,mode,previous,changed)
    signature=fingerprint([candidate["title"],candidate["body"],cards,assets,files])
    with run.engine.begin() as c:
        jobs.locked(c,run.item)
        verify_sources(c,assets,lock=True)
        update=row(c,"""UPDATE work SET revision=revision+1,status='review'
             WHERE id=:id AND revision=:old RETURNING revision""",id=work["id"],old=work["revision"])
        if not update: raise jobs.Conflict("当前稿件已有新版")
        c.execute(text("""INSERT INTO edition(work_id,revision,title,body,storyboard,sources,files,author,digest)
               VALUES(:id,:v,:title,:body,:cards,CAST(:sources AS uuid[]),:files,:a,:hash)"""),
               dict(id=work["id"],v=target,title=candidate["title"],body=candidate["body"],
               cards=Jsonb(cards),sources=assets,files=Jsonb(files),a=run.actor,hash=signature))
        audit(c,run.actor,"content","work.edit" if previous else "work.created",work["id"],
              revision=target,channel=channel,engine=candidate.get("origin","人工修订"),
              message=candidate.get("message_id"),reply=candidate.get("reply_id"),call=candidate.get("call"))
        jobs.emit(c,run.item["id"],CHANNELS[channel]+" · 版本 "+str(target),"completed")
    return dict(id=str(work["id"]),revision=target,digest=signature)


def production(run,payload):
    from langgraph.graph import StateGraph,START,END
    scope=payload["project"]
    with run.engine.connect() as c:
        project=row(c,"SELECT * FROM project WHERE id=:p",p=scope)
        works=rows(c,"SELECT * FROM work WHERE project_id=:p AND revision=0 ORDER BY channel",p=scope)
    if not works: return {"project":scope,"already_complete":True}
    channels=[w["channel"] for w in works]
    topic=project["topic"]
    revision=project["revision"]

    def plan(state):
        run.update("选题与制作简报",channels=channels)
        brief={k:project[k] for k in ["topic","headline","audience","aim"]}
        brief["benchmark"]=bool(payload.get("benchmark",False))
        return {"brief":brief}

    def gather(state):
        brief=state["brief"]
        pin=project["evidence"].get("source")
        dep=[brief["topic"],YEAR,payload["mode"]]
        if pin:dep.append(pin["id"])
        packet=run.saved(scope,"取材",revision,dep)
        if packet:
            with run.engine.connect() as c: verify_sources(c,packet["sources"])
        else:
            run.update("通过 MCP 检索讲义与录播")
            codes=[pin["code"]] if pin else [topic+"-note",topic+"-clip"]
            query=TOPICS[topic]+" "+(pin["name"] if pin else COURSE[topic][0])
            trace=protocols.mcp(run.engine,run.settings,run.actor,"content","search_handouts",
                                {"question":query,"cohort":YEAR,"codes":codes})
            assets=[x for x in trace["rows"] if x["topic"]==topic and x["kind"] in ("note","video")]
            note=next((x for x in assets if x["kind"]=="note"),None)
            if not note: raise jobs.Conflict("缺少获准讲义")
            if pin and note["id"]!=pin["id"]: raise jobs.Conflict("所选讲义已更新，请按新版创建计划")
            if payload["mode"]=="slides": assets=[note]
            if payload["mode"]=="recording" and not any(a["kind"]=="video" for a in assets):
                raise jobs.Conflict("缺少获准录播")
            packet=dict(topic=topic,fact=note["text"],page=note["location"],sources=[a["id"] for a in assets],
                        locations=[a["location"] for a in assets],tool=trace["call_id"])
            run.save(scope,"取材",revision,dep,packet)
        return {"packet":packet,"brief":{**brief,**packet}}

    def dispatch(state):
        brief=state["brief"]
        outputs={}
        need=[]
        for ch in channels:
            cached=run.saved(scope,"制作."+ch,revision,brief)
            if cached: outputs[ch]=cached
            else: need.append(ch)
        errors={}
        if need:
            run.update("Supervisor 并行分派",channels=need,protocol="A2A")
            delivered=asyncio.run(protocols.parallel(need,brief,lambda ch,b:write(run,ch,b)))
            for ch,value in delivered.items():
                if isinstance(value,Exception):
                    errors[ch]=type(value).__name__
                else: outputs[ch]=run.save(scope,"制作."+ch,revision,brief,value)
        return {"candidates":outputs,"failures":errors}

    def proof(state):
        errors=dict(state["failures"])
        outputs={}
        run.update("核查出处与稿件结构")
        for ch,candidate in state["candidates"].items():
            try:
                outputs[ch]=finalize(candidate,project["aim"])
            except ValueError: errors[ch]="校对未通过"
        return {"candidates":outputs,"failures":errors}

    def compose(state):
        made={}
        failed=dict(state["failures"])
        for work in works:
            ch=work["channel"]
            if ch not in state["candidates"]:continue
            try:
                run.update("正在渲染 · "+CHANNELS[ch])
                made[ch]=commit_work(run,work,state["candidates"][ch],state["packet"],payload["mode"])
            except (jobs.LostLease,PermissionError):
                raise
            except Exception as exc:
                import traceback
                traceback.print_exc()
                failed[ch]=type(exc).__name__
        return {"published":made,"failures":failed}

    workflow=StateGraph(Production)
    last=START
    for action in (plan,gather,dispatch,proof,compose):
        workflow.add_node(action.__name__,action)
        workflow.add_edge(last,action.__name__)
        last=action.__name__
    workflow.add_edge(last,END)
    result=workflow.compile().invoke({})
    if result["failures"]:
        errors="、".join(CHANNELS[ch]+" "+reason for ch,reason in result["failures"].items())
        raise jobs.Conflict("单独重试未完成渠道 · "+errors)
    return {"project":scope,"works":result["published"]}


def work_detail(c,uid,revision=None):
    work=row(c,"""SELECT w.id,w.channel,w.status,w.revision AS current_revision,w.published_revision,w.views,
         e.revision,e.title,e.body,e.storyboard,e.files,e.digest,e.sources,p.topic,w.project_id
         FROM work w JOIN project p ON p.id=w.project_id
         JOIN edition e ON e.work_id=w.id AND e.revision=coalesce(:ver,w.revision) WHERE w.id=:id""",id=uid,ver=revision)
    if not work: raise jobs.Conflict("尚无成品")
    verify_sources(c,work["sources"])
    work["evidence"]=rows(c,"SELECT name,location,kind,revision FROM source WHERE id=ANY(:ids)",ids=work["sources"])
    return work


def edit(run,payload):
    with run.engine.connect() as c: work=work_detail(c,payload["id"])
    if work["revision"]!=payload["revision"]: raise jobs.Conflict("请重新读取最新稿件")
    base=dict(title=work["title"],body=work["body"],cards=work["storyboard"])
    for key in ("title","body"):
        if payload.get(key): base[key]=payload[key]
    changed=payload.get("card")
    if changed is not None:
        if changed<0 or changed>=len(base["cards"]) or not payload.get("text"):raise jobs.Conflict("卡片内容不完整")
        base["cards"][changed]["text"]=payload["text"]
    packet=dict(topic=work["topic"],page=work["storyboard"][0]["source"],sources=list(map(str,work["sources"])))
    draft=Draft.model_validate(base).model_dump()
    return commit_work(run,work,draft,packet,"slides",changed=changed)


def publish(c,actor,work_id,revision,views,at=None):
    item=work_detail(c,work_id)
    verify_sources(c,item["sources"],lock=True)
    if item["revision"]!=revision: raise jobs.Conflict("只能审批当前版本")
    if item["published_revision"]==revision:
        return row(c,"SELECT receipt,views FROM work WHERE id=:id",id=work_id)
    receipt="SIM-"+fingerprint([str(work_id),revision,item["digest"]])[:12].upper()
    changed=row(c,"""UPDATE work SET status='published',published_revision=revision,receipt=:ref,
           published_at=coalesce(:at,clock_timestamp()),views=:views WHERE id=:id AND revision=:v
           AND published_revision IS DISTINCT FROM revision RETURNING receipt,views""",
           ref=receipt,id=work_id,views=views,at=at,v=revision)
    if not changed: raise jobs.Conflict("该版本已被处理")
    code="work-"+str(work_id)
    c.execute(text("UPDATE source SET active=false WHERE code=:code"),dict(code=code))
    put_source(c,code,item["topic"],"work",item["title"],item["body"],CHANNELS[item["channel"]]+" · "+receipt,
               revision=revision,permitted=["admissions","content","data","platform"],
               attributes={"work":str(work_id),"sources":list(map(str,item["sources"])),"lesson":item["topic"]})
    audit(c,actor,"content","work.approve",str(work_id),receipt=receipt,revision=revision)
    return changed
