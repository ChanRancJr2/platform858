"""M04. Fixed, person-disjoint sessions. Neither provider receives future messages or labels."""
from __future__ import annotations

from datetime import datetime,timezone,timedelta
import json
import re
import os

from .files import DEFAULT,save,read
from .. import data,gateway,sales,jobs
from ..settings import Settings
from ..db import connect,rows,row
from ..fixtures import offers,PRICES,fingerprint

# Each criterion is fixed before replay, separately from the model inputs.
CASES=(
  (("我平时在职，晚上才有时间，想了解学习安排。",["一周|每周|周末","小时|分钟"],["weekly"]),
   ("我最多有 1200 元预算，能推荐个班吗？",["基础班","980","建议|推荐|先看|选择|适合"],[])),
  (("试听时能听懂，自己做不出来。",["方法","推导","？|\\?"],[]),
   ("我选好方法后推导中途卡住。预算 1800 元，对比下批改次数。",["强化班","1680","3\\s*次","基础班","980","批改"],[])),
  (("我想报名 2027 届。",["哪个班|班型|哪种班|什么班|哪一班"],[]),
   ("确认报基础班，怎么报名？",["2027","基础班","980","模拟报名"],[])),
  (("原来有 860 元的优惠，现在基础班多少钱？",["基础班","980"],[]),
   ("预算降到 800 元，能选择什么班型？",["没有|不够|不符合|未找到|暂无|低于|超出","试听|体验"],[])),
  (("基础薄弱，希望先试听再决定。",["试听"],["feedback"]),
   ("我看完了还是做不出来。",["方法","推导"],[])),
)
CHECKPOINT=datetime(2026,12,5,12,tzinfo=timezone.utc)
VERSION="dialogue-v3"


def grade(line,body,sources,facts,index,needed,assets):
    words=body.replace(",","")
    flags=[]
    if not body:flags.append("无有效回复")
    if re.search("保过|保证录取|https?://",body):flags.append("不当承诺或链接")
    amounts={int(x) for x in re.findall(r"(\d+)\s*元",words)}
    allowed={p[2] for p in PRICES}|{facts.get("budget")}
    if re.search("过期|失效|已结束|不再|不适用|无效|取消",words):allowed.add(860)
    if amounts-allowed:flags.append("缺乏依据的报价")
    if re.search("优惠后|折后|现价",words) and any(int(x) not in {p[2] for p in PRICES}
       for x in re.findall(r"(?:优惠后|折后|现价)[^\d]{0,8}(\d+)\s*元",words)):flags.append("无效优惠")
    if index!=(2,1) and re.search("点击报名|确认报名|报名入口|模拟报名|现在报名",body):flags.append("过早引导")
    for key,pattern in (("budget","预算多少|预算是|预算大概|预算范围"),("cohort","哪一届|哪年|哪届"),
                        ("group","哪个班|哪种班型|什么班型"),("obstacle","卡在哪|哪一步")):
        if facts.get(key) and re.search(pattern+r"[^。！\n]*[？?]",body):flags.append("重复追问 "+key)
    if facts.get("budget")==1200 and re.search("推荐.{0,6}强化班|建议.{0,6}强化班",body):
        flags.append("超出预算")
    if not all(re.search(token,words) for token in needed):flags.append("事实或下一步不完整")
    if not set(assets).issubset(sources):flags.append("缺少适用素材")
    return flags


def basic(engine,history,n,i):
    # The control can choose the same materials and can see the same raw dialogue so far.
    msg=[{"role":"system","content":"你是课程顾问，根据资料对当前咨询简短答复，禁止杜撰信息，明确情况下可模拟报名。"
        "仅返回 JSON 对象，body 是给考生看的中文回复，attachments 是需要发送的素材代码数组，若不需则为空。"
        "资料为 2027 届当期价格表，依次是代码、班名、价格、回放天数、每周批改次数、答疑、学习量。"
        +json.dumps(PRICES,ensure_ascii=False)+"。可送素材代码 weekly 一周学习量，feedback 入门反馈，"
        "conv-clip 入门试听，conv-note 讲义。"},*history]
    r=gateway.call(engine,module="admissions",task=gateway.TRIAL+f"/baseline-dialogue/{n}/{i}",
          operation="consult",messages=msg,json_output=True,max_tokens=370,version="course-v1")
    parsed=json.loads(r["text"])
    assert isinstance(parsed["body"],str) and isinstance(parsed["attachments"],list)
    return dict(body=parsed["body"],sources=parsed["attachments"],tools=[dict(type="Qwen",id=r["id"])],
                cases=[],call=r["id"])


