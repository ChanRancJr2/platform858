"""M02. The same four predeclared briefs, two first drafts per brief, one frozen rubric."""
from types import SimpleNamespace
import json
import re

from .files import save,read,DEFAULT
from .. import gateway,content
from ..db import connect,row
from ..fixtures import COURSE
from ..settings import Settings

BRIEFS=(("sample","wechat"),("shift","zhihu"),("sample","red"),("shift","douyin"))


def brief(topic):
    title,body,page,_=COURSE[topic]
    return dict(topic=topic,headline=title,audience="正在复习基础概念的考生",
          aim="回到讲义核对步骤",fact=body,page=page,benchmark=True)


def direct(engine,ch,b):
    return gateway.call(engine,module="content",task=gateway.TRIAL+"/direct/"+b["topic"],operation="draft-"+ch,
        messages=[dict(role="system",content="只用所给事实，输出 JSON 对象。只含 title、body 和 cards 三个字段。"
                   "cards 为三张图卡，每张含 title 和 text，每张讲解 20 到 48 字。禁止杜撰链接、价格或承诺。"),
                  dict(role="user",content=f"写{content.CHANNELS[ch]}的{content.STYLES[ch]}。题目为{b['headline']}，"
                      f"面向{b['audience']}。希望读者{b['aim']}。讲义内容为{b['fact']}")],
        json_output=True,max_tokens=1350,version="direct-v1")


def grade(topic,ch,draft):
    try:d=content.proofread(draft)
    except (ValueError,TypeError):return {"合规及结构":False}
    words=re.sub(r"\s","",d.body+"".join(x.text for x in d.cards)).lower()
    if topic=="sample":
        facts=all(k in words for k in ("3khz","6khz","混叠")) and "小于6khz" not in words
    else:
        facts="右" in words and bool(re.search("3.{0,7}5",words)) and bool(re.search("2秒|两秒",words))
    style={"wechat":len(d.body)>=280 and d.body.count("\n")>=3,
           "zhihu":"？" in d.title+d.body and len(d.body)>=140,
           "red":len({x.title for x in d.cards})==3 and len(d.body)<=460,
           "douyin":len(d.body)<=200 and bool(re.search("错|误|别|不要|以为|反",d.body))}
    return {"合规及结构":True,"核心事实":facts,"渠道格式":style[ch],
            "三张独立图卡":len(d.cards)==3 and all(20<=len(x.text)<=48 for x in d.cards),
            "核对引导":bool(re.search("核对|对照|回到讲义|检查|查阅|翻开|复习",d.body))}


def run(e):
    records=[]
    for n,(topic,ch) in enumerate(BRIEFS):
        b=brief(topic)
        for arm in ("direct","workflow"):
            packet=dict(id=f"draft-{n+1}",arm=arm,channel=ch,brief=b,source="合成讲义，百炼 Qwen 实测，规则评分",
                        model=gateway.QWEN,version_prompt="direct-v1" if arm=="direct" else "production-v1")
            try:
                if arm=="direct":
                    result=direct(e,ch,b)
                    packet.update(call=result["id"],raw=result["text"])
                    output=json.loads(result["text"])
                else:
                    # The production writer receives the same facts, arranged as a fact sheet.
                    sentences=[x for x in b["fact"].split("。") if x]
                    organized={**b,"fact":"\n".join("• "+s+"。" for s in sentences)}
                    output=content.write(SimpleNamespace(engine=e,actor="demo"),ch,organized)
                    with e.connect() as c:
                        raw=row(c,"SELECT output->>'text' AS body FROM call_receipt WHERE id=:i",i=output["call"])["body"]
                    packet.update(call=output["call"],raw=raw,prepared=organized["fact"])
                packet.update(output=output,rubric=grade(topic,ch,output))
            except (ValueError,gateway.Blocked) as exc:
                packet.update(error=type(exc).__name__,rubric={"完成生成":False})
            print(packet["id"],arm,packet["rubric"],flush=True)
            records.append(packet)
    return records


def recheck(data):
    revised=[r for r in data if r["arm"]!="checked"]
    for r in list(revised):
        if r["arm"]!="workflow":continue
        item=dict(r,arm="checked",postprocess="production-v2")
        if r.get("output"):
            brief=r["brief"]
            try:
                item["output"]=content.finalize(r["output"],brief["aim"])
                item["rubric"]=grade(brief["topic"],r["channel"],item["output"])
            except ValueError:item["rubric"]={"完成校对":False}
        revised.append(item)
    return revised


if __name__=="__main__":
    e=connect(Settings.read())
    try:save("M02",recheck(run(e)))
    finally:e.dispose()
    print(gateway.report_budget())
