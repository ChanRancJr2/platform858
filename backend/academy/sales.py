"""Local WeCom simulator. Inbound ordering, sales decisions, safe dispatch and settlement."""
from __future__ import annotations

from collections import Counter

from datetime import datetime,timezone,timedelta
from typing import TypedDict
from uuid import uuid4
import json
import os
import re

from psycopg.types.json import Jsonb
from redis import Redis,RedisError
from sqlalchemy import text

from . import jobs,protocols
from .content import verify_sources
from .db import row,rows,audit
from .data import cases_for
from .fixtures import YEAR,DAY,offers,fingerprint
from .gateway import call,TRIAL
from .inference import media_text


def new_thread(c,person,channel="unknown",work=None,at=None):
    if work:
        approved=row(c,"""SELECT w.channel,w.published_revision,e.sources FROM work w JOIN edition e
                ON e.work_id=w.id AND e.revision=w.published_revision WHERE w.id=:w""",w=work)
        if not approved: raise jobs.Conflict("请选择已审定作品")
        verify_sources(c,approved["sources"])
        channel=approved["channel"]
    elif channel not in ("referral","unknown"):
        raise ValueError("渠道须有作品凭据")
    record=row(c,"""INSERT INTO thread(person,cohort,channel,work_id,opened_at)
           VALUES(:p,:y,:ch,:w,coalesce(:at,clock_timestamp())) ON CONFLICT (person,cohort)
           DO UPDATE SET person=excluded.person RETURNING id""",p=person,y=YEAR,ch=channel,w=work,at=at)
    return str(record["id"])


def incoming(c,tid,external_id,*,message=None,clip=None,at=None):
    if bool(message)==bool(clip): raise ValueError("消息需要文本或语音")
    thread=row(c,"SELECT latest FROM thread WHERE id=:id FOR UPDATE",id=tid)
    if not thread: raise jobs.Conflict("找不到会话")
    old=row(c,"SELECT seq,thread_id,content,clip FROM inbound WHERE external_id=:ex",ex=external_id)
    if old:
        if str(old["thread_id"])!=str(tid) or old["clip"]!=clip or (not clip and old["content"]!=message):
            raise jobs.Conflict("消息 ID 与历史内容冲突")
        return {"seq":old["seq"],"duplicate":True}
    seq=thread["latest"]+1
    c.execute(text("""INSERT INTO inbound(thread_id,seq,external_id,at,kind,content,clip)
         VALUES(:id,:seq,:ex,coalesce(:at,clock_timestamp()),:kind,:txt,:clip)"""),
         dict(id=tid,seq=seq,ex=external_id,at=at,kind="voice" if clip else "text",txt=message,clip=clip))
    c.execute(text("UPDATE thread SET latest=:seq WHERE id=:id"),dict(seq=seq,id=tid))
    return {"seq":seq,"duplicate":False}


def transcription(c,tid,seq,transcript):
    if not transcript.strip(): raise jobs.Conflict("语音没有识别到文字")
    c.execute(text("""UPDATE inbound SET content=:v WHERE thread_id=:id AND seq=:seq
                AND kind='voice' AND content IS NULL"""),dict(id=tid,seq=seq,v=transcript))


def read(c,tid):
    topic=row(c,"SELECT * FROM thread WHERE id=:id",id=tid)
    if topic is None: raise jobs.Conflict("未找到会话")
    messages=rows(c,"""SELECT seq,at,kind,content,clip FROM inbound
                     WHERE thread_id=:id ORDER BY seq""",id=tid)
    responses=rows(c,"""SELECT through,at,body,attachments,facts,receipt,tools FROM outbound
                      WHERE thread_id=:id ORDER BY through""",id=tid)
    orders=rows(c,"""SELECT b.id,b.cohort,b.group_code,b.confirmed_at,
      coalesce(sum(CASE WHEN p.refund_of IS NULL THEN p.cents ELSE -p.cents END),0) AS net,
      coalesce(jsonb_agg(jsonb_build_object('id',p.receipt,'amount',p.cents,'refund_of',p.refund_of)
        ORDER BY p.verified_at) FILTER (WHERE p.receipt IS NOT NULL),'[]') AS ledger
      FROM booking b LEFT JOIN payment p ON p.booking_id=b.id WHERE b.thread_id=:id GROUP BY b.id""",id=tid)
    return {**topic,"messages":messages,"replies":responses,"bookings":orders}


