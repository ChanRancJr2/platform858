"""Offline metric functions. No model calls, no database, no hidden case exclusions."""
from __future__ import annotations

from collections import Counter,defaultdict
from datetime import datetime,timedelta
from math import ceil
from statistics import mean
from itertools import groupby

DAY=timedelta(days=1)


def date(stamp):
    t=datetime.fromisoformat(stamp)
    if t.tzinfo is None:raise ValueError("时间必须有时区")
    return t


def ratio(a,b,scale=1):
    return round(a*scale/b,6) if b else None


def fraction(a,b,scale=1):
    return dict(numerator=a,denominator=b,value=ratio(a,b,scale))


def unique(items,key):
    seen={}
    for r in items:
        k=key(r)
        if k in seen and seen[k]!=r:raise ValueError("同一编号存在冲突记录")
        seen[k]=r
    return list(seen.values())


def quantile(values,p=.95):
    return sorted(values)[max(0,ceil(len(values)*p)-1)] if values else None


def group(items,field):
    output=defaultdict(list)
    for r in items:output[r[field]].append(r)
    return dict(output)


def consultation(records):
    reach=0
    people=set()
    unknown=set()
    excluded=Counter()
    contacts=[]
    for r in records:
        start=date(r["published"])
        if date(r["cutoff"])<start+7*DAY:
            excluded["immature"]+=1
            continue
        if r["views_7d"] is None or r["views_7d"]<0:
            excluded["missing_views"]+=1
            continue
        reach+=r["views_7d"]
        for ev in unique(r["contacts"],lambda e:e["id"]):
            flag="included"
            who=ev.get("person")
            if not start<=date(ev["at"])<start+7*DAY:flag="outside_7d"
            elif ev.get("intent") is not True:flag="insufficient_intent"
            elif not who:flag="unidentified"
            elif ev.get("source_known") is not True or r["channel"]=="unknown":
                flag="unknown_source"
                unknown.add(who)
            elif who in people:flag="duplicate_person"
            else:people.add(who)
            if flag!="included":excluded[flag]+=1
            contacts.append([ev["id"],flag])
    return dict(**fraction(len(people),reach,1000),unknown=len(unknown),exclusions=dict(excluded),contacts=contacts)


def m01(records):
    groups=group(records,"arm")
    peers=[Counter((r["channel"],r["topic"]) for r in items) for items in groups.values()]
    if peers and any(peer!=peers[0] for peer in peers[1:]):raise ValueError("渠道或主题不配对")
    return {arm:dict(**consultation(items),channels={ch:consultation(rs) for ch,rs in group(items,"channel").items()})
                     for arm,items in groups.items()}


def pass_rate(records,validate):
    results={}
    for arm,items in group(records,"arm").items():
        passing=[r["id"] for r in items if validate(r)]
        results[arm]=dict(**fraction(len(passing),len(items)),passed=passing,
                          failed=[r["id"] for r in items if r["id"] not in passing])
    return results


def m02(records):
    return pass_rate(records,lambda r:bool(r.get("rubric")) and all(v is True for v in r["rubric"].values()))


def payment_outcome(r):
    start=date(r["opened"])
    end=start+14*DAY
    if date(r["cutoff"])<end:return dict(state="immature")
    if not r.get("confirmed") or not start<=date(r["confirmed"])<end:return dict(state="not_confirmed")
    ledger=unique(r["payments"],lambda ev:ev["receipt"])
    settled=[ev for ev in ledger if start<=date(ev["verified"])<end]
    if any(e["cents"]<=0 for e in settled):raise ValueError("无效金额")
    credits={e["receipt"]:e["cents"] for e in settled if e["refund_of"] is None}
    for ev in settled:
        ref=ev["refund_of"]
        if ref is not None:
            if ref not in credits or credits[ref]<ev["cents"]:raise ValueError("退款与原单不匹配")
            credits[ref]-=ev["cents"]
    net=sum(credits.values())
    state="paid" if net else ("refunded" if credits else "no_payment")
    return dict(state=state,net_cents=net,duplicate_receipts=len(r["payments"])-len(ledger))


def m03(records):
    out={}
    for arm,items in group(records,"arm").items():
        first={}
        for r in sorted(items,key=lambda v:date(v["opened"])):
            if not r.get("person"):raise ValueError("缺少考生编号")
            first.setdefault(r["person"],r)
        observations={key:payment_outcome(r) for key,r in first.items()}
        counts=Counter(x["state"] for x in observations.values())
        stats=fraction(counts["paid"],len(first)-counts["immature"])
        out[arm]=dict(**stats,exclusions=dict(counts),observations=observations)
    return out


def m04(records):
    def passed(r):
        return bool(r["turns"]) and all(t.get("body") and t.get("flags")==[] for t in r["turns"])
    results=pass_rate(records,passed)
    for arm,items in group(records,"arm").items():
        results[arm]["errors"]=dict(Counter(flag for r in items for t in r["turns"] for flag in t["flags"]))
        results[arm]["turns"]=sum(len(r["turns"]) for r in items)
    return results


