"""Reproduce a partial edit, compare immutable assets and verify a stale write cannot win."""
import json
from pathlib import Path
from . import content,jobs
from .db import connect,row,rows
from .media import file,digest,ffmpeg
from .settings import Settings,ROOT


def prove():
    settings=Settings.read()
    engine=connect(settings)
    with engine.begin() as c:
        records=rows(c,"""SELECT w.channel,w.id FROM work w JOIN job j
          ON j.input->>'project'=w.project_id::text WHERE j.business_key='launch-demo-v2'
          AND j.state='succeeded' AND j.actor='demo' ORDER BY w.channel""")
        assert len(records)==5, "先执行 demo_content"
        first={v["channel"]:content.work_detail(c,v["id"],1) for v in records}
        target=first["red"]
        part={"id":str(target["id"]),"revision":1,"card":1,
              "text":"以 t = 3 秒为例，区间 [−1,3] 和 [0,2] 的交集是 [0,2]，重叠 2 秒。"}
        uid=jobs.submit(c,"demo","content","edit","single-card-edit-v1",part)
        curr=row(c,"SELECT state FROM job WHERE id=:j",j=uid)
        if curr["state"] in ("failed","blocked"): jobs.retry(c,uid,"demo")
    jobs.run_once(engine,settings,"batch",{"edit":content.edit},uid)
    with engine.connect() as c:
        updated=content.work_detail(c,target["id"],2)
        assert updated["revision"]==2
        try:
            content.publish(c,"demo",target["id"],1,5)
        except jobs.Conflict: pass
        else: raise AssertionError("旧版本未阻止")
        versions={v["channel"]:content.work_detail(c,v["id"],2 if v["channel"]=="red" else 1) for v in records}
    report={}
    for ch,version in versions.items():
        metadata=[]
        for f in version["files"]:
            path=file(f["path"])
            assert digest(path)==f["sha256"]
            if f["kind"]=="video":
                ffmpeg(["-i",path,"-map","0:v:0","-map","0:a:0","-f","null","-"])
                ffmpeg(["-i",path,"-map","0:s:0","-f","srt","-"])
            metadata.append({k:v for k,v in f.items() if k!="path"})
        before=[i["sha256"] for i in first[ch]["files"] if i["kind"]=="image"]
        after=[i["sha256"] for i in metadata if i["kind"]=="image"]
        changed=[n+1 for n,(a,b) in enumerate(zip(before,after,strict=True)) if a!=b]
        assert changed==([2] if ch=="red" else [])
        if ch=="red": assert file(version["files"][2]["path"]).name=="slide-1.png"
        report[ch]=dict(revision=version["revision"],title=version["title"],body_chars=len(version["body"]),
                        images_before=before,changed=changed,files=metadata,citations=version["evidence"])
    print({ch:(obj["body_chars"],obj["changed"]) for ch,obj in report.items()})
    (ROOT/"docs/evidence/media.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    engine.dispose()


if __name__=="__main__": prove()
