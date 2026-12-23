"""Synthetic 858 problems, cross-cohort matching, bounded symbolic checks and CP-SAT."""
from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import re
from time import perf_counter

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from .db import row,rows,audit
from .fixtures import COURSE,TOPICS,uid,fingerprint
from .gateway import TRIAL,call

KINDS={"choice":"选择题","number":"数值题","proof":"推导题"}
POINTS={"choice":2,"number":3,"proof":5}
MINUTES={"choice":2,"number":4,"proof":7}
MISTAKES={"conv":"范围定位","shift":"时移方向","sample":"采样条件"}


def equivalent(attempt,expected):
    """Arithmetic fragments only. Never execute user expressions or pass raw text to sympify."""
    import sympy as sp
    def expression(s):
        if not isinstance(s,str) or not 1<=len(s)<=100 or not re.fullmatch(r"[\d.+*/^() t-]+",s):
            raise ValueError("unsupported syntax")
        tree=ast.parse(s.strip().replace("^","**"),mode="eval")
        if len(list(ast.walk(tree)))>55: raise ValueError("expression too large")
        def visit(node):
            if isinstance(node,ast.Name) and node.id=="t": return sp.Symbol("t",real=True)
            if isinstance(node,ast.Constant) and type(node.value) in (int,float) and abs(node.value)<=100000:
                return sp.Rational(str(node.value))
            if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.USub,ast.UAdd)):
                return (-1 if isinstance(node.op,ast.USub) else 1)*visit(node.operand)
            if isinstance(node,ast.BinOp) and isinstance(node.op,(ast.Add,ast.Sub,ast.Mult,ast.Div,ast.Pow)):
                a,b=visit(node.left),visit(node.right)
                if isinstance(node.op,ast.Add):return a+b
                if isinstance(node.op,ast.Sub):return a-b
                if isinstance(node.op,ast.Mult):return a*b
                if isinstance(node.op,ast.Div) and not b.free_symbols and b!=0:return a/b
                if isinstance(node.op,ast.Pow) and isinstance(node.right,ast.Constant) and b in (2,3):
                    if any(isinstance(k,ast.Pow) for k in ast.walk(node.left)):raise ValueError("nested power")
                    return a**b
            raise ValueError("unsupported operation")
        return visit(tree.body)
    try: return bool((expression(attempt)-expression(expected)).expand()==0)
    except (ValueError,SyntaxError,TypeError,ZeroDivisionError,OverflowError):return False


def number(value,expected,unit):
    match=re.fullmatch(r"\s*(-?\d{1,7}(?:\.\d{1,10})?)\s*([a-zA-Zμ秒毫微千赫兹]*)\s*",str(value))
    if not match:return False
    factors={"s":{"s":1,"秒":1,"ms":.001,"毫秒":.001},
             "kHz":{"kHz":1,"khz":1,"千赫兹":1,"Hz":.001,"hz":.001,"赫兹":.001},
             "μs":{"μs":1,"us":1,"微秒":1,"ms":1e3,"s":1e6},"":{"":1}}
    if match[2] not in factors[unit]:return False
    return abs(float(match[1])*factors[unit][match[2]]-float(expected))<=1e-5


