"""Synthetic admissions exports -> restricted originals -> redacted cases -> shared facts."""
from __future__ import annotations
from collections import defaultdict,Counter
from datetime import datetime,timedelta
from itertools import groupby
import re
import json
import polars as pl
from sqlalchemy import text
from psycopg.types.json import Jsonb

from .db import audit,row,rows
from .fixtures import DATASET,DAY,YEAR,TOPICS,fingerprint


def messages():
    cases=[
        ("时间安排","在职备考，每天下班才有空。","先问每周空闲，再给一周学习量和回看说明。","weekly","won"),
        ("时间安排","白天上班，晚上能跟上课吗？","展示每周学习量，确认能否周末复习。","weekly","lost"),
        ("基础薄弱","数学基础不稳，卷积听不懂怎么办？","先看端点示意，再安排一次入门试听。","conv-clip","won"),
        ("基础薄弱","刚开始学，可以试听卷积吗？","先发课程样章，问卡在哪一步。","conv-note","unknown"),
        ("课后指导","听懂了自己做不出来，怎么练？","区分选错方法和中途算错，再对比批改。","feedback","won"),
        ("课后指导","作业能改几次？","问清预算并查当前批改频次，不能使用旧报价。","weekly","lost"),
        ("预算","预算有限，有哪些班型？","确认届别与预算，再按有效期查价格。","weekly","unknown"),
        ("预算","原来有 860 元的优惠吗？","历史优惠已过期，核对本期价。","weekly","lost"),
    ]
    for i,(tag,ask,reply,asset,outcome) in enumerate(cases):
        for j,(speaker,body) in enumerate([("student",ask),("advisor",reply),("student","这个我收到了，想继续了解。")]):
            rec={"message_id":f"syn-{i}-{j}","alias":f"模拟考生{i+1}","granted":True,
                 "at":f"2026-11-{11+i+(j==2):02}T{['19:00','19:02','10:03'][j]}:00+08:00",
                 "speaker":speaker,"text":body,"intent":tag if j<2 else "",
                 "stage":"基础阶段" if i<4 else "强化阶段","asset":asset if j==1 else "",
                 "outcome":outcome if j==2 else ""}
            yield rec
            if j==1 and i in (0,2): yield rec.copy()
    yield {**rec,"message_id":"rejected","granted":False,"alias":"未授权示例"}


def normalize(raw):
    if not raw: raise ValueError("empty export")
    # A denied duplicate invalidates the entire message.
    df=pl.DataFrame(raw)
    valid=df.filter(pl.col("granted").all().over("message_id"))
    valid=valid.unique(subset=["message_id"],keep="first",maintain_order=True)
    names={k:"id-"+fingerprint([DATASET,k])[:12] for k in valid["alias"].unique()}
    clean=(valid.with_columns(
        pl.col("alias").replace_strict(names).alias("person"),
        pl.col("text").str.replace_all(r"1[3-9]\d{9}","[手机已遮盖]").str.replace_all(
            r"[\w.-]+@[\w.-]+\.\w+","[邮箱已遮盖]").str.replace_all(r"模拟考生\d+","[学员]").alias("text")
    ).drop("alias","granted").sort("person","at","message_id")).to_dicts()
    return clean


def split(clean):
    cases=[]
    for who,events in groupby(clean,key=lambda r:r["person"]):
        active=None
        for r in events:
            t=datetime.fromisoformat(r["at"])
            follows=bool(re.match("这个|那[段个]|上次|听完|还是",r["text"]))
            same=active and (r["intent"]==active["concern"] or (not r["intent"] and follows))
            if not (same and (t-last)<=timedelta(hours=48)):
                active=dict(id=r["message_id"],person=who,dialogue=[],concern=r["intent"] or "待核实",
                            strategy="",assets=[],outcome="unknown",stage=r["stage"])
                cases.append(active)
            if r["speaker"]=="advisor": active["strategy"]=r["text"]
            if r["asset"]: active["assets"].append(r["asset"])
            if r["outcome"]: active["outcome"]=r["outcome"]
            active["dialogue"].append({k:r[k] for k in ("message_id","at","speaker","text","asset")})
            last=t
    return cases


