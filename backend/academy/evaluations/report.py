"""Recalculate metrics from JSONL. Default is offline, with no writes or external requests."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from .files import DEFAULT,EVIDENCE,VERSION,read
from .scoring import METRICS,score
from ..fixtures import fingerprint


INFO={
"M01":("每千浏览有效咨询","同渠道同主题。发布后首 7 天内明确意向的考生按人去重，除以同期浏览数再乘 1,000。来源未知单列。","模拟浏览和咨询"),
"M02":("首稿合格率","同模型、同简报。结构合规、核心事实、渠道格式、图卡字数、行动引导须全部符合。校对版重新编排同批原稿，保留初版失败样本。","Qwen 实测，自动量表，非人工盲评"),
"M03":("咨询转缴费报名率","从首次咨询起观察满 14 天，确认报名且窗口内核款净额大于零。全退、未核款不计转化，未成熟不进入分母。","合成账务与人工对照，数据库回放核验"),
"M04":("整段回复适用率","同一模型逐轮回放，按人区分案例与测试。事实、追问、选材、下一步均通过才计一段。两组都保留错例。","合成咨询，Qwen 实测，固定规则"),
"M05":("180 秒内备齐资料","同一清单，逐项匹配资料编号、版本与出处，耗时不超过 180 秒。自动组测量到完成版本核验。","人工动作模拟，检索时间实测"),
"M06":("学情一致率","两入口按同一任务、人和末轮核对截止时间、快照摘要、分子和分母。改判前后分别比较，缺失按不一致计。","隔离数据库、两入口读取实测"),
"M07":("检索 Hit@5","每条输入有预先列出的支撑资料。前五条中至少一条命中即合格。另算平均召回率与首条引用的编号和位置准确率。","固定检索清单，Elasticsearch、BGE、RRF 和重排实测"),
"M08":("答疑端到端 P95","两组各两个 Celery 消费进程，每波先提交 8 个索引任务再突发 6 个答疑。ABBA 四轮，取从提交到收回的第 ⌈0.95n⌉ 个顺序统计量，超过 30 秒记超时。","本机服务实测，预热不计入"),
"M09":("平均组卷确认用时","只比较可行条件。人工选题、核对、确认与辅助配置、候选检索、实际求解、核对、确认分别加总。冲突和限时未决单列。","人工动作模拟，CP-SAT 与取题实测"),
"M10":("人工介入率","同批练习先由模型逐点评阅，程序复核后取疑难与抽检的答卷并集。应审包含图文待核、无法判定和相差至少 2 分的答卷。","模型与程序实测，独立标注及抽检模拟"),
"M11":("一周后独立答对比例","配对控制学习时间与难度。分组满 7 天至未满 8 天的未见题，无提示且独立首答正确才计入。缺测保留在原分母。","全模拟分组、时长与学习结果"),
}
NAMES={"experience":"经验选题","cluster":"聚类选题","direct":"直接生成","workflow":"初版","checked":"校对版",
       "basic":"基础客服","advisor":"顾问","manual":"手工","agent":"案例与状态","course":"仅课程资料",
       "retrieval":"检索","bm25":"BM25","hybrid":"融合","hits":"重排","shared":"共用","split":"分队列",
       "standard":"常规复习","tutor":"私教"}


def percent(value):
    return "无可用分母" if value is None else f"{value*100:.1f}%"


def pair(r):
    return f"{r['numerator']}/{r['denominator']}"


def summary(code,result):
    if code=="M01":
        return "，".join(f"{NAMES[k]} {r['value'] if r['value'] is not None else '—'}（{pair(r)}）" for k,r in result.items())
    if code in ("M02","M03","M04","M05","M07","M11"):
        return "，".join(f"{'人工对照' if code=='M03' and k=='manual' else NAMES.get(k,k)} {pair(r)}" for k,r in result.items())
    if code=="M06":return f"一致 {pair(result)}，缺失 {len(result['missing'])} 对"
    if code=="M08":
        return "，".join(f"{NAMES[k]} {r['p95_ms']} ms（超时 {r['timeouts']}）" for k,r in result.items())
    if code=="M09":
        return f"人工 {result['manual_avg_s']} 秒，辅助 {result['assisted_avg_s']} 秒，缩短 {percent(result['reduction'])}"
    if code=="M10":
        return f"全审 {pair(result['all_review'])}，复核后 {pair(result['verified'])}，严重漏审 {len(result['serious_misses'])} 份"


def highlights(code,result):
    if code=="M01":return [f"{NAMES[k]}另有 {r['unknown']} 位来源未知" for k,r in result.items()]
    if code=="M02":return [f"{NAMES[k]}未通过 {', '.join(r['failed']) or '无'}" for k,r in result.items()]
    if code=="M03":return [f"{NAMES[k]}未满观察期 {r['exclusions'].get('immature',0)} 人" for k,r in result.items()]
    if code=="M04":return [f"{NAMES[k]} · {r['turns']} 轮 · {sum(r['errors'].values())} 次规则未通过" for k,r in result.items()]
    if code=="M05":return [f"{NAMES[k]}耗时（秒）  "+", ".join(str(x["seconds"]) for x in r["scenarios"]) for k,r in result.items()]
    if code=="M06":return [f"改判后核对 {len(result['amended'])} 对，差异 {len(result['mismatches'])} 对"]
    if code=="M07":
        return [f"{NAMES[k]} · 首条引用 {pair(r['first_citation'])} · 平均召回 {percent(r['mean_recall_at5'])}" for k,r in result.items()]
    if code=="M08":
        return [f"{NAMES[k]}（毫秒）  "+", ".join(map(str,r['raw_ms'])) for k,r in result.items()]
    if code=="M09":
        counts=result["outcomes"]
        return [f"可行 {counts.get('feasible',0)} 组，约束冲突 {counts.get('conflict',0)} 组，限时未决 {counts.get('timeout',0)} 组"]
    if code=="M10":return [f"疑难 {len(result['flagged'])} 份，抽检 {len(result['sampled'])} 份，重叠 {len(result['overlap'])} 份"]
    if code=="M11":return [f"{NAMES[k]}缺测 {list(r['states'].values()).count('missing')} 人" for k,r in result.items()]


def compile_results(folder=DEFAULT):
    results={}
    for code in METRICS:
        file=folder/(code+".jsonl")
        observations=read(file)
        if not observations:raise ValueError(code+" 缺少样本")
        figures=score(code,observations)
        title,method,source=INFO[code]
        n=len({r["id"] for r in observations if code!="M08" or r["kind"]=="live"})
        results[code]=dict(title=title,n=n,method=method,source=source,summary=summary(code,figures),
                        notes=highlights(code,figures),values=figures,rows=len(observations),
                        sha256=sha256(file.read_bytes().replace(b"\r\n",b"\n")).hexdigest())
    retest=folder.parent/"retest"/"M08.jsonl"
    if folder.resolve()==DEFAULT.resolve() and retest.exists():
        values=score("M08",read(retest))
        result=results["M08"]
        result.update(retest=values,retest_sha256=sha256(retest.read_bytes().replace(b"\r\n",b"\n")).hexdigest())
        result["notes"]=["启用提交后唤醒，复测"+summary("M08",values),
                 *("首轮"+line for line in result["notes"]),*("复测"+line for line in highlights("M08",values))]
        result["summary"]="首轮"+result["summary"]+"。复测"+summary("M08",values)
    return dict(version=VERSION,scope="小样本功能验证，含模拟业务和人工动作。不能推断生产效果。",metrics=results)


def publish(report,folder=DEFAULT):
    from sqlalchemy import text
    from psycopg.types.json import Jsonb
    from ..db import connect
    from ..settings import Settings
    engine=connect(Settings.read())
    written=0
    try:
        with engine.begin() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(858,1601)"))
            for code,rec in report["metrics"].items():
                args=dict(code=code,v=report["version"],version=fingerprint(rec),r=Jsonb(rec),
                          d=Jsonb(dict(file=code+".jsonl",observations=read(folder/(code+".jsonl")))))
                res=c.execute(text("""INSERT INTO experiment(code,variant,input_version,details,results)
                       SELECT :code,:v,:version,:d,:r WHERE :version IS DISTINCT FROM (
                           SELECT input_version FROM experiment WHERE code=:code ORDER BY recorded_at DESC LIMIT 1)"""),args)
                written+=res.rowcount
    finally:engine.dispose()
    return written


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=DEFAULT)
    p.add_argument("--output",type=Path)
    p.add_argument("--verify",action="store_true")
    p.add_argument("--publish",action="store_true")
    args=p.parse_args()
    report=compile_results(args.data)
    for code,rec in report["metrics"].items():print(code,rec["title"],rec["summary"])
    if args.verify:
        if report!=json.loads((EVIDENCE/"metrics.json").read_text(encoding="utf8")):
            raise SystemExit("逐项计算结果与留存报告不一致")
        print("已核对 11 项指标和样本指纹")
    if args.output:args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    if args.publish:print("更新平台条目",publish(report,args.data))


if __name__=="__main__":main()