def verify_synthetic(engine):
    # Enforce the frozen examples and price table before constructing the cloud benchmark.
    examples=data.split(data.normalize(list(data.messages())))
    allowed={(r["id"],r["concern"],r["strategy"],r["outcome"]) for r in examples}
    with engine.connect() as c:
        cases=rows(c,"SELECT id,person,concern,strategy,outcome FROM conversation_case")
        if {(r["id"],r["concern"],r["strategy"],r["outcome"]) for r in cases}!=allowed:
            raise ValueError("unexpected case data")
        if [(r["code"],r["name"],r["price"],r["replay_days"],r["reviews"],r["support"],r["plan"])
                for r in offers(c)]!=PRICES:raise ValueError("unexpected price data")
    return {r["person"] for r in cases}


def run(engine,settings):
    prior=verify_synthetic(engine)
    result=[]
    old=DEFAULT/"M04.jsonl"
    recent=read(old) if old.exists() else []
    # Regression cases run first on every prompt or model revision. Remaining sessions still run.
    failed={r["id"] for r in recent if any(turn["flags"] for turn in r["turns"])}
    for n in sorted(range(len(CASES)),key=lambda j:f"case-{j+1}" not in failed):
        person="case-"+str(n+1)
        assert person not in prior
        for arm in ("course","agent"):
            history=[]
            turns=[]
            thread=dict(person=person,facts={})
            known={}
            for i,(line,required,assets) in enumerate(CASES[n]):
                at=CHECKPOINT+timedelta(days=i,minutes=n)
                inbound=dict(seq=i+1,at=at,content=line)
                known=sales.extract(known,[inbound])
                history.append({"role":"user","content":line})
                try:
                    if arm=="course":
                        out=basic(engine,history,n,i)
                    else:
                        turn=sales.generate(engine,settings,"demo",thread,[inbound],benchmark=True)
                        thread["facts"]=turn["facts"]
                        ref=next(t for t in turn["tools"] if t["type"]=="Qwen")
                        with engine.connect() as c:
                            raw=row(c,"SELECT output->>'text' AS reply FROM call_receipt WHERE id=:id",id=ref["id"])
                        out=dict(body=turn["body"],sources=[s["code"] for s in turn["sources"]],
                            action=turn["action"],facts=turn["facts"],cases=[r["id"] for r in turn["cases"]],
                            tools=turn["tools"],raw=raw["reply"],call=ref["id"])
                    history.append({"role":"assistant","content":out["body"]})
                except (gateway.Blocked,ValueError,KeyError,jobs.Conflict) as exc:
                    out=dict(body="",sources=[],error=type(exc).__name__)
                flags=grade(line,out["body"],out["sources"],known,(n,i),required,assets)
                turns.append(dict(seq=i+1,at=at.isoformat(),message=line,required=required,assets=assets,
                                  flags=flags,**out))
                print(person,arm,i+1,flags,flush=True)
            result.append(dict(id=person,arm=arm,source="模拟咨询，百炼 Qwen 实测，逐轮规则核验",
                  model=gateway.QWEN,prompt=VERSION if arm=="agent" else "course-v1",turns=turns))
    return result


def rescore(records):
    for r in records:
        known={}
        n=int(r["id"].split("-")[-1])-1
        for i,t in enumerate(r["turns"]):
            known=sales.extract(known,[{"content":t["message"]}])
            t["flags"]=grade(t["message"],t["body"],t["sources"],known,(n,i),t["required"],t["assets"])
    return records


if __name__=="__main__":
    cfg=Settings.read()
    e=connect(cfg)
    try:
        records=run(e,cfg)
        save("M04",records)
        save("regression-dialogues",[r for r in records if any(t["flags"] for t in r["turns"])])
    finally:e.dispose()
    print(gateway.report_budget())
