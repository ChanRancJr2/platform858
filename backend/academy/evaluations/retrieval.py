"""M05/M07. The API reads the same approved release as the interactive workspaces."""
from contextlib import closing
from time import perf_counter,sleep
from uuid import uuid4

from .files import save
from .latency import client_for
from ..settings import Settings
from ..db import connect,rows

QUERIES=(
    ("在职晚间复习的每周学习量",["weekly"]),
    ("基础班能回看多少天",["weekly"]),
    ("示例成绩的年份和样本覆盖范围",["score"]),
    ("入门试听反馈截图",["feedback"]),
    ("理想采样的讲义页和试听时段",["sample-note","sample-clip"]),
    ("信号时移的讲义页及试听片段",["shift-note","shift-clip"]),
    ("带限条件与频谱延拓的说明",["sample-note","sample-clip"]),
    ("波形移动方向的说明",["shift-note","shift-clip"]),
    ("讲义中关于防止频谱混叠的段落",["sample-note"]),
    ("左移与右移的例子在哪一页",["shift-note"]),
    ("工作日回放和周末复盘的搭配",["weekly"]),
    ("合成教学样本一组共多少人",["score"]),
)
# Seconds per simulated manual action: navigate, read, check revision, shortlist.
SCENES={0:(34,45,25,13),2:(53,81,32,14),3:(71,66,31,19),4:(92,65,32,18),5:(65,66,25,17)}


def query(client,phrase):
    start=perf_counter()
    uid=client.post("/api/search",json=dict(query=phrase,module="platform",explain=False,
                        key="retrieval-"+uuid4().hex)).raise_for_status().json()["job"]
    while perf_counter()-start<210:
        task=client.get("/api/jobs/"+uid).raise_for_status().json()
        if task["state"]=="succeeded":
            return uid,task["result"],round(perf_counter()-start,4)
        if task["state"]!="queued" and task["state"]!="running":raise RuntimeError(task["state"])
        sleep(.06)
    raise TimeoutError("retrieval timeout")


def measure():
    settings=Settings.read()
    engine=connect(settings)
    def release():
        with engine.connect() as c:
            return {r["code"]:r for r in rows(c,"""SELECT code,revision,location FROM source
                WHERE active AND cohort=2027 AND 'platform'=ANY(permitted) AND 'admissions'=ANY(permitted)""")}
    oracle=release()
    assert all(k in oracle for _,items in QUERIES for k in items)
    tests,prep=[],[]
    with closing(client_for(settings)) as client:
        for n,(phrase,expected) in enumerate(QUERIES):
            uid,result,seconds=query(client,phrase)
            rec=dict(id=f"query-{n+1}",source="预标注资料清单，工作台 API 实际检索",job=uid,
                     query=phrase,rewrite=result["rewritten"],gold=expected,locations=[oracle[k]["location"] for k in expected],
                     release=result["release"],ms=result["ms"],total_s=seconds,cache=result["cache"])
            for path in ("bm25","vector","hybrid","hits"):
                rec[path]=[{k:hit[k] for k in ("code","revision","score","location")} for hit in result[path][:5]]
            tests.append(rec)
            print(n,seconds,[r["code"] for r in rec["hits"]],flush=True)
            if n in SCENES:
                short=SCENES[n]
                def key(code):return code+"@"+str(oracle[code]["revision"])
                needed=[key(k) for k in expected]
                common=dict(id=f"scenario-{n+1}",query=phrase,required=needed)
                prep.append(dict(**common,source="模拟人工操作秒数，按固定版本清单核验",arm="manual",
                                located=needed,current=True,seconds=sum(short),actions=dict(
                                     navigate=short[0],read=short[1],check=short[2],collect=short[3])))
                found={h["code"]:h for h in rec["hits"] if h["code"] in expected}
                # The timed retrieval includes submitting and fetching the result. No manual delays added.
                start=perf_counter()
                current=release()
                valid=[key(code) for code,r in found.items() if r["revision"]==current[code]["revision"]
                       and r["location"]==current[code]["location"]]
                elapsed=round(seconds+perf_counter()-start,4)
                prep.append(dict(**common,source="API 实测，计入候选取回和版本核对",arm="retrieval",job=uid,
                               located=valid,current=oracle==current,seconds=elapsed))
    engine.dispose()
    assert len({r["release"] for r in tests})==1
    save("M05",prep)
    save("M07",tests)


if __name__=="__main__":measure()