def m05(records):
    out={}
    for arm,items in group(records,"arm").items():
        results=[]
        for r in items:
            missing=sorted(set(r["required"])-set(r["located"]))
            elapsed=r.get("seconds")
            ok=bool(r["required"]) and not missing and elapsed is not None and 0<=elapsed<=180 and r["current"] is True
            results.append(dict(id=r["id"],missing=missing,passed=ok,seconds=elapsed))
        out[arm]=dict(**fraction(sum(x["passed"] for x in results),len(results)),scenarios=results)
    return out


def m06(records):
    diff=[]
    missing=[]
    for r in records:
        x,y=r.get("assessment"),r.get("tutor")
        keys=("numerator","denominator","digest","cutoff")
        if not x or not y or any(x.get(k) is None or y.get(k) is None for k in keys):
            missing.append(r["id"])
        elif any(x[k]!=y[k] for k in keys):diff.append(r["id"])
    return dict(**fraction(len(records)-len(diff)-len(missing),len(records)),missing=missing,mismatches=diff,
                amended=[r["id"] for r in records if r.get("amended")])


def m07(records):
    result={}
    for path in ("bm25","hybrid","hits"):
        n=mentions=relevant=hits=0
        recalls=[]
        missed=[]
        for r in records:
            gold=set(r["gold"])
            if not gold:raise ValueError("需参考证据")
            ranking=r[path][:5]
            found=gold&{x["code"] for x in ranking}
            hits+=int(bool(found))
            if not found:missed.append(r["id"])
            recalls.append(len(found)/len(gold))
            if ranking:
                mentions+=1
                first=ranking[0]
                relevant+=int(first["code"] in gold and first["location"] in r["locations"])
            n+=1
        result[path]=dict(**fraction(hits,n),missed=missed,mean_recall_at5=round(mean(recalls),6) if recalls else None,
                          first_citation=fraction(relevant,mentions),missing_citations=n-mentions)
    return result


def m08(records):
    results={}
    for arm,items in group(records,"arm").items():
        live=[r for r in items if r["kind"]=="live"]
        times=[r["ms"] for r in live]
        if any(t<0 for t in times):raise ValueError("负耗时")
        results[arm]=dict(n=len(live),p95_ms=quantile(times),median_rank_ms=quantile(times,.5),
                    timeouts=sum(r["ms"]>r["threshold_ms"] for r in live),raw_ms=times,
                    batch=len(items)-len(live),waves=len({r["wave"] for r in items}))
    return results


def m09(records):
    outcomes=Counter(r["solver"]["status"] for r in records)
    valid=[r for r in records if r["solver"]["status"]=="feasible"]
    manual=[sum(r["manual_s"].values()) for r in valid]
    assisted=[sum(r["assisted_s"].values())+r["measured_ms"]/1000 for r in valid]
    return dict(outcomes=dict(outcomes),manual_avg_s=round(mean(manual),3) if manual else None,
                assisted_avg_s=round(mean(assisted),3) if assisted else None,
                reduction=ratio(sum(manual)-sum(assisted),sum(manual)),feasible=len(valid))


def m10(records):
    doubtful={r["id"] for r in records if r["flags"] or r.get("points") is None}
    audit={r["id"] for r in records if r["sampled"]}
    mandatory={r["id"] for r in records if r["must_inspect"] or r.get("expected") is None
        or r.get("points") is None or abs(r["points"]-r["expected"])>=2}
    reviewed=doubtful|audit
    return dict(all_review=fraction(len(records),len(records)),verified=fraction(len(reviewed),len(records)),
                flagged=sorted(doubtful),sampled=sorted(audit),overlap=sorted(doubtful&audit),
                must_inspect=sorted(mandatory),serious_misses=sorted(mandatory-reviewed))


def m11(records):
    results={}
    arms=group(records,"arm")
    controls=[Counter((x["paired"],x["minutes"],x["difficulty"]) for x in items) for items in arms.values()]
    if controls and any(g!=controls[0] for g in controls[1:]):raise ValueError("组间时长或难度不匹配")
    for arm,items in arms.items():
        items=unique(items,lambda r:r["person"])
        states={}
        for r in items:
            start=date(r["assigned"])
            a=r["attempt"]
            if not a:status="missing"
            elif not start+7*DAY<=date(a["at"])<start+8*DAY:status="outside_day7"
            elif a["unseen"] is not True:status="seen"
            elif a["hints"] or a["independent"] is not True or a["first"] is not True:status="assisted"
            elif a["correct"] is not True:status="incorrect"
            else:status="correct"
            states[r["person"]]=status
        results[arm]=dict(**fraction(sum(s=="correct" for s in states.values()),len(items)),states=states)
    return results


METRICS={f"M{i:02}":fn for i,fn in enumerate((m01,m02,m03,m04,m05,m06,m07,m08,m09,m10,m11),1)}


def score(code,records):
    if any(r.get("metric",code)!=code for r in records):raise ValueError(code+" 包含其他指标")
    rows=unique(records,lambda r:(r.get("arm"),r["id"]))
    return METRICS[code](rows)