def ingest(c,raw=None):
    raw=list(messages()) if raw is None else raw
    clean=normalize(raw)
    cases=split(clean)
    batch=fingerprint(raw)
    accepted=[r for r in raw if r["message_id"] in {item["message_id"] for item in clean}]
    summary=dict(input=len(raw),denied=len(raw)-len(accepted),duplicates=len(accepted)-len(clean),
                 messages=len(clean),cases=len(cases),outcomes=dict(Counter(x["outcome"] for x in cases)))
    rec=row(c,"""INSERT INTO intake(batch,source_group,source_version,original,normalized,summary)
          VALUES(:b,:src,:ver,:raw,:norm,:summary) ON CONFLICT DO NOTHING RETURNING batch""",
          b=batch,src=DATASET,ver="export.1",raw=Jsonb(accepted),norm=Jsonb(clean),summary=Jsonb(summary))
    if rec:
        for x in cases:
            c.execute(text("""INSERT INTO conversation_case(id,batch,person,dialogue,concern,strategy,assets,outcome,stage)
                VALUES(:id,:batch,:person,:dialogue,:concern,:strategy,:assets,:outcome,:stage)
                ON CONFLICT (id) DO NOTHING"""),dict(x,batch=batch,dialogue=Jsonb(x["dialogue"])))
        audit(c,"demo","data","intake",batch,**summary)
    return dict(summary,batch=batch[:12],reused=not bool(rec))


def cases_for(c,concern,person,at,query=None):
    matches=rows(c,"""SELECT id,concern,strategy,assets,outcome,dialogue->0->>'text' AS excerpt
        FROM conversation_case
        WHERE concern=:concern AND person<>:p AND
        CAST(dialogue->-1->>'at' AS timestamptz)<:at ORDER BY outcome, id LIMIT 24""",
        concern=concern,p=person,at=at)
    excerpts=[m.pop("excerpt") or m["concern"] for m in matches]
    if not query or not matches:return matches[:4]
    from .inference import rerank
    # Rank on the initial inquiry, never on a person's identity, advice or eventual outcome.
    for m,score in zip(matches,rerank(query[:300],excerpts),strict=True):m["score"]=round(float(score),5)
    ranked=sorted(matches,key=lambda m:(-m["score"],m["id"]))
    contrasting=[]
    for outcome in ("won","lost","unknown"):
        best=next((m for m in ranked if m["outcome"]==outcome),None)
        if best:contrasting.append(best)
    return (contrasting+[m for m in ranked if m not in contrasting])[:4]


def cluster_questions(examples,vectors,threshold=.65):
    """Complete-link grouping within stage and reviewed concern. A bridge does not merge distant questions."""
    import math
    pairs=list(zip(examples,vectors,strict=True))
    norms=[math.sqrt(sum(x*x for x in v)) for v in vectors]
    def cosine(i,j):
        n=norms[i]*norms[j]
        return sum(x*y for x,y in zip(vectors[i],vectors[j],strict=True))/n if n else 0.
    groups=[]
    for i,(item,_) in enumerate(pairs):
        best=None
        for group in groups:
            if (group["stage"],group["concern"])!=(item["stage"],item["concern"]):continue
            similarity=min(cosine(i,j) for j in group["ids"])
            if similarity>=threshold and (not best or similarity>best[0]):best=(similarity,group)
        if best:
            score,group=best
            group["ids"].append(i)
            group["min_similarity"]=min(group["min_similarity"],score)
        else:
            groups.append(dict(stage=item["stage"],concern=item["concern"],ids=[i],min_similarity=1.))
    for g in groups:
        g["min_similarity"]=round(g["min_similarity"],4) if len(g["ids"])>1 else None
        g["ids"]=[examples[i]["id"] for i in g["ids"]]
    return groups


def question_index(engine):
    from .inference import embed
    from .search import ENCODER
    with engine.connect() as c:
        examples=rows(c,"""SELECT id,stage,concern,dialogue->0->>'text' AS question
            FROM conversation_case WHERE dialogue->0->>'speaker'='student' ORDER BY id""")
        if not examples:return None
        key=fingerprint([ENCODER,"complete-link-v1",examples])
        old=row(c,"""SELECT output FROM checkpoint WHERE module='data' AND scope='cases'
            AND node='cluster' AND revision=1 AND dependencies=:k""",k=key)
        if old:return old["output"]
    vectors=embed([q["question"] for q in examples])
    result=dict(model=ENCODER,threshold=.65,method="complete-link",count=len(vectors),
                clusters=cluster_questions(examples,vectors))
    with engine.begin() as c:
        c.execute(text("""INSERT INTO checkpoint(module,scope,node,revision,dependencies,output)
                VALUES ('data','cases','cluster',1,:k,:out) ON CONFLICT DO NOTHING"""),dict(k=key,out=Jsonb(result)))
        audit(c,"demo","data","cases.cluster",key,model=ENCODER,examples=len(vectors),groups=len(result["clusters"]))
    return result