def concern(line):
    for key,pat in [
        ("课后指导","做不|不会做|答疑|批改|课后|推导|选方法"),
        ("时间安排","在职|上班|晚上|周末|回放|跟不上|没时间"),
        ("基础薄弱","基础(?!班)|试听|听课|入门|听不|样章"),
        ("预算","预算|费用|价格|学费|便宜|多少钱|优惠"),
    ]:
        if re.search(pat,line): return key
    return ""


def extract(previous,messages):
    facts=dict(previous)
    line=" ".join(m["content"] for m in messages)
    facts["current_concern"]=concern(line)
    facts["concern"]=facts["current_concern"] or previous.get("concern","待核实")
    facts["asks_join"]=bool(re.search("想报名|要报名|怎么报名|确认报|报名入口|就报|直接报名",line))
    facts["difficulty"]=bool(re.search("做不|不会做|不会选",line))
    facts["needs_price"]=bool(re.search("多少钱|学费|价格|预算|费用|优惠|各班|对比|批改",line))
    facts["wants_trial"]=bool(re.search("试听|先听|入门|样章",line))
    if re.search("上班|在职",line):facts["employment"]="在职"
    if re.search("晚上|夜间",line):facts["available"]="晚间"
    if "周末" in line:facts["available"]="周末"
    if re.search("基础(差|弱|薄弱|不好)|零基础",line):facts["level"]="基础薄弱"
    if re.search("推导|中途",line):facts["obstacle"]="推导中断"
    if "方法" in line and not re.search("中途|推导",line):facts["obstacle"]="选择方法"
    normalized=line.replace("一千二百","1200").replace("一千五百","1500").replace("两千","2000")
    # A referenced fee (especially a past promotion) is not necessarily a spending limit.
    money=re.findall(r"(?:预算|最多|不超|只有|降到|带了|改成|改为)\D{0,6}(\d{3,5})(?!\d|年|届)",normalized)
    if money:facts["budget"]=int(money[-1])
    elif re.fullmatch(r"\s*\d{3,5}\s*(?:元|块)[。！]?\s*",normalized):
        facts["budget"]=int(re.search(r"\d+",normalized)[0])
    cohort=re.findall(r"(20\d{2})\s*[届年]",line)
    if cohort: facts["cohort"]=int(cohort[-1])
    for code,keyword in (("starter","基础班"),("plus","强化班"),("mentor","督学班")):
        if keyword in line:facts["group"]=code
    return facts


def decide(facts):
    if facts.get("cohort",YEAR)!=YEAR: return "cohort"
    if facts["asks_join"]: return "join" if facts.get("group") and facts.get("cohort") else "confirm"
    if facts["difficulty"] and not facts.get("obstacle"):return "clarify"
    if facts["needs_price"] or facts.get("obstacle"):return "compare"
    if facts["concern"] in {"时间安排","基础薄弱"} or facts["wants_trial"]: return "trial"
    return "ask"


PRICE_TOOL={"type":"function","function":{"name":"lookup_price",
   "description":"查询指定届别的有效课程价格、批改次数和回看期限。",
   "parameters":{"type":"object","properties":{"cohort":{"type":"integer"}},"required":["cohort"]}}}


def invoke_price(engine,settings,actor,ctx,benchmark):
    params=dict(cohort=ctx["facts"].get("cohort",YEAR))
    info=[]
    if benchmark:
        request=[{"role":"system","content":"你是招生顾问。学费、回放和服务必须通过 lookup_price 获取。默认 2027 届。请立即调用工具查价。"},
                 {"role":"user","content":ctx["line"]}]
        response=call(engine,module="admissions",task=TRIAL+"/chat/"+str(ctx["seq"]),operation="choose-price",
                      messages=request,tools=[PRICE_TOOL],max_tokens=140,actor=actor)
        if not response["tools"]:raise jobs.Conflict("模型未调用当期班型接口")
        proposal=response["tools"][0]
        if proposal["name"]!="lookup_price" or json.loads(proposal["arguments"])!=params:
            raise jobs.Conflict("工具参数与当前会话不符")
        info.append({"type":"Function Calling","id":response["id"]})
    result=protocols.mcp(engine,settings,actor,"admissions","lookup_price",params)
    info.append({"type":"MCP","tool":result["tool"],"id":result["call_id"]})
    return result["rows"],info