def question(topic,kind,n,variant=0):
    """Different parameterizations share a family. Difficulty and selection are stable."""
    a=n+2
    b=a+2+variant
    if topic=="conv":
        value=a
        unit="s"
        prompt=f"两个单位高度矩形的支撑区间为 [0,{a}] s、[0,{b}] s。在 t={a+1} s 时，卷积的重叠区间长度是多少？"
        step=f"min({a},{a+1})-max(0,{a+1}-{b})"
        expression=f"{a}-0"
        tip="先写 [0,a] 与 [t-b,t] 的交集，再用上界减下界。"
    elif topic=="sample":
        value=2*b
        unit="kHz"
        prompt=f"带限信号最高频率为 {b} kHz。写出理想采样的奈奎斯特速率（临界值），实际选取需留余量。"
        step=f"2×{b}"
        expression=f"2*{b}"
        tip="普通频率用 Hz 表示，奈奎斯特速率是最高频率的两倍。"
    else:
        value=a+b
        unit="s"
        prompt=f"x(t) 支撑区间为 [{a},{a+3}] s。对 y(t)=x(t-{b})，求新支撑区间的左端点。"
        step=f"t-{b}={a}"
        expression=f"{a}+{b}"
        tip="把括号内的自变量代回原区间，先求新的左端点。"
    expected=dict(value=str(value),unit=unit,expr=expression,step=step)
    choices=[]
    if kind=="choice":
        choices=[str(value-1)+" "+unit,str(value)+" "+unit,str(value+1)+" "+unit,str(value+3)+" "+unit]
        rotate=(n+variant)%4
        choices=choices[rotate:]+choices[:rotate]
        expected["letter"]="ABCD"[choices.index(str(value)+" "+unit)]
        prompt+="\n"+"　".join(f"{k}. {v}" for k,v in zip("ABCD",choices))
    if kind=="proof":
        prompt+=" 请先列出计算式，再写带单位的结果。"
        rubric=[dict(label="列式与方法",max=3,error=MISTAKES[topic],tip=tip),
                dict(label="结果与单位",max=2,error="代数运算",tip="复核关键一步的数值、数量级与单位。")]
    else:
        rubric=[dict(label="选项" if kind=="choice" else "结果与单位",max=POINTS[kind],
                     error=MISTAKES[topic],tip=tip)]
    family=f"{topic}-{kind}-{n}"
    return dict(id=f"{family}-v{variant}",family=family,topic=topic,kind=kind,difficulty=1+(n%3),
        minutes=MINUTES[kind],points=POINTS[kind],prompt=prompt,rubric=rubric,answer=expected,
        source_id=uid("source/"+topic+"-note/1"),fingerprint=fingerprint([prompt,expected]),
        attributes=dict(group="synthetic",cohort=2027,variant=variant,figure=topic,choices=choices,
                        location=COURSE[topic][2],video=COURSE[topic][3]))


def bank():
    # No two copies of a question may enter a paper, even across cohort revisions.
    seen=set()
    for topic in TOPICS:
        for kind in KINDS:
            for n in range(1,7):
                for rev in (0,1):
                    q=question(topic,kind,n,rev)
                    if q["fingerprint"] in seen: continue
                    seen.add(q["fingerprint"])
                    yield q


def persist(c,q):
    return row(c,"""INSERT INTO question(id,family,topic,kind,difficulty,minutes,points,prompt,rubric,answer,
            source_id,fingerprint,attributes) VALUES(:id,:family,:topic,:kind,:difficulty,:minutes,:points,:prompt,
            :rubric,:answer,:source_id,:fingerprint,:attributes) ON CONFLICT DO NOTHING RETURNING id""",
            **{k:Jsonb(v) if k in {"rubric","answer","attributes"} else v for k,v in q.items()})


def setup(c):
    for q in bank():persist(c,q)


def signature(q):
    from datasketch import MinHash
    value=re.sub(r"\s+","",q["prompt"])
    m=MinHash(num_perm=128,seed=858)
    for i in range(max(len(value)-1,1)):m.update(value[i:i+2].encode("utf8"))
    return m


def similar(one,two,signatures=None):
    a,b=signatures if signatures else (signature(one),signature(two))
    similarity=a.jaccard(b)
    def expression(item):
        answer=item["answer"]
        formula=str(answer.get("expr") or answer.get("step") or answer.get("value",""))
        return item["topic"],item["kind"],answer.get("unit"),re.sub(r"\d+(?:\.\d+)?","N",formula.replace(" ",""))
    same_formula=expression(one)==expression(two)
    same_numbers=re.findall(r"\d+",one["prompt"])==re.findall(r"\d+",two["prompt"])
    same_figure=one["attributes"].get("figure")==two["attributes"].get("figure")
    return dict(similarity=round(similarity,4),candidate=similarity>=.45,formula=same_formula,
              same_parameters=same_numbers,same_figure=same_figure,exact=one["fingerprint"]==two["fingerprint"],
              auto_link=similarity>=.45 and same_formula and same_numbers and same_figure)