def group_stats(c):
    groups=rows(c,"""SELECT concern,stage,count(*) AS total, count(*) FILTER(WHERE outcome='won') AS won,
            count(*) FILTER(WHERE outcome='lost') AS lost,count(*) FILTER(WHERE outcome='unknown') AS pending
            FROM conversation_case GROUP BY concern,stage ORDER BY total DESC,concern""")
    latest=row(c,"""SELECT output FROM checkpoint WHERE module='data' AND scope='cases'
        AND node='cluster' ORDER BY at DESC LIMIT 1""")
    for group in groups:
        matching=[s for s in latest["output"]["clusters"] if s["stage"]==group["stage"]
                  and s["concern"]==group["concern"]] if latest else []
        group["clusters"]=matching if sum(len(x["ids"]) for x in matching)==group["total"] else []
        group["nearby"]=sum(len(s["ids"])-1 for s in group["clusters"])
    return groups


def reconciliation(c):
    return rows(c,"""WITH paid AS (
       SELECT t.person,b.id::text AS registration,b.group_code,b.cohort FROM booking b JOIN thread t ON t.id=b.thread_id
       JOIN payment p ON p.booking_id=b.id WHERE b.confirmed_at IS NOT NULL
       GROUP BY t.person,b.id,b.group_code,b.cohort
       HAVING sum(CASE WHEN p.refund_of IS NULL THEN p.cents ELSE -p.cents END)>0
    ) SELECT coalesce(p.person,r.person) AS person,coalesce(p.registration,r.registration) AS registration,
          coalesce(p.group_code,r.group_code) AS group_code,
          CASE WHEN p.registration IS NULL THEN '在班无缴费记录'
               WHEN r.registration IS NULL THEN '已缴费未入班' ELSE '已核对' END AS status
          FROM paid p FULL JOIN (SELECT * FROM roster WHERE active) r
             USING (registration,cohort,group_code,person)
          ORDER BY person,registration""")


def conversions(c,as_of):
    return rows(c,"""WITH cohort AS (
        SELECT t.person, t.channel,t.opened_at, b.id, b.confirmed_at,t.cohort
        FROM thread t LEFT JOIN booking b ON b.thread_id=t.id
        WHERE t.opened_at+interval '14 days'<=:cutoff
    ), grouped AS (
      SELECT x.person,x.cohort,x.channel,(x.opened_at AT TIME ZONE 'Asia/Shanghai')::date as started,
        x.confirmed_at >= x.opened_at AND x.confirmed_at < x.opened_at+interval '14 days' AND
        sum(CASE WHEN p.refund_of IS NULL THEN p.cents ELSE -p.cents END)>0 AS converted
        FROM cohort x LEFT JOIN payment p ON p.booking_id=x.id AND p.verified_at>=x.opened_at
            AND p.verified_at<x.opened_at+interval '14 days'
        GROUP BY x.person,x.cohort,x.channel,x.opened_at,x.confirmed_at
    ) SELECT channel,started,cohort,count(*) AS persons,count(*) FILTER (WHERE converted) AS paid
      FROM grouped GROUP BY cohort,channel,started ORDER BY started""",cutoff=as_of)


def performance(c,cutoff=None):
    """Seven days per current published edition. Synthetic horizon uses only events already recorded."""
    return rows(c,"""WITH publication AS (
      SELECT w.id,w.channel,p.topic,e.title,w.published_at,w.published_revision AS revision,w.views,
             w.published_at+interval '7 days' AS deadline
      FROM work w JOIN project p ON p.id=w.project_id JOIN edition e ON e.work_id=w.id
        AND e.revision=w.published_revision WHERE w.published_at IS NOT NULL
    ), people AS (
      SELECT w.id,t.person,bool_or(i.content ~ '(报名|试听|预算|班型|课时|课程|报班|学费|价格|答疑|批改|回放|收费|跟班)') AS intent
        FROM publication w JOIN thread t ON t.work_id=w.id AND t.channel=w.channel
          AND t.opened_at>=w.published_at AND t.opened_at<w.deadline
        JOIN inbound i ON i.thread_id=t.id AND i.at>=w.published_at AND i.at<w.deadline
        WHERE i.at<=coalesce(CAST(:end AS timestamptz),w.deadline)
        GROUP BY w.id,t.person
    ), counts AS (
      SELECT id,count(*) AS contacts,count(*) FILTER (WHERE intent) AS qualified
      FROM people GROUP BY id
    )
    SELECT w.*,coalesce(p.contacts,0) AS contacts,coalesce(p.qualified,0) AS qualified,
      CASE WHEN w.deadline<=coalesce(CAST(:end AS timestamptz),w.deadline)
           THEN round(1000.0*coalesce(p.qualified,0)/nullif(w.views,0),2) END AS per_thousand
    FROM publication w LEFT JOIN counts p ON p.id=w.id ORDER BY w.published_at DESC,w.id""",end=cutoff)


def acquisition(c):
    return rows(c,"""SELECT channel,count(DISTINCT (cohort,person)) AS people
        FROM thread WHERE work_id IS NULL GROUP BY channel ORDER BY channel""")