def choose_assets(c,facts,topic,query):
    wanted=[]
    if facts["concern"]=="时间安排" or facts.get("employment")=="在职": wanted.append("weekly")
    if facts["wants_trial"] or facts["concern"]=="基础薄弱":
        wanted.extend(["conv-clip","conv-note","feedback"])
    if "成绩" in query:wanted.append("score")
    if topic.get("work_id"):wanted.append("work-"+str(topic["work_id"]))
    selected=[]
    for code in wanted:
        if code in facts.get("sent",[]) and "再发" not in query: continue
        item=row(c,"""SELECT id::text AS id,code,revision,kind,name,location,attributes FROM source
          WHERE code=:v AND cohort=:cohort AND active AND 'admissions'=ANY(permitted)""",v=code,cohort=YEAR)
        if item:
            if item["attributes"].get("sources"):
                verify_sources(c,item["attributes"]["sources"])
            selected.append({k:v for k,v in item.items() if k!="attributes"})
    return selected


def decide_text(facts,action,prices,cases,sources):
    reply=[]
    if facts.get("employment")=="在职" and "weekly" not in facts.get("sent",[]):
        reply.append("你在职备考，可以先试试每周三个晚上各看 40 分钟回放，周末再用 2 小时做题。")
    if (facts["wants_trial"] or action=="trial") and action!="clarify":
        if any(x["code"]=="conv-clip" for x in sources): reply.append("发你一段卷积入门试听。先看两个端点怎样移动，再对照讲义画重叠区间。")
        elif "conv-clip" in facts.get("sent",[]): reply.append("上次的试听里，你在哪一步开始跟不上？")
        elif any(x["code"]=="weekly" for x in sources): reply.append("附上一周学习量样例，你可以先按自己的作息试排一下。")
        else: reply.append("我先核对一下现在能发的试听资料。")
    if action=="clarify":
        reply.append("是读完题不知道选哪种方法，还是开始推导以后卡在中间某一步？")
    elif action in ("compare","join"):
        budget=facts.get("budget",10**8)
        eligible=[p for p in prices if p["price"]<=budget]
        if action=="join":
            selected=next((p for p in eligible if p["code"]==facts["group"]),None)
            if selected:
                reply.append(f"你已确认 {facts['cohort']} 届{selected['name']}，当期学费 {selected['price']} 元。下方可以进入模拟报名。")
                facts["ready"]=True
            else: reply.append("该班型超出当前预算。先确认是否需要调整预算或班型。")
        elif eligible:
            reply.append("按当期资料，"+("在你的预算内，" if facts.get("budget") else "")+
                   "；".join(f"{p['name']} {p['price']} 元，每周批改 {p['reviews']} 次，{p['support']}，回放 {p['replay_days']} 天" for p in eligible)+"。")
            suggested=eligible[-1] if facts.get("obstacle") and len(eligible)==2 else eligible[0]
            if facts.get("obstacle") and len(eligible)>1: suggested=eligible[1]
            reason="可以多拿几次推导反馈" if suggested!=eligible[0] else "先把基础和节奏稳下来"
            reply.append("建议先看"+suggested["name"]+"，"+reason+"。")
            facts["suggestion"]=suggested["code"]
        else:
            reply.append("目前没有符合这笔预算的班型，可以先看免费试听。")
    elif action=="confirm":
        missing=[label for key,label in (("cohort","哪一届"),("group","哪个班型")) if not facts.get(key)]
        reply.append("先核对一下，你准备报"+"、".join(missing)+"？")
    elif action=="cohort": reply.append("这一届暂无已核准的班型资料，我会转给顾问核实。")
    elif action=="ask": reply.append("你目前最想先解决的是学习时间、基础，还是课后的答疑？")
    return "\n".join(reply)


class ChatState(TypedDict,total=False):
    facts:dict
    line:str
    seq:int
    action:str
    sources:list
    cases:list
    prices:list
    tools:list
    body:str


