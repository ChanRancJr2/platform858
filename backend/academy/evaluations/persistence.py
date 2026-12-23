"""Read-only content checksums across a full application and Docker restart."""
from __future__ import annotations

from hashlib import sha256
import argparse
import json

from .. import media
from ..db import connect,row,rows
from ..settings import Settings,LOCAL
from .verify_desktop import require

TABLES=("source","chunk","offering","intake","conversation_case","project","work","edition",
        "thread","inbound","outbound","booking","payment","roster","question","paper",
        "submission","grade","practice","attempt","memory","report","experiment","call_receipt","job")


def snapshot():
    cfg=Settings.read()
    engine=connect(cfg)
    entries={}
    try:
        with engine.begin() as c:
            c.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            require(not row(c,"SELECT 1 FROM job WHERE state IN ('queued','running') LIMIT 1"),"请等待后台任务结束")
            for name in TABLES:
                digest=sha256()
                total=0
                for line, in c.exec_driver_sql(f'SELECT to_jsonb(t)::text AS value FROM academy."{name}" t ORDER BY value'):
                    digest.update(line.encode("utf8")+b"\n")
                    total+=1
                entries[name]=dict(rows=total,sha256=digest.hexdigest())
            files=[f for r in rows(c,"SELECT files FROM edition ORDER BY work_id,revision") for f in r["files"]]
            require(bool(files),"先运行一遍桌面演示")
            for f in files:
                actual=media.file(f["path"])
                require(f["bytes"]==actual.stat().st_size and media.digest(actual)==f["sha256"],"成品完整性")
            costs=rows(c,"""SELECT model,state,count(*) AS calls,sum(cost_micro_yuan)::bigint AS estimated_micro_yuan,
                 sum(tokens_in)::bigint AS tokens_in,sum(tokens_out)::bigint AS tokens_out FROM call_receipt
                 WHERE model IN ('qwen-flash','deepseek-v4.1-flash-1214') GROUP BY 1,2 ORDER BY 1,2""")
    finally:
        engine.dispose()
    if costs:
        from ..gateway import report_budget
        usage=sorted(({k:v for k,v in d.items() if k!="reserved_micro_yuan"} for d in report_budget()),
                     key=lambda d:(d["model"],d["state"]))
        require(usage==[{k:v for k,v in d.items() if not k.startswith("tokens_")} for d in costs],
                "持久用量与模型回执不一致")
    return dict(stack=cfg.stack,tables=entries,files=len(files),cloud=costs,
                files_sha256=sha256("".join(f["sha256"] for f in files).encode()).hexdigest())


def run(action):
    directory=LOCAL/"resume"/"proof"
    directory.mkdir(exist_ok=True,parents=True)
    state=snapshot()
    base=directory/"persistence-before.json"
    if action=="before":
        target=base
        result=state
    else:
        target=directory/"persistence.json"
        before=json.loads(base.read_text(encoding="utf8"))
        keys=[t for t in TABLES if state["tables"][t]!=before["tables"].get(t)]
        require(not keys,"表内容变化 "+", ".join(keys))
        require(state==before,"文件、服务或用量变化")
        result=dict(before=before,after=state,equal=True)
    target.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print(action,state["stack"],len(state["tables"]),"张表",state["files"],"个成品文件",target.name)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["before","after"])
    run(parser.parse_args().action)