def compare_archive(c,topic,kind):
    """Assign synthetic source-paper numbers, without adding new questions to the bank."""
    if topic not in TOPICS or kind not in KINDS:raise ValueError("没有这个专题或题型")
    records=rows(c,"""SELECT q.id,q.topic,q.kind,q.family,q.attributes,q.prompt,q.answer,q.fingerprint,
              s.location AS page,v.location AS video FROM question q JOIN source s ON s.id=q.source_id
              LEFT JOIN source v ON v.active AND v.kind='video' AND v.cohort=s.cohort AND v.course=s.course
                   AND v.attributes->>'lesson'=s.attributes->>'lesson' AND 'data'=ANY(v.permitted)
              WHERE q.active AND s.active AND 'data'=ANY(s.permitted) AND q.kind=:kind AND q.topic=:topic
              AND q.attributes->>'group'='synthetic' ORDER BY q.family,q.id""",topic=topic,kind=kind)
    signatures={q["id"]:signature(q) for q in records}
    groups=[[q for q in records if q["attributes"]["variant"]==rev] for rev in (0,1)]
    comparisons=[]
    for n,q in enumerate(groups[0],1):
        candidates=[]
        for m,peer in enumerate(groups[1],1):
            score=similar(q,peer,(signatures[q["id"]],signatures[peer["id"]]))
            if not score["candidate"]:continue
            candidates.append(dict(number=m,peer=peer["id"],family=peer["family"],
                                   linked=q["family"]==peer["family"],**score))
        if not candidates:continue
        # Candidate generation is blind to the known family. Show the verified mapping separately.
        ranked=sorted(candidates,key=lambda v:(-v["similarity"],v["peer"]))
        known=next((v for v in ranked if v["linked"]),None)
        comparisons.append(dict(id=q["id"],number=n,family=q["family"],page=q["page"],video=q["video"],
             candidates=len(ranked),best=ranked[0],confirmed=known))
    return dict(archive="模拟跨届编号",topic=topic,kind=kind,prior=len(groups[0]),current=len(groups[1]),
                records=len(records),matches=comparisons)


class Blueprint(BaseModel):
    model_config=ConfigDict(extra="forbid")
    topics:list[str]=Field(default_factory=lambda:list(TOPICS),min_length=1,max_length=3)
    choice:int=Field(default=1,ge=0,le=10)
    number:int=Field(default=1,ge=0,le=10)
    proof:int=Field(default=1,ge=0,le=10)
    total:int=Field(default=10,ge=1,le=150)
    minutes:int=Field(default=18,ge=1,le=180)
    difficulty:int=Field(default=3,ge=1,le=5)


def solve(pool,bp:Blueprint,*,limit=2.0):
    from ortools.sat.python import cp_model
    start=perf_counter()
    if not set(bp.topics)<=TOPICS.keys(): raise ValueError("未知考点")
    qs=[q for q in pool if q["topic"] in bp.topics and q["difficulty"]<=bp.difficulty and q.get("active",True)]
    model=cp_model.CpModel()
    x=[model.new_bool_var("q"+str(i)) for i in range(len(qs))]
    rules={}
    def require(name,expr):
        guard=model.new_bool_var(name)
        model.add(expr).only_enforce_if(guard)
        model.add_assumption(guard)
        rules[guard.index]=name
    for key,title in KINDS.items():
        count=getattr(bp,key)
        require(f"{title} {count} 道",sum(x[i] for i,q in enumerate(qs) if q["kind"]==key)==count)
    for topic in set(bp.topics):
        require("覆盖"+TOPICS[topic],sum(x[i] for i,q in enumerate(qs) if q["topic"]==topic)>=1)
    require(f"总分 {bp.total}",sum(v*q["points"] for v,q in zip(x,qs))==bp.total)
    require(f"时长 ≤ {bp.minutes} 分钟",sum(v*q["minutes"] for v,q in zip(x,qs))<=bp.minutes)
    for family in sorted({q["family"] for q in qs}):
        model.add(sum(x[i] for i,q in enumerate(qs) if q["family"]==family)<=1)
    preferred={("conv","proof"),("sample","number"),("shift","choice")}
    costs=[q["difficulty"]*1000+i+(0 if (q["topic"],q["kind"]) in preferred else 100) for i,q in enumerate(qs)]
    model.minimize(sum(cost*v for cost,v in zip(costs,x)))
    solver=cp_model.CpSolver()
    solver.parameters.max_time_in_seconds=limit
    solver.parameters.num_search_workers=1
    solver.parameters.random_seed=858
    status=solver.solve(model)
    base=dict(elapsed_ms=round(1000*(perf_counter()-start),2),candidates=len(qs),solver=solver.status_name(status))
    if status==cp_model.INFEASIBLE:
        issues=[rules[k] for k in solver.sufficient_assumptions_for_infeasibility() if k in rules]
        computed=sum(POINTS[k]*getattr(bp,k) for k in KINDS)
        minimum=sum(MINUTES[k]*getattr(bp,k) for k in KINDS)
        if bp.total!=computed:issues=[f"题型配额对应 {computed} 分，要求 {bp.total} 分"]
        elif bp.minutes<minimum:issues=[f"至少需要 {minimum} 分钟，当前限制 {bp.minutes} 分钟"]
        elif sum(getattr(bp,k) for k in KINDS)<len(set(bp.topics)):issues=["题目数量小于要求覆盖的考点数"]
        return dict(base,status="conflict",conflicts=issues or ["候选母题或难度不满足要求"])
    if status==cp_model.UNKNOWN:return dict(base,status="timeout",conflicts=[])
    if status not in (cp_model.FEASIBLE,cp_model.OPTIMAL):raise ValueError("组卷模型无效")
    picked=[q for v,q in zip(x,qs) if solver.value(v)]
    return dict(base,status="feasible",selected=[q["id"] for q in picked],
                points=sum(q["points"] for q in picked),minutes=sum(q["minutes"] for q in picked))