def suitable(original,answer,action,facts=None):
    facts=facts or {}
    for key,keyword in (("budget","预算|多少钱"),("cohort","哪一届|哪年"),("employment","在职|上班吗"),
                        ("group","哪个班|哪种班型"),("obstacle","卡在|哪一步")):
        if facts.get(key) and re.search(r"([^。！？\n]*("+keyword+r")[^。！？\n]*[？?])",answer):
            return False
    if action=="compare" and "建议" in original and not re.search("建议|适合|可以先|推荐",answer):
        return False
    if not answer.strip() or re.search(r"https?://|保过|保证录取|草稿|提示词|案例|内部|系统消息|只能引用|不参考|不引用|请严格|指令|编造|作为.*助手",answer):
        return False
    amounts=r"\d+\s*(?:小时|分钟|元|次|天|届)?"
    if Counter(re.findall(amounts,answer.replace(" ","")))!=Counter(re.findall(amounts,original.replace(" ",""))):
        return False
    if action=="clarify" and not ("方法" in answer and "推导" in answer and len(answer)<90):
        return False
    if action!="join" and re.search("确认报名|报名入口|点击报名",answer):return False
    for phrase in ["基础班","强化班","督学班","模拟报名","回放","试听"]:
        if (phrase in original)!=(phrase in answer): return False
    return True


def wordings(body,action,facts):
    """Offer alternative next steps without letting the model change commercial terms."""
    choices=[body]
    lines=body.splitlines()
    if action=="clarify":
        choices.append("先定位一下卡点。你是不会选方法，还是已经列好式子，在推导中间遇到了困难？")
    elif action=="compare" and len(lines)>1 and facts.get("suggestion"):
        # A short recommendation first, or the itemized comparison first.
        choices.append("\n".join([lines[-1],*lines[:-1]]))
    elif action=="trial" and facts.get("employment")=="在职" and len(lines)>1:
        choices.append("\n".join(reversed(lines)))
    elif action=="join" and facts.get("ready"):
        choices.append("请再核对一下期次、班型和学费。\n"+body)
    elif action=="compare" and not facts.get("suggestion"):
        choices.append(body+"\n试听后再决定是否需要继续了解。")
    elif action=="ask":
        choices.append("你更想先了解上课时间、入门试听，还是作业反馈？")
    else:choices.append("收到你的消息了。"+body)
    return choices


def generate(engine,settings,actor,thread,turns,benchmark=False,*,local_task=None):
    from langgraph.graph import StateGraph,START,END
    def understand(state):
        f=extract(thread["facts"],turns)
        f["ready"]=False
        f.pop("suggestion",None)
        return dict(facts=f,line=" ".join(m["content"] for m in turns),seq=turns[-1]["seq"])

    def route(state):
        return {"action":decide(state["facts"])}

    def gather(state):
        f=state["facts"]
        with engine.connect() as c:
            cases=cases_for(c,f["concern"],thread["person"],turns[-1]["at"],
                            state["line"] if local_task and not benchmark else None)
            sources=choose_assets(c,f,thread,state["line"]) if state["action"]!="cohort" else []
        return dict(cases=cases,sources=sources,prices=[],tools=[])

    def next_action(state):
        if state["action"] in ("compare","join") and not state["prices"]:
            return "price"
        return "compose"

    def price(state):
        prices,tools=invoke_price(engine,settings,actor,state,benchmark)
        expected=state["facts"].get("cohort",YEAR)
        if not prices or any(x["cohort"]!=expected or x["price"]<=0 for x in prices):
            raise jobs.Conflict("未取得可用的当期报价")
        return dict(prices=prices,tools=tools)

    def respond(state):
        f=state["facts"]
        body=decide_text(f,state["action"],state["prices"],state["cases"],state["sources"])
        if benchmark:
            examples=[dict(method=x["strategy"],outcome=x["outcome"]) for x in state["cases"]]
            result=call(engine,module="admissions",task=TRIAL+"/chat/"+str(state["seq"]),operation="respond",
                version="v2",messages=[{"role":"system","content":"你是课程顾问，用自然的中文把 draft 改写成微信短回复，保留每个数字和班型信息。若是追问，只问一个问题。examples 只用于参考追问次序。只输出给考生看的回复，不解释写作过程。"},
                          {"role":"user","content":json.dumps(dict(question=state["line"],draft=body,examples=examples),ensure_ascii=False)}],
                max_tokens=360,actor=actor)
            generated=result["text"]
            ok=suitable(body,generated,state["action"],f)
            state["tools"].append({"type":"Qwen","id":result["id"],"adopted":ok})
            if ok:body=generated
        elif local_task:
            from .local_model import choose
            if state["cases"]:
                state["tools"].append(dict(type="相似咨询重排",
                    matches=[{k:item[k] for k in ("id","score","outcome")} for item in state["cases"]]))
            options=wordings(body,state["action"],f)
            result=choose(engine,actor,"admissions",local_task,"reply-"+str(state["seq"]),
                     "选出更适合当前考生的自然回复。优先回应最新问题，结合已确认条件和历史案例。",
                     dict(inquiry=state["line"][-450:],state=f,
                          cases=[dict(strategy=x["strategy"],outcome=x["outcome"]) for x in state["cases"]]),
                     options,version="reply-local-2")
            body=result["selected"]
            state["tools"].append({"type":"本机 Qwen","id":result["id"],"adopted":True,
                                   "policy":"reply-ranking","selection":result["index"]})
        f["sent"]=sorted(set(f.get("sent",[]))|{x["code"] for x in state["sources"]})
        f["last_action"]=state["action"]
        f["case_count"]=len(state["cases"])
        f["unresolved"]=state["action"] in {"ask","clarify","confirm","cohort"}
        return dict(body=body,facts=f,tools=state["tools"])
    graph=StateGraph(ChatState)
    graph.add_node("understand",understand)
    graph.add_node("router",route)
    graph.add_node("facts",gather)
    graph.add_node("price",price)
    graph.add_node("observe",lambda s:{"tools":s["tools"]+[{"type":"ReAct","tool":"lookup_price",
                 "observation":len(s["prices"]),"next":next_action(s)}]})
    graph.add_node("compose",respond)
    graph.add_edge(START,"understand")
    graph.add_edge("understand","router")
    graph.add_conditional_edges("router",lambda ctx:ctx["action"],{
            a:"facts" for a in ("ask","clarify","confirm","join","trial","cohort","compare")})
    graph.add_conditional_edges("facts",next_action,{"price":"price","compose":"compose"})
    graph.add_edge("price","observe")
    graph.add_conditional_edges("observe",next_action,{"price":"price","compose":"compose"})
    graph.add_edge("compose",END)
    return graph.compile().invoke({})


