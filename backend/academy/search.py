"""Version-aware Elasticsearch/BGE retrieval, pgvector ranking and linked evidence."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime,timezone
from functools import lru_cache
from time import perf_counter
import json
from uuid import UUID

import networkx as nx
from elasticsearch import Elasticsearch,helpers
from redis import Redis,RedisError
from sqlalchemy import text

from .db import row,rows,audit
from .fixtures import YEAR,DATASET,TOPICS,fingerprint,seed
from .settings import Settings,LOCAL
from .inference import embed,rerank,runner

INDEX="course858-passages-v1"
ENCODER="BAAI/bge-small-zh-v1.5@7999e1d3"


def elastic(settings):
    return Elasticsearch(settings.search,request_timeout=12,max_retries=0)


def scoped(c,module,cohort=YEAR,course="858"):
    return rows(c,"""SELECT k.id AS chunk_id,k.body AS passage,s.id,s.code,s.name,s.topic,s.body,s.media,
            s.location,s.revision,s.kind,s.attributes,k.encoder FROM chunk k JOIN source s ON k.source_id=s.id
            WHERE s.course=:course AND s.cohort=:y AND s.active AND :m=ANY(s.permitted)
            ORDER BY k.id""",y=cohort,course=course,m=module)


def rebuild(engine,settings,only=None):
    """Update only changed embeddings. Idempotent ES upserts are scoped by the SQL release."""
    with engine.connect() as c:
        entries=rows(c,"""SELECT k.id,k.body,k.encoder,s.name,s.topic,s.code,s.active,s.revision,
            k.embedding IS NULL AS missing FROM chunk k JOIN source s ON k.source_id=s.id
            WHERE CAST(:code AS text) IS NULL OR s.code=:code ORDER BY k.id""",code=only)
    missing=[r for r in entries if r["active"] and (r["missing"] or r["encoder"]!=ENCODER)]
    if missing:
        encoded=embed([r["name"]+" "+r["body"] for r in missing])
        with engine.begin() as c:
            for item,vector in zip(missing,encoded,strict=True):
                c.execute(text("""UPDATE chunk SET embedding=CAST(:v AS public.vector),encoder=:version
                  WHERE id=:id AND body=:body"""),dict(v=json.dumps(vector),version=ENCODER,id=item["id"],body=item["body"]))
    with elastic(settings) as es:
        if not es.indices.exists(index=INDEX):
            es.indices.create(index=INDEX,settings={"number_of_shards":1,"number_of_replicas":0},
                  mappings={"properties":{"passage":{"type":"text","analyzer":"cjk","similarity":"BM25"},
                           "topic":{"type":"keyword"},"revision":{"type":"integer"}}})
        updates=[{"_index":INDEX,"_id":str(r["id"]),"_source":{"passage":r["name"]+" "+r["body"],
                  "topic":r["topic"],"revision":r["revision"]}} for r in entries if r["active"]]
        if updates:
            n,_=helpers.bulk(es,updates,refresh=True)
        else: n=0
        old=[str(r["id"]) for r in entries if not r["active"]]
        if old:
            es.delete_by_query(index=INDEX,query={"ids":{"values":old}},refresh=True,conflicts="proceed")
    report=dict(encoded=len(missing),indexed=n,removed=len(old),model=ENCODER,scope=only or "all")
    with engine.begin() as c:
        audit(c,"demo","platform","index.rebuild",INDEX,**report)
    return report


def rewrite(query):
    groups=[(("卷积","两个框","矩形","重叠","梯形","翻转"),"连续时间卷积 矩形 重叠区间"),
            (("采样","混叠","取样","采得","奈奎斯特"),"理想采样 采样频率 混叠"),
            (("时移","左移","右移","平移方向","平移后"),"信号时移 波形 区间"),
            (("上班","在职","没时间","晚间","回放"),"一周学习量 在职 回看"),
            (("基础差","入门","跟不上","听不懂"),"基础薄弱 试听 反馈")]
    return query+" "+" ".join(s for keys,s in groups if any(k in query for k in keys))


def fuse(lanes,k=60):
    totals=Counter()
    for lane in lanes:
        for pos,key in enumerate(lane,1): totals[key]+=1/(k+pos)
    return sorted(totals,key=lambda k:(-totals[k],k)),totals


def cache_query(settings,text,scope):
    digest=fingerprint([ENCODER,scope,text])
    client=Redis.from_url(settings.redis,socket_timeout=1,socket_connect_timeout=1)
    key="qv:"+digest
    with client:
        try:
            cached=client.get(key)
            if cached:
                data=json.loads(cached)
                if len(data)==512:return data,True
        except (RedisError,ValueError,TypeError):pass
        vector=embed(["为这个句子生成表示以用于检索相关文章："+text])[0]
        try:client.set(key,json.dumps(vector),ex=1800)
        except RedisError:pass
        return vector,False


def neighbors(items,first,family=None,anchors=()):
    """Graph nodes are source versions, not chunks. A family must link through its question record."""
    graph=nx.Graph()
    sources={"source:"+r["code"]:r for r in items.values()}
    for key,r in sources.items():
        if not anchors:graph.add_edge(key,"topic:"+r["topic"])
        if r["attributes"].get("lesson"):
            graph.add_edge(key,"lesson:"+r["attributes"]["lesson"])
        if family and r["code"] in anchors:
            graph.add_edge(key,"family:"+family)
    start="family:"+family if family and anchors else "source:"+items[first]["code"]
    if start not in graph:return []
    paths=nx.single_source_shortest_path(graph,start,cutoff=3)
    return [{"path":p,"code":sources[k]["code"],"location":sources[k]["location"]}
            for k,p in paths.items() if k in sources and k!=start][:8]


def public_hit(record,score):
    return dict(id=str(record["id"]),code=record["code"],title=record["name"],topic=record["topic"],
                kind=record["kind"],location=record["location"],revision=record["revision"],
                text=record["body"],passage=record["passage"],score=round(float(score),6))


def retrieve(engine,settings,query,module="platform",cohort=YEAR,course="858",*,family=None,depth=5,codes=None):
    start=perf_counter()
    question=query.strip()
    if not 1<=len(question)<=280: raise ValueError("请输入 1–280 字的检索问题")
    q=rewrite(question).strip()
    with engine.connect() as c:
        corpus=scoped(c,module,cohort,course)
        anchors={r["code"] for r in rows(c,"""SELECT DISTINCT s.code FROM question q
            JOIN source s ON s.id=q.source_id WHERE q.family=:family AND q.active
            AND s.course=:course AND s.cohort=:year""",family=family,year=cohort,course=course)} if family else set()
    if codes is not None:corpus=[r for r in corpus if r["code"] in codes]
    if not corpus: return {"hits":[],"bm25":[],"hybrid":[],"trace":[],"reason":"没有获准资料"}
    items={str(r["chunk_id"]):r for r in corpus}
    ids=list(items)
    release=fingerprint([module,course,cohort,ids])
    vector,cached=cache_query(settings,q,release)
    with elastic(settings) as es:
        data=es.search(index=INDEX,query={"bool":{"filter":[{"ids":{"values":ids}}],
             "must":[{"match":{"passage":q}}]}},size=min(40,len(ids)),source=False)
    lexical={h["_id"]:h["_score"] for h in data["hits"]["hits"] if h["_id"] in items}
    with engine.connect() as c:
        matches=rows(c,"""SELECT id,1-(embedding <=> CAST(:q AS public.vector)) AS score
                FROM chunk WHERE id=ANY(CAST(:ids AS uuid[])) AND encoder=:model
                ORDER BY embedding <=> CAST(:q AS public.vector),id LIMIT 40""",
                ids=ids,q=json.dumps(vector),model=ENCODER)
    if not matches: raise RuntimeError("未建立向量索引，请先更新索引")
    dense={str(r["id"]):r["score"] for r in matches}
    hybrid,totals=fuse([lexical,dense])
    selected=hybrid[:min(16,len(hybrid))]
    predicted=rerank(question,[items[k]["name"]+" "+items[k]["passage"] for k in selected])
    scores=dict(zip(selected,predicted,strict=True))
    ranked=sorted(selected,key=lambda k:(-scores[k],k))
    links=neighbors(items,ranked[0],family,anchors)
    # A separate post-inference query rejects a revoked or superseded release even on a cache hit.
    with engine.connect() as c:
        latest=scoped(c,module,cohort,course)
    if codes is not None:latest=[r for r in latest if r["code"] in codes]
    if [str(x["chunk_id"]) for x in latest]!=ids:
        raise PermissionError("资料版本或权限变化，请重新检索")

    def show(sequence,values):
        parents=set()
        result=[]
        for k in sequence:
            record=items[k]
            if record["id"] in parents: continue
            result.append(public_hit(record,values[k]))
            parents.add(record["id"])
            if len(result)>=depth:break
        return result
    return dict(query=question,rewritten=q,release=release[:12],hits=show(ranked,scores),
                bm25=show(lexical,lexical),vector=show(dense,dense),hybrid=show(hybrid,totals),graph=links,
                trace=["授权过滤","父子分块","BM25","BGE + pgvector","RRF","交叉编码器","关联资料核验"],
                cache=cached,ms=round(1000*(perf_counter()-start)),count=len(ids))


def investigate(engine,settings,query,module,family):
    """Find a primary citation, then resolve only missing sources on the recorded lesson path."""
    first=retrieve(engine,settings,query,module,family=family,depth=1)
    linked={edge["code"] for edge in first.get("graph",[]) if edge["path"][0]=="family:"+family}
    need={"note","video"}
    evidence=[h for h in first["hits"] if h["code"] in linked and h["kind"] in need]
    missing=need-{h["kind"] for h in evidence}
    rounds=[dict(step="定位首条证据",codes=[h["code"] for h in evidence],missing=sorted(missing),
                 ms=first.get("ms",0))]
    remaining=linked-{x["code"] for x in evidence}
    if missing and remaining:
        focus=" ".join({"note":"讲义 推导","video":"试听 时间码"}[k] for k in sorted(missing))
        extra=retrieve(engine,settings,query[:145]+" "+focus,module,family=family,codes=remaining)
        found=[x for x in extra["hits"] if x["kind"] in missing and x["code"] in remaining]
        evidence+=found
        missing-=set(x["kind"] for x in found)
        rounds.append(dict(step="沿母题和课次补查",codes=[x["code"] for x in found],
                           missing=sorted(missing),ms=extra.get("ms",0)))
        first["trace"].append("沿母题和课次补查")
    if missing:first["trace"].append("依据不足，转教师核对")
    first.update(hits=evidence,rounds=rounds)
    return first


if __name__=="__main__":
    from .db import connect
    settings=Settings.read()
    engine=connect(settings)
    with engine.begin() as c: seed(c)
    print(rebuild(engine,settings))
    q="两个矩形做卷积为什么有平台？"
    for _ in range(2):
        result=retrieve(engine,settings,q)
        print([h["code"] for h in result["hits"]],result["ms"],result["cache"])
        assert result["hits"][0]["topic"]=="conv"
        assert all(h["code"] not in ("private","revoked") for h in result["hits"])
    print(runner.model_devices)