def material_feedback(c):
    """Count a thread once per edition and concern, starting with its first receipt."""
    from .sales import concern
    events=rows(c,"""WITH deliveries AS (
         SELECT o.thread_id,o.through,o.receipt,o.at AS sent,p->>'code' AS code,
                p->>'revision' AS rev,p->>'name' AS name,p->>'location' AS location,
                o.facts->>'concern' AS concern
         FROM outbound o,LATERAL jsonb_array_elements(o.attachments) p WHERE o.receipt IS NOT NULL
       ), first_delivery AS (
         SELECT DISTINCT ON (code,rev,concern,thread_id) * FROM deliveries
         ORDER BY code,rev,concern,thread_id,sent,through
       )
       SELECT s.*,i.seq,i.at,i.content FROM first_delivery s LEFT JOIN inbound i
         ON i.thread_id=s.thread_id AND i.seq>s.through AND i.at>=s.sent
         AND i.at<s.sent+interval '7 days' AND i.content IS NOT NULL
       ORDER BY s.code,s.rev,s.concern,s.sent DESC,s.thread_id,i.at,i.seq""")
    grouped={}
    for event in events:
        key=(event["code"],event["rev"],event["concern"])
        threads=grouped.setdefault(key,{})
        sample=threads.setdefault(event["thread_id"],{k:event[k] for k in
                         ("thread_id","sent","receipt","name","location","through")})
        if "followup" not in sample and event["content"] and concern(event["content"])==event["concern"]:
            sample["followup"]=dict(seq=event["seq"],at=event["at"],excerpt=event["content"][:100])
    result=[]
    for (code,rev,tag),threads in grouped.items():
        examples=list(threads.values())
        repeated=sum("followup" in x for x in examples)
        result.append(dict(code=code,rev=rev,concern=tag,received=len(examples),repeated=repeated,
            name=examples[0]["name"],ratio=round(repeated/len(examples),6),examples=examples))
    return sorted(result,key=lambda x:-x["received"])


def snapshot(c,cutoff):
    stats=rows(c,"""WITH assigned AS (
        SELECT p.id AS paper,unnest(p.roster) AS person FROM paper p WHERE p.created_at<=:cutoff
    ), last AS (
        SELECT DISTINCT ON (s.paper_id,s.person) s.paper_id,s.person,s.id,s.version,s.state,s.round
        FROM submission s WHERE s.created_at<=:cutoff
        ORDER BY s.paper_id,s.person,s.round DESC
    ) SELECT a.person,a.paper::text AS paper,CASE
        WHEN s.id IS NULL THEN '未交'
        WHEN g.submission_id IS NULL THEN '待评'
        WHEN EXISTS (SELECT 1 FROM practice p JOIN attempt i ON i.practice_id=p.id
            WHERE p.submission_id=g.submission_id AND p.version=g.version
            AND i.correct AND i.hint>0 AND i.created_at<=:cutoff) THEN '提示后订正'
        WHEN EXISTS (SELECT 1 FROM practice p WHERE p.submission_id=g.submission_id AND p.version=g.version
             AND p.created_at<=:cutoff) THEN '答错'
        ELSE '独立答对' END AS state, g.points,g.version,s.round
        FROM assigned a LEFT JOIN last s ON s.paper_id=a.paper AND a.person=s.person
        LEFT JOIN LATERAL (SELECT * FROM grade WHERE submission_id=s.id AND final AND issued_at<=:cutoff
          ORDER BY version DESC LIMIT 1) g ON true
        ORDER BY a.paper,a.person""",cutoff=cutoff)
    data=dict(counts=dict(Counter(item["state"] for item in stats)),people=stats,assigned=len(stats))
    d=fingerprint(data)
    ident=row(c,"""INSERT INTO report(kind,cutoff,digest,data) VALUES ('learning',:t,:d,:x)
               ON CONFLICT(kind,cutoff,digest) DO UPDATE SET digest=excluded.digest RETURNING id""",
               t=cutoff,d=d,x=Jsonb(data))
    return dict(id=str(ident["id"]),digest=d[:12],cutoff=cutoff,**data)


STATES=("未交","待评","答错","提示后订正","独立答对")


def learning(c,person=None,report_id=None):
    report=row(c,"""SELECT id,digest,cutoff,data FROM report WHERE kind='learning'
          AND (CAST(:id AS uuid) IS NULL OR id=CAST(:id AS uuid))
          ORDER BY cutoff DESC,recorded_at DESC,id LIMIT 1""",id=report_id)
    if not report:return None
    population=[i for i in report["data"]["people"] if person is None or i["person"]==person]
    counts=Counter(r["state"] for r in population)
    return dict(id=str(report["id"]),digest=report["digest"][:12],cutoff=report["cutoff"].isoformat(),
                denominator=len(population),counts={key:counts[key] for key in STATES},scope="个人" if person else "全班")