def dispatch(c,tid,output,actor):
    current=row(c,"SELECT latest FROM thread WHERE id=:id FOR UPDATE",id=tid)
    if current["latest"]!=output["seq"]:
        audit(c,actor,"admissions","reply.obsolete",str(tid),through=output["seq"],latest=current["latest"])
        return None
    for source in output["sources"]:
        verify_sources(c,[source["id"]],"admissions",True)
        info=row(c,"SELECT attributes FROM source WHERE id=:id",id=source["id"])
        if info["attributes"].get("sources"):verify_sources(c,info["attributes"]["sources"],lock=True)
    ref="WX-SIM-"+fingerprint([str(tid),output["seq"]])[:14]
    saved=row(c,"""INSERT INTO outbound(thread_id,through,at,body,facts,attachments,tools,receipt)
         SELECT :id,:seq,i.at+interval '2 seconds',:body,:facts,:materials,:tools,:ref FROM inbound i
         WHERE i.thread_id=:id AND i.seq=:seq ON CONFLICT DO NOTHING RETURNING id""",
         id=tid,seq=output["seq"],body=output["body"],facts=Jsonb(output["facts"]),
         materials=Jsonb(output["sources"]),tools=Jsonb(output["tools"]),ref=ref)
    if saved:
        c.execute(text("UPDATE thread SET facts=:f WHERE id=:id"),dict(f=Jsonb(output["facts"]),id=tid))
        audit(c,actor,"admissions","reply.simulated",str(tid),receipt=ref,through=output["seq"])
    return ref


def remembered(settings,snapshot):
    """Load a thread-specific summary only after matching its persisted issuer and turn."""
    if not snapshot["replies"]:return "new"
    previous=snapshot["replies"][-1]
    key=f"sales:{snapshot['id']}:{previous['through']}"
    try:
        with Redis.from_url(settings.redis,socket_connect_timeout=2,socket_timeout=2) as cache:
            raw=cache.get(key)
            if raw:
                facts=json.loads(raw)
                if isinstance(facts,dict) and fingerprint(facts)==fingerprint(previous["facts"]):
                    snapshot["facts"]=facts
                    return "redis"
    except (RedisError,ValueError,TypeError):pass
    snapshot["facts"]=previous["facts"]
    return "postgres"


