"""Reconcile the Edge journey with persisted business IDs, binary assets and Langfuse.

Only the synthetic journey may be published. Document text, answers, customer names,
browser cookies, audio, credentials and raw prompts are deliberately omitted.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
import json
import re

import httpx
from PIL import Image

from .. import data, media, telemetry
from ..db import connect, row, rows
from ..settings import LOCAL, Settings

PROOF = LOCAL / "resume/proof"
STEPS = "overview retrieval metrics platform import ocr-index production publish sales reconciliation attribution review evidence-path hints retest snapshot families shared-learning tool-receipt".split()
REQUIRED = Counter(search=1, ingest=1, recognize=1, index=2, production=1,
                   edit=1, reply=4, review=1, diagnosis=1)


def require(ok, message):
    if not ok:
        raise ValueError("验收未通过 · "+message)


def decode_video(path):
    media.ffmpeg(["-xerror","-i",path,"-map","0:v:0","-map","0:a:0","-f","null","-"])
    captions=media.ffmpeg(["-i",path,"-map","0:s:0","-f","srt","-"]).stdout
    require(b"-->" in captions,"字幕轨解码")
    return ["video","audio","subtitles"]


def browser_record(folder):
    record=json.loads((folder/"evidence-all.json").read_text(encoding="utf8"))
    require(re.fullmatch(r"[A-Za-z0-9_-]{1,20}", record["stamp"]), "使用合成测试编号")
    require(not record["bad"] and record["actions"]==STEPS,"浏览器步骤或响应异常")
    require(len(record["downloads"])==2,"下载数量")
    require(len(record["snapshots"])==2 and len(set(record["snapshots"]))==1,"跨应用快照编号")
    require(Counter(j["kind"] for j in record["jobs"])==REQUIRED,"任务种类与次数")
    require(len({j["id"] for j in record["jobs"]})==sum(REQUIRED.values()),"重复任务编号")
    for j in record["jobs"]:
        require(j["state"]=="succeeded","浏览器任务 "+j["kind"])
    screenshots={}
    for name in STEPS:
        image=folder/(name+".png")
        if name in {"platform","import","shared-learning"}:
            continue
        with Image.open(image) as picture:
            require(picture.size==(1520,990),"截图尺寸 "+name)
            picture.verify()
        screenshots[name]=media.digest(image)
    return record,screenshots


def editions(c,project,record):
    items=rows(c,"""SELECT w.id,w.channel,w.published_revision,w.revision AS current,e.revision,
              e.digest,e.files,e.sources FROM work w JOIN edition e ON e.work_id=w.id
              WHERE project_id=:p ORDER BY w.channel,e.revision""",p=project)
    require(Counter(i["channel"] for i in items)==Counter(wechat=1,zhihu=1,red=2,bili=1,douyin=1),
            "五渠道与单卡修改版本数")
    files,downloads,slides=[],{},{}
    for item in items:
        ch=item["channel"]
        rev=item["revision"]
        require(item["sources"] and item["current"]==(2 if ch=="red" else 1),"成品出处或版本")
        kinds=Counter(f["kind"] for f in item["files"])
        require(kinds["copy"]==1 and kinds["image"]>=3,"文案与图片")
        for f in item["files"]:
            path=media.file(f["path"])
            require(path.stat().st_size==f["bytes"] and media.digest(path)==f["sha256"],"成品文件 "+ch)
            if f["kind"]=="image":
                with Image.open(path) as picture:
                    picture.verify()
                if ch=="red":
                    slides[(rev,f["position"])]=f["sha256"]
            if f["kind"]=="video":
                require(kinds["captions"]==1 and f["seconds"]>1,"字幕和视频时长")
                dl=next(d for d in record["downloads"] if d["sha256"]==f["sha256"])
                w,h,duration=dl["shape"]
                require((w,h)==((1280,720) if ch=="bili" else (720,1280)) and f["bytes"]==dl["bytes"],
                        "下载尺寸或大小")
                require(abs(duration-f["seconds"])<.6,"浏览器与文件时长")
                downloads[ch]=dict(**dl,origin=f["origin"],decoded=decode_video(path))
        files.append(dict(channel=ch,revision=rev,work=str(item["id"]),digest=item["digest"],
                          artifacts=len(item["files"]),sources=len(item["sources"])))
    require(set(downloads)=={"bili","douyin"},"双视频")
    require([k for (v,k),digest in slides.items() if v==2 and slides.get((1,k))!=digest]==[1],
            "第 2 张图卡以外的内容发生变化")
    messages=rows(c,"""SELECT node,output->>'message_id' AS request,output->>'reply_id' AS response
         FROM checkpoint WHERE module='content' AND scope=:p AND node LIKE '制作.%' ORDER BY node""",p=project)
    require(len(messages)==5 and len({r[x] for r in messages for x in ("request","response") if r[x]})==10,
            "A2A 请求和回复不完整")
    return dict(versions=files,downloads=downloads,changed_cards=[2],delegations=messages)


def admissions(c,project,person):
    thread=row(c,"""SELECT t.id,t.cohort,t.opened_at,t.facts,w.id AS work,w.published_revision,w.receipt,
         t.channel,t.latest FROM thread t JOIN work w ON t.work_id=w.id
         WHERE t.person=:person AND w.project_id=:project AND w.channel=t.channel""",
         person=person,project=project)
    require(thread and thread["latest"]==4 and thread["published_revision"]==2 and thread["receipt"],
            "已发布作品未关联到同一学员")
    tid=thread["id"]
    turns=rows(c,"""SELECT i.seq,i.at,i.kind,length(i.content) AS chars,o.at AS sent,
        o.receipt,o.tools,jsonb_array_length(o.attachments) AS assets
        FROM inbound i JOIN outbound o ON o.thread_id=i.thread_id AND o.through=i.seq
        WHERE i.thread_id=:tid ORDER BY i.seq""",tid=tid)
    require(len({x["receipt"] for x in turns})==4 and turns[0]["kind"]=="voice"
            and turns[0]["chars"]>0 and thread["facts"]["budget"]==1200,"语音、预算或出站回执")
    require(turns[-1]["at"]-turns[0]["at"]>=timedelta(days=1) and
            all(a["sent"]<b["at"] for a,b in zip(turns,turns[1:])), "跨日跟进顺序")
    require(sum(t["assets"] for t in turns)>0 and
            any(x.get("tool")=="lookup_price" for t in turns for x in t["tools"]), "价格及资料")
    registration=row(c,"""SELECT b.id,b.confirmed_at,b.cohort,b.group_code FROM booking b JOIN roster r
           ON r.registration=b.id::text AND r.cohort=b.cohort AND r.group_code=b.group_code AND r.active
           WHERE b.thread_id=:t AND r.person=:p""",t=tid,p=person)
    require(registration and registration["confirmed_at"]>turns[-1]["sent"], "订单、入班和时间")
    paid=rows(c,"""SELECT cents,verified_at,refund_of IS NOT NULL AS refund FROM payment
              WHERE booking_id=:b ORDER BY verified_at""",b=registration["id"])
    require([(v["cents"],v["refund"]) for v in paid]==[(98000,False),(10000,True)] and
            registration["confirmed_at"]<paid[0]["verified_at"]<paid[1]["verified_at"], "核款、退款和时间")
    traffic=next(x for x in data.performance(c) if x["id"]==thread["work"])
    require((traffic["contacts"],traffic["qualified"],traffic["views"],float(traffic["per_thousand"]))==(1,1,800,1.25),
            "七日归因")
    group=data.conversions(c,thread["opened_at"]+timedelta(days=14))
    local_day=(thread["opened_at"]+timedelta(hours=8)).date()
    require(any(x["started"]==local_day and x["channel"]==thread["channel"] and x["paid"]>=1 for x in group),
            "十四天核款统计")
    return dict(thread=str(tid),published_work=str(thread["work"]),edition=2,days=2,
                voice_characters=turns[0]["chars"],replies=[x["receipt"] for x in turns],
                booked=str(registration["id"]),net_cents=88000,joined=True,ordered=True,
                seven_days={k:traffic[k] for k in ("views","contacts","qualified","per_thousand")})


def teaching(c,person,paper_name,snapshot):
    item=row(c,"""SELECT p.id,p.formal,p.roster,p.questions,s.id AS submission,s.version,s.state
        FROM paper p JOIN submission s ON s.paper_id=p.id WHERE s.person=:p AND p.name=:title""",
        p=person,title=paper_name)
    require(item and item["formal"] and item["roster"]==[person] and item["state"]=="final",
            "名单、试卷或教师确认")
    marks=rows(c,"SELECT version,signed_by,final,points FROM grade WHERE submission_id=:s ORDER BY version",
               s=item["submission"])
    require(len(marks)==2 and not marks[0]["final"] and marks[1]["final"] and marks[1]["signed_by"] and
            marks[1]["version"]==item["version"], "成绩签发版本")
    plan=row(c,"""SELECT id,diagnosis,question_id,followup_id,retest_id FROM practice
        WHERE person=:p AND submission_id=:s AND version=:v AND state='mastered'""",
        p=person,s=item["submission"],v=item["version"])
    require(plan and plan["diagnosis"]["call"] and plan["diagnosis"]["refs"], "错因、依据和模型回执")
    keys=[plan[k] for k in ("question_id","followup_id","retest_id")]
    families=rows(c,"SELECT DISTINCT family FROM question WHERE id=ANY(:keys)",keys=keys)
    require(len(families)==3 and set(item["questions"]).isdisjoint(keys[1:]), "复练与复测母题")
    attempts=rows(c,"""SELECT phase,seq,hint,independent,correct FROM attempt
            WHERE practice_id=:p ORDER BY seq""",p=plan["id"])
    require(len(attempts)==4 and attempts[2]["correct"] and attempts[2]["hint"] and not attempts[2]["independent"]
            and attempts[-1]["phase"]=="retest" and attempts[-1]["correct"] and attempts[-1]["independent"]
            and not attempts[-1]["hint"],"提示与独立复测的计分区分")
    report=row(c,"""SELECT id,data,digest FROM report WHERE kind='learning' AND left(digest,12)=:short
                ORDER BY recorded_at DESC LIMIT 1""",short=snapshot)
    require(report and any(r["person"]==person and r["paper"]==str(item["id"]) and
                r["state"]=="提示后订正" and r["version"]==item["version"] for r in report["data"]["people"]),
            "同一学员、任务、成绩版本的学情快照")
    diagnosis=plan["diagnosis"]
    rounds=diagnosis.get("rounds",[])
    require(len(rounds)==2 and rounds[0]["missing"] and not rounds[1]["missing"] and
            any("lesson:" in "/".join(g["path"]) for g in diagnosis["graph"]),"关联路径、引用与补查")
    return dict(paper=str(item["id"]),submission=str(item["submission"]),teacher_signed=True,
                grade_version=marks[-1]["version"],points=marks[-1]["points"],plan=str(plan["id"]),
                families=len(families),attempts=attempts,reference_count=len(diagnosis["refs"]),
                graph_paths=len(diagnosis["graph"]),search_rounds=diagnosis.get("rounds",[]),
                snapshot=snapshot,individual_state="提示后订正")


def tasks(c,record,cfg):
    ids=[item["id"] for item in record["jobs"]]
    persisted=rows(c,"""SELECT id::text AS uid,module,kind,lane,state,attempt,
             (SELECT count(*) FROM audit WHERE action='tool.end' AND trace=job.id::text) AS tools,
             (SELECT count(*) FROM job_event WHERE job_id=job.id) AS stages
             FROM job WHERE id=ANY(CAST(:ids AS uuid[])) ORDER BY created_at""",ids=ids)
    require(len(ids)==len(persisted) and all(j["state"]=="succeeded" for j in persisted),"数据库任务状态")
    require(all(j["tools"]>0 for j in persisted if j["kind"]=="production") and
            any(j["tools"]>0 for j in persisted if j["kind"]=="reply"),"任务链上的 MCP 回执")
    calls=rows(c,"""SELECT a.trace,r.module,r.operation,r.model,r.state,r.duration_ms,
              r.tokens_in,r.tokens_out,r.cost_micro_yuan FROM audit a JOIN call_receipt r ON a.entity=r.id::text
              WHERE a.trace=ANY(:ids) AND a.action='local.completed' ORDER BY r.started_at""",ids=ids)
    require(all(x["tokens_in"]>0 and x["tokens_out"]>0 and x["state"]=="completed" and x["cost_micro_yuan"]==0
            for x in calls), "本机模型调用状态")
    counts=Counter(x["module"] for x in calls)
    require(counts>=Counter(platform=1,content=5,admissions=4,assessment=4,tutor=1), "四应用和平台的本机调用")
    generations=Counter(x["trace"] for x in calls)
    with httpx.Client(base_url=cfg.trace,auth=cfg.trace_keys,trust_env=False,timeout=10) as client:
        for j in persisted:
            obs=client.get("/api/public/traces/"+j["uid"]).raise_for_status().json()["observations"]
            n=Counter(o["type"] for o in obs)
            require(n["SPAN"]==j["stages"]+j["tools"] and n["GENERATION"]==generations[j["uid"]],"Langfuse 回读 "+j["kind"])
            j["generations"]=n["GENERATION"]
    return dict(jobs=persisted,by_app=counts,calls=calls)


def run():
    folder=PROOF/"journey"
    record,screens=browser_record(folder)
    cfg=Settings.read()
    stamp=record["stamp"]
    person="体验学员 "+stamp
    title="学习计划 · "+stamp
    engine=connect(cfg)
    try:
        telemetry.flush(engine,cfg)
        with engine.connect() as c:
            project=row(c,"""SELECT id FROM project WHERE headline=:t""",t=title)
            require(project,"未找到浏览器创建的计划")
            pid=str(project["id"])
            models=tasks(c,record,cfg)
            content=editions(c,pid,record)
            sales=admissions(c,pid,person)
            study=teaching(c,person,title,record["snapshots"][0])
            metrics=row(c,"SELECT count(DISTINCT code) AS n FROM experiment")["n"]
            require(metrics==11,"评测数量")
    finally:
        engine.dispose()
    proof=dict(scenario=stamp,synthetic=True,channel="模拟企业微信",cloud_calls=0,
               browser_steps=record["actions"],screenshots=screens,project=pid,content=content,
               sales=sales,study=study,models=models,metrics=metrics)
    dest=PROOF/("verified-"+stamp+".json")
    dest.write_text(json.dumps(proof,ensure_ascii=False,indent=2,default=str)+"\n",encoding="utf8")
    print("通过",stamp,len(record["actions"]),"个浏览器步骤",len(models["jobs"]),"个任务",
          len(models["calls"]),"次本机模型调用",len(screens),"张截图",dest.name)


def handout():
    record=json.loads((PROOF/"handout.json").read_text(encoding="utf8"))
    engine=connect(Settings.read())
    try:
        with engine.connect() as c:
            revisions=rows(c,"""SELECT id::text AS uid,code,revision,active FROM source
                WHERE id=ANY(CAST(:ids AS uuid[])) ORDER BY revision""",
                ids=[record[k]["id"] for k in ("first","second")])
            require(len(revisions)==2 and revisions[0]["code"]==revisions[1]["code"]
                    and [(r["active"],r["revision"]) for r in revisions]==[(False,1),(True,2)],"导入资料版本")
            source=revisions[1]["uid"]
            editions=rows(c,"""SELECT w.channel,e.files,e.sources FROM work w JOIN edition e ON w.id=e.work_id
                WHERE w.project_id=:pid AND e.revision=1""",pid=record["project"])
            require(len(editions)==len(record["works"])==5 and not record["errors"],"导入讲义五渠道输出")
            for edition in editions:
                client=next(r for r in record["works"] if r["channel"]==edition["channel"])
                require(list(map(str,edition["sources"]))==[source]==[client["source"]],"引用资料版本")
                for received,stored in zip(client["files"],edition["files"],strict=True):
                    path=media.file(stored["path"])
                    require(received=={k:v for k,v in stored.items() if k!="path"}
                            and received["sha256"]==media.digest(path),"导入成品摘要")
                    if stored["kind"]=="video":
                        require(stored["origin"]=="slides+tts","讲义配音")
                        received["decoded"]=decode_video(path)
            jobs=rows(c,"""SELECT j.id,j.kind,j.state FROM job j WHERE
                       j.id=ANY(CAST(:ids AS uuid[])) OR j.input->>'project'=:pid""",
                       ids=[record[k]["job"] for k in ("first","second")],pid=record["project"])
            require(Counter(r["kind"] for r in jobs if r["state"]=="succeeded")
                    ==Counter(index=2,production=1),"两版索引与制作任务")
    finally:
        engine.dispose()
    record.update(synthetic=True,verified_jobs=[str(r["id"]) for r in jobs])
    (PROOF/"verified-handout.json").write_text(json.dumps(record,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print("通过 · 两版讲义、五渠道、全部文件与音视频字幕轨")


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--handout",action="store_true")
    if p.parse_args().handout:handout()
    else:run()