class Variant(BaseModel):
    model_config=ConfigDict(extra="forbid")
    prompt:str=Field(min_length=10,max_length=300)
    expression:str=Field(min_length=1,max_length=80)
    value:int
    unit:str
    criteria:list[str]=Field(min_length=2,max_length=2)
    explanation:str=Field(min_length=8,max_length=200)


def validate_variant(v):
    compact=re.sub(r"\s+","",v.prompt).replace("，",",").replace("−","-")
    interval=list(dict.fromkeys(re.findall(r"\[(-?\d{1,4}),(-?\d{1,4})\]",compact)))
    offset=list(dict.fromkeys(re.findall(r"x\(t-(\d{1,4})\)",compact)))
    if len(interval)!=1 or len(offset)!=1 or "左端点" not in compact:
        raise ValueError("变式缺少唯一的区间、位移或求解目标")
    start,end=map(int,interval[0])
    delta=int(offset[0])
    if not (start<end and v.expression.replace(" ","") in {f"{start}+{delta}",f"{delta}+{start}"} and
            equivalent(v.expression,str(start+delta)) and v.value==start+delta and v.unit=="s"
            and len({k.strip() for k in v.criteria if k.strip()})==2):
        raise ValueError("变式验算不通过")


def verified_candidate(v,receipt):
    validate_variant(v)
    q=question("shift","proof",1)
    q.update(id="variant-shift-1",family="shift-gen-a",prompt=v.prompt,
             answer=dict(expr=v.expression,step=v.explanation,value=str(v.value),unit=v.unit))
    q["attributes"].update(engine="Qwen",call=receipt,criteria=v.criteria,verified=True)
    q["fingerprint"]=fingerprint([q["prompt"],q["answer"]])
    return q


def stored_candidate(c):
    """Reuse the approved model output locally. It is never recorded as a new inference."""
    from .settings import ROOT
    saved=json.loads((ROOT/"docs/evidence/teaching.json").read_text(encoding="utf8"))["variant"]
    a=saved["answer"]
    attrs=saved["attributes"]
    v=Variant(prompt=saved["prompt"],expression=a["expr"],value=a["value"],unit=a["unit"],
              explanation=a["step"],criteria=attrs["criteria"])
    q=verified_candidate(v,attrs["call"])
    source=row(c,"""SELECT id,location,revision,digest FROM source WHERE id=:id AND active
               AND cohort=:year AND kind='note' AND 'assessment'=ANY(permitted) FOR SHARE""",
               id=q["source_id"],year=attrs["cohort"])
    if not source or source["location"]!=attrs["location"]:return None
    existing=row(c,"SELECT active,fingerprint FROM question WHERE id=:id FOR SHARE",id=q["id"])
    if existing and (not existing["active"] or existing["fingerprint"]!=q["fingerprint"]):return None
    return q,source


def generate(engine,actor="demo"):
    """New questions remain candidates until their structured answer and inputs agree."""
    msg=[{"role":"system","content":"生成一道中文时移推导变式。严格输出 JSON，键为 prompt,expression,value,unit,criteria,explanation。"
          "expression 只含整数与加号，value 为整数，unit 为 s，criteria 为两个字符串。"},
         {"role":"user","content":"依据讲义与常见错因（左右方向混淆）出题。"+COURSE["shift"][1]+
          " 指定原支撑区间 [3,8]，新信号 x(t-7)，只问左端点。题干写明区间与 x(t-7)。"
          "第一评分点列式，第二评分点给结果与单位，写参考解答。"}]
    result=call(engine,module="assessment",task=TRIAL+"/variant",operation="generate",messages=msg,
                actor=actor,json_output=True,max_tokens=530)
    v=Variant.model_validate_json(result["text"])
    q=verified_candidate(v,result["id"])
    with engine.begin() as c:
        persist(c,q)
        audit(c,actor,"assessment","candidate.verified",q["id"],call=result["id"])
    return q