def reply(run,payload):
    tid=payload["thread"]
    for _ in range(5):
        with run.engine.connect() as c:
            snapshot=read(c,tid)
        through=snapshot["replies"][-1]["through"] if snapshot["replies"] else 0
        turns=[m for m in snapshot["messages"] if m["seq"]>through]
        if not turns: return {"thread":tid,"through":through,"reused":True}
        for turn in turns:
            if turn["content"] is None:
                run.update("FunASR 转写语音",seq=turn["seq"])
                transcript=media_text("asr",turn["clip"])
                with run.engine.begin() as c: transcription(c,tid,turn["seq"],transcript)
                turn["content"]=transcript
        memory=remembered(run.settings,snapshot)
        run.update("合并消息并检索当前资料",through=turns[-1]["seq"],memory=memory)
        answer=generate(run.engine,run.settings,run.actor,snapshot,turns,payload.get("benchmark",False),
                        local_task=str(run.item["id"]))
        with run.engine.begin() as c:
            jobs.locked(c,run.item)
            receipt=dispatch(c,tid,answer,run.actor)
        if receipt:
            try:
                with Redis.from_url(run.settings.redis,socket_connect_timeout=2,socket_timeout=2) as cache:
                    cache.set(f"sales:{tid}:{answer['seq']}",json.dumps(answer["facts"]),ex=3600)
            except RedisError: pass
            return {"thread":tid,"receipt":receipt,"through":answer["seq"],"memory":memory}
        run.update("发现新消息，重新匹配")
    raise jobs.Conflict("会话仍在更新，请稍后重试")


def confirm(c,tid,actor,when=None):
    thread=row(c,"SELECT * FROM thread WHERE id=:id FOR UPDATE",id=tid)
    f=thread["facts"]
    if not f.get("ready") or f["cohort"]!=thread["cohort"]:
        raise jobs.Conflict("需要先明确当期班型和届别")
    last=row(c,"SELECT max(through) AS seq FROM outbound WHERE thread_id=:id",id=tid)
    if last["seq"]!=thread["latest"]:raise jobs.Conflict("请先处理新消息")
    group=next((g for g in offers(c) if g["code"]==f["group"]),None)
    if not group or group["price"]>f.get("budget",10**9):raise jobs.Conflict("班型已变化")
    record=row(c,"""INSERT INTO booking(thread_id,group_code,cohort,confirmed_at)
           VALUES(:id,:group,:y,coalesce(:at,greatest(clock_timestamp(),
               (SELECT max(at)+interval '1 second' FROM outbound WHERE thread_id=:id)))) ON CONFLICT(thread_id,cohort)
           DO UPDATE SET thread_id=excluded.thread_id WHERE booking.group_code=excluded.group_code RETURNING id""",
           id=tid,group=f["group"],y=YEAR,at=when)
    if not record:raise jobs.Conflict("已确认过其他班型")
    audit(c,actor,"admissions","registration",str(record["id"]))
    return record


def settle(c,actor,bid,receipt,cents,refund_of=None,at=None):
    if cents<=0:raise ValueError("金额必须大于零")
    booking=row(c,"SELECT id,confirmed_at FROM booking WHERE id=:id FOR UPDATE",id=bid)
    if not booking or not booking["confirmed_at"]: raise jobs.Conflict("请先确认报名")
    old=row(c,"SELECT * FROM payment WHERE receipt=:receipt",receipt=receipt)
    if old:
        if (str(old["booking_id"]),old["cents"],old["refund_of"])!=(str(bid),cents,refund_of):
            raise jobs.Conflict("流水凭证冲突")
        return {"receipt":receipt,"reused":True}
    if refund_of:
        previous=row(c,"""SELECT p.cents-coalesce(sum(r.cents),0) AS left FROM payment p
             LEFT JOIN payment r ON r.refund_of=p.receipt WHERE p.receipt=:original AND p.booking_id=:id
             AND p.refund_of IS NULL GROUP BY p.receipt""",original=refund_of,id=bid)
        if not previous or previous["left"]<cents:raise jobs.Conflict("超出原单可退金额")
    c.execute(text("""INSERT INTO payment(receipt,booking_id,cents,refund_of,verified_at,verifier)
             VALUES(:receipt,:bid,:amount,:orig,coalesce(:at,greatest(clock_timestamp(),
                CAST(:confirmed AS timestamptz)+interval '1 second',
                (SELECT max(verified_at)+interval '1 second' FROM payment WHERE booking_id=:bid))),:a)"""),
             dict(receipt=receipt,bid=bid,amount=cents,orig=refund_of,at=at,a=actor,confirmed=booking["confirmed_at"]))
    audit(c,actor,"data","refund" if refund_of else "payment",receipt,cents=cents)
    return {"receipt":receipt,"reused":False}
