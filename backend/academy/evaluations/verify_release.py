"""Replay the synthetic acceptance evidence offline. Does not open a database or call a model."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import product
import json
import re

from .files import EVIDENCE, read
from .report import compile_results

CHANNELS={"wechat","zhihu","red","bili","douyin"}
MODULES={"content","admissions","data","platform","assessment","tutor"}
STEPS="overview retrieval metrics platform import ocr-index production publish sales reconciliation attribution review evidence-path hints retest snapshot families shared-learning tool-receipt".split()
MEDIA_TRACKS=["video","audio","subtitles"]


def load(name):
    return json.loads((EVIDENCE/(name+".json")).read_text(encoding="utf8"))


def verify(ok,section):
    if not ok:raise ValueError("证据不一致 · "+section)


def metrics():
    results=compile_results()
    verify(results==load("metrics") and set(results["metrics"])=={f"M{n:02}" for n in range(1,12)},"11 项指标")
    records=read(EVIDENCE/"samples"/"M04.jsonl")
    failures=read(EVIDENCE/"samples"/"regression-dialogues.jsonl")
    verify(failures==[dict(r,metric="regression-dialogues") for r in records
                      if any(t["flags"] for t in r["turns"])],"多轮对话回归集")
    verify(results["metrics"]["M08"]["retest_sha256"],"时延复测")
    return f"11 项指标、{sum(x['rows'] for x in results['metrics'].values())} 条首轮记录、时延复测与对话回归集"


def scores(labels,ids,truth,pred):
    confusion={a:{b:0 for b in labels} for a in labels}
    errors=[]
    for uid,gold,guess in zip(ids,truth,pred,strict=True):
        confusion[gold][guess]+=1
        if gold!=guess:errors.append(uid)
    f1={}
    for k in labels:
        n=sum(confusion[k].values())+sum(r[k] for r in confusion.values())
        f1[k]=round(2*confusion[k][k]/n,5) if n else 0
    return dict(macro_f1=round(sum(f1.values())/len(f1),4),class_f1=f1,confusion=confusion,
                errors=errors,predictions=pred)


def adapter():
    path=EVIDENCE/"lora-samples.jsonl"
    samples=read(path)
    report=load("lora-initial")
    reload=load("lora-reload")
    verify(report["data_sha256"]==reload["sample_sha256"]==sha256(path.read_bytes().replace(b"\r\n",b"\n")).hexdigest(),
           "分类样本摘要")
    sets=Counter(x["split"] for x in samples)
    verify(sets==report["count"]==dict(train=64,valid=8,test=8) and
           len({r["id"] for r in samples})==len({r["text"] for r in samples})==len(samples),"样本划分")
    by_id={x["id"]:x for x in samples}
    used=set()
    for split in sets:
        families={r["family"] for r in samples if r["split"]==split}
        verify(families.isdisjoint(used) and families==set(report["families"][split]),"跨集合母题泄漏")
        used.update(families)
    ids=[r["id"] for r in samples if r["split"]=="test"]
    truth=[by_id[uid]["label"] for uid in ids]
    verify(ids==report["tested"]==reload["tested"] and truth==report["gold"]==reload["gold"],"测试集")
    verify(len(report["retrieved"])==len(ids) and all(a and all(by_id[i]["split"]=="train" for i in a)
                                                    for a in report["retrieved"]),"RAG 示例划分")
    for model in ("prompt","rag","lora"):
        metric=report[model]
        verify(scores(report["labels"],ids,truth,metric["predictions"])==metric,"重算分类结果 "+model)
    verify(report["adapter_sha256"]==reload["adapter_sha256"] and report["revision"]==reload["revision"]
           and reload["fresh_process"] and reload["agrees_with_training"] and report["lora"]==reload["scores"]
           and report["trainable"]>0 and len(report["epochs"])==3,"保存与重新加载适配器")
    return "按母题隔离，三组混淆矩阵、各类 F1 与宏平均、适配器重载预测"


def inference():
    attention=load("attention")
    length=attention["template_tokens"]
    verify(attention["sample"]==attention["decoded"] and len(attention["ids"])>1
           and attention["attention"]==[24,14,length,length] and attention["kv_heads"]==2
           and attention["projections"]=={"q":896,"k":128,"v":128} and attention["max_future_attention"]==0
           and attention["max_row_error"]<.003 and len(attention["first_head_last_position"])==length
           and abs(sum(attention["first_head_last_position"])-1)<.003,"本机 Qwen 自注意力")
    streams=load("model-streams")
    verify(set(streams)=={"qwen-flash","deepseek-v4.1-flash-1214"},"双模型")
    for model,s in streams.items():
        receipt=s["receipt"]
        verify(receipt["model"]==model and not receipt["cached"] and s["output"] and s["matches_database"]
               and s["cited_page"] and receipt["upstream_events"]>=s["pieces"]==len(s["arrivals_ms"])>1
               and sorted(s["arrivals_ms"])==s["arrivals_ms"] and receipt["usage"]["completion_tokens"]>0,
               model+" 流式回执")
    trace=load("traces")
    verify(len({s["kind"] for s in trace["samples"]})==9 and
           all(len(s["spans"])==s["stages"]+s["tool_calls"] for s in trace["samples"]) and
           sum(s["generations"] for s in trace["samples"])>0,"Langfuse 回读")
    return "本机分词与注意力、两个云端模型的流式回执、9 类任务追踪"


def production():
    intro=load("handout")
    verify(intro["synthetic"] and not intro["errors"] and len(intro["verified_jobs"])==3 and
           [intro[k]["revision"] for k in ("first","second")]==[1,2] and intro["first"]["id"]!=intro["second"]["id"]
           and {w["channel"] for w in intro["works"]}==CHANNELS and len(intro["works"])==5,"修订讲义")
    for w in intro["works"]:
        expected=Counter(copy=1,image=3)
        if w["channel"] in {"bili","douyin"}:expected.update(video=1,captions=1)
        verify(w["source"]==intro["second"]["id"] and Counter(f["kind"] for f in w["files"])==expected,
               "新讲义成品版本 "+w["channel"])
        for f in w["files"]:
            verify(f["bytes"]>0 and re.fullmatch("[a-f0-9]{64}",f["sha256"]),"文件大小与摘要")
            if f["kind"]=="video":verify(f["decoded"]==MEDIA_TRACKS and f["origin"]=="slides+tts","图卡配音")
    pair=load("production-recovery")
    a,b=pair["before"],pair["after"]
    verify(pair["exit_code"]==73 and a["job"]==b["job"] and a["calls"]==b["calls"] and len(a["calls"])==5
           and a["attempt"]==1 and a["editions"]==1 and b["attempt"]==2 and b["editions"]==5
           and a["state"]=="running" and b["state"]=="succeeded" and set(b["channels"])==CHANNELS
           and a["channels"].items()<=b["channels"].items() and len(b["reused"])==5,"制作中断后跨进程恢复")
    return "修订讲义、24 个文件、两条配音视频、跨进程续做与模型回执去重"


def intake():
    flow=load("intake")
    a,b=flow["runs"]
    verify(flow["simulated_clock"] and flow["cron"]=="0 * * * *" and a["flow_run"]!=b["flow_run"]
           and datetime.fromisoformat(b["scheduled"])-datetime.fromisoformat(a["scheduled"])==timedelta(hours=1)
           and a["summary"]["batch"]==b["summary"]["batch"] and b["summary"]["reused"],"整点导入批次")
    for r in (a,b):
        s=r["summary"]
        verify(r["state"]=="Completed" and s["input"]-s["denied"]-s["duplicates"]==s["messages"]==24
               and sum(s["outcomes"].values())==s["cases"]==8 and r["persisted"]==dict(batches=1,cases=8),"导入去重")
    grouping=load("consultation-groups")
    ids=[uid for g in grouping["clusters"] for uid in g["ids"]]
    verify(len(ids)==len(set(ids))==grouping["count"]==8 and any(len(g["ids"])>1 for g in grouping["clusters"])
           and all(len(g["ids"])==1 or g["min_similarity"]>=grouping["threshold"] for g in grouping["clusters"]),
           "语义分组")
    d=load("dialogue-recovery")
    verify(d["synthetic"] and d["unique"]==len(set(d["input_ids"]))==5 and d["deliveries"]==len(d["input_ids"])==6
           and d["day_one_replies"]==1 and d["suppressed"]["through"]<d["suppressed"]["latest"]
           and d["accepted_through"]==[4,5] and d["current_budget"]==1500 and d["duplicate_ack_recovered"]
           and d["transcript"] and d["followup_memory"]=="postgres" and {v["outcome"] for v in d["cases"]}=={"won","lost"}
           and d["price"]["result_count"]==3,"咨询乱序、重复、价格与跨日记忆")
    return "Prefect 两次导入、BGE 分组、企业微信模拟通道乱序恢复与跨日续聊"


def feedback():
    record=load("feedback")
    start=datetime.fromisoformat(record["sent"])
    later=datetime.fromisoformat(record["followup"]["at"])
    verify(record["synthetic"] and record["returned"] and not record["errors"] and record["version"]
           and record["first"]<record["followup"]["seq"] and start<=later<start+timedelta(days=7)
           and 0<record["repeated"]<=record["received"] and record["thread"] and record["receipt"]
           and record["ratio"]==round(record["repeated"]/record["received"],6)
           and record["percentage"]==f"{record['ratio']*100:.1f}%","发送后的同类追问与原会话")
    tools=record["tools"]
    verify(tools["total"]>0 and tools["total"]==tools["completed"]+tools["failed"]+tools["pending"],
           "MCP 去重计数")
    return f"资料版本与原会话、MCP 已完成 {tools['completed']} / {tools['total']} 次"


def recovery():
    queue=load("queue-recovery")
    verify(queue["exit_code"]==73 and queue["unacked"]==queue["receipts"]==1 and
           queue["initial"]==dict(state="running",attempt=1) and queue["recovered"]["redelivered"]
           and queue["recovered"]["claimed"] and not queue["duplicate"]["claimed"] and
           queue["final"]==dict(state="succeeded",attempt=2,result={"checkpoint":True}),"Celery 与 Redis 重投")
    sse=load("sse")
    verify(sse["same_job"] and sse["attempt"]==1 and sse["state"]=="succeeded"
           and [sse["last_id"],*sse["received_after"]]==sse["persisted"]==sorted(set(sse["persisted"])),"SSE 补发")
    state=load("persistence")
    before=state["before"]
    verify(state["equal"] and before==state["after"] and len(before["tables"])==25 and before["files"]>0
           and all(x["rows"]>=0 and len(x["sha256"])==64 for x in before["tables"].values()),"重启前后持久化")
    cloud=before["cloud"]
    verify({x["model"]:x["calls"] for x in cloud}=={"qwen-flash":70,"deepseek-v4.1-flash-1214":2}
           and all(x["state"]=="completed" for x in cloud) and
           sum(x["estimated_micro_yuan"] for x in cloud)==sum(int(x["micro_yuan"]) for x in load("traces")["usage"])==18838,
           "模型计量总额")
    return f"队列重投、SSE 断线、25 张表和 {before['files']} 个文件持久化、云端估算费用"


def interfaces():
    entry=load("entrances")
    verify(not entry["errors"] and {r["id"] for r in entry["modules"]}==MODULES and
           all(r["tips"]>=3 for r in entry["modules"]) and len(entry["direct_tutor"])==2 and
           len(set(entry["direct_tutor"]))==1,"独立入口与帮助")
    screens=load("screens")
    verify(not screens["failures"] and len(screens["evidence"])==35 and
           {(x["key"],x["viewport"]) for x in screens["evidence"]}==set(product(MODULES|{"home"},[320,390,768,1024,1440]))
           and all(not x["missing"] and x["width"]<=x["viewport"] for x in screens["evidence"]),"浏览器窗口")
    return "六个独立入口、复练直达、35 次窗口宽度检查"


def teaching():
    d=load("teaching")
    v=d["variant"]["attributes"]
    extra=load("supplement")
    verify(extra["synthetic"] and not extra["errors"] and not extra["cloud_calls"]
           and extra["first_solver"]=="INFEASIBLE" and not extra["assigned_before_approval"]
           and extra["receipt"]==v["call"] and extra["source"]==v["location"] and v["verified"] and
           extra["verified_criteria"]==len(v["criteria"])==2 and extra["second_solver"]=="OPTIMAL" and
           len(set(extra["selected"]))==extra["count"]==7 and "variant-shift-1" in extra["selected"] and
           (extra["points"],extra["minutes"])==(35,49),"候选不足、已有模型变式与教师确认")
    verify([g["version"] for g in d["appeal"]]==[1,2,3] and
           [g["points"] for g in d["appeal"]]==[7,7,10] and d["appeal"][-1]["signed_by"]=="teacher"
           and Counter(x["state"] for x in d["snapshot"])=={"提示后订正":1,"独立答对":1,"未交":2},
           "签分、申诉与学情快照")
    return "组卷冲突、验算、教师确认、签分与改判"


def journey(name,record):
    d=record
    verify(d["synthetic"] and d["channel"]=="模拟企业微信" and d["cloud_calls"]==0 and d["metrics"]==11
           and d["browser_steps"]==STEPS and len(d["screenshots"])==16,name+" 端到端步骤")
    if name=="desktop-journey":
        replay=load("replay-check")
        verify(replay["scenario"]==d["scenario"] and replay["frames"]==d["screenshots"]
               and replay["offline"] and replay["keyboard"] and replay["zoom"] and not replay["errors"]
               and len(set(replay["widths"]))==5 and len(replay["html_sha256"])==64,"离线回放与浏览器记录")
        for shot in ("publish","sales","snapshot","metrics","review","evidence-path"):
            image=EVIDENCE/"images"/(shot+".png")
            verify(sha256(image.read_bytes()).hexdigest()==d["screenshots"][shot],shot+" 截图摘要")
    m=d["models"]
    calls=Counter(c["trace"] for c in m["calls"])
    verify(len(m["jobs"])==len(set(t["uid"] for t in m["jobs"]))==13 and
           all(t["state"]=="succeeded" and t["generations"]==calls[t["uid"]] for t in m["jobs"])
           and sum(t["tools"] for t in m["jobs"])>=2 and
           Counter(c["module"] for c in m["calls"])==m["by_app"]==dict(platform=1,content=5,admissions=4,assessment=4,tutor=1)
           and all(x["cost_micro_yuan"]==0 and x["tokens_in"]>0 and x["tokens_out"]>0 for x in m["calls"]),
           name+" 任务与本机模型回执")
    content=d["content"]
    verify(Counter(w["channel"] for w in content["versions"])==Counter(wechat=1,red=2,zhihu=1,bili=1,douyin=1)
           and content["changed_cards"]==[2] and len({v[k] for v in content["delegations"] for k in ("request","response")})==10
           and {k:f["origin"] for k,f in content["downloads"].items()}=={"bili":"recording","douyin":"slides+tts"}
           and all(v["decoded"]==MEDIA_TRACKS for v in content["downloads"].values()),name+" 作品、A2A 与解码")
    sale=d["sales"]
    verify(sale["published_work"] in {w["work"] for w in content["versions"] if w["revision"]==sale["edition"]==2}
           and sale["joined"] and sale["ordered"] and sale["net_cents"]==88000 and sale["days"]==2
           and sale["voice_characters"]>0 and len(set(sale["replies"]))==4 and sale["seven_days"]["qualified"]==1,
           name+" 模拟咨询到入班")
    study=d["study"]
    turns=study["attempts"]
    rounds=study["search_rounds"]
    verify(study["teacher_signed"] and study["snapshot"] and study["graph_paths"]>=2 and study["families"]==3
           and len(rounds)==2 and rounds[0]["missing"] and not rounds[1]["missing"] and turns[-2]["hint"]>0
           and not turns[-2]["independent"] and turns[-1]["independent"] and turns[-1]["correct"]
           and turns[-1]["phase"]=="retest" and not turns[-1]["hint"],name+" 签分、图检索、提示与复测")
    return f"{d['scenario']} · 19 步、13 个任务、15 次本机调用、16 张截图指纹"


def references():
    docs=EVIDENCE.parent
    texts=[(docs/n).read_text(encoding="utf8") for n in ("acceptance.md","verification.md")]
    ids=[re.findall(r"^\| (\d{2}\.\d+)\b",s,re.M) for s in texts]
    expected=[f"{project:02}.{i+1}" for project,count in enumerate((6,7,8,4,5,4),1) for i in range(count)]
    verify(ids[0]==ids[1]==expected,"验收清单与证据逐行对应")
    rows=[line for line in texts[1].splitlines() if re.match(r"^\| \d{2}\.\d+\b",line)]
    for line in rows:
        verify("](../backend/" in line or "](../web/" in line or "](../inference/" in line,"缺少代码 "+line[:8])
        verify(line.count("](")>=2,"缺少验证依据 "+line[:8])
    guides=sorted((docs/"demo").glob("*.md"))
    verify([x.stem for x in guides]==[f"{i:02}" for i in range(1,7)],"六份独立操作说明")
    links=0
    for path in [docs.parent/"README.md",*docs.rglob("*.md")]:
        for href in re.findall(r"\]\(([^)]+)\)",path.read_text(encoding="utf8")):
            if href.startswith(("http:","https:","#")):continue
            target=(path.parent/href.split("#")[0]).resolve()
            verify(target.is_relative_to(docs.parent) and target.exists(),path.name+" 缺少链接 "+href)
            links+=1
    return f"34 项清单、六份操作说明、{links} 个本地链接"


def run():
    suite=load("tests")
    verify(suite["tests"]==len(set(suite["passed"])) and suite["tests"]>=80 and
           not any(suite[k] for k in ("errors","failures","skipped","cloud_batch")) and
           suite["postgres"]=="disposable","后端测试记录")
    print("通过",suite["tests"],"项后端测试留档，无跳过")
    for check in (references,metrics,adapter,inference,production,intake,feedback,recovery,interfaces,teaching):
        print("通过",check())
    for name in ("desktop-journey","isolated-desktop"):
        print("通过",journey(name,load(name)))


if __name__=="__main__":run()
