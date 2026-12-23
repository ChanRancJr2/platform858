"""Loopback desktop API. The web application never enables a cloud inference batch."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime,timezone,timedelta
from functools import partial
import io
import json
import mimetypes
import os
from pathlib import Path
import re
from typing import Annotated,Literal
from uuid import UUID,uuid4
import wave

from fastapi import FastAPI,APIRouter,Depends,Request,Response,HTTPException,UploadFile,File,Form,Query
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse,JSONResponse,StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field,ConfigDict
from PIL import Image
from redis import Redis
from psycopg.types.json import Jsonb
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import access,dashboard,content,sales,jobs,settings,media,data,assessment,tutor,bank
from .db import connect,audit,row,rows,operation
from .fixtures import PEOPLE,TOPICS,COURSE,YEAR,offers,fingerprint,put_source
from .inference import MEDIA
from .settings import Settings,ROOT,LOCAL

User=Annotated[access.User,Depends(access.current)]
api=APIRouter(prefix="/api")


def engine(req):return req.app.state.engine


class Input(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)


class Session(Input):
    account:str=Field(max_length=32)


class Ticket(Input):
    key:str=Field(min_length=4,max_length=120,default_factory=lambda:uuid4().hex)


def user_filter(user):
    return user.id if user.duty=="student" else None


def create(config=None,*,benchmark_ticket=None):
    # Windows registry associations may mark JavaScript modules as text/plain.
    for suffix,mime in {".js":"text/javascript",".mjs":"text/javascript",".css":"text/css",
                         ".svg":"image/svg+xml",".mp4":"video/mp4",".wav":"audio/wav"}.items():
        mimetypes.add_type(mime,suffix)
    config=config or Settings.read()
    @asynccontextmanager
    async def lifetime(application):
        yield
        application.state.engine.dispose()

    app=FastAPI(title="858 教学工作台",version="1.0.0",lifespan=lifetime,docs_url="/api/docs",redoc_url=None)
    app.state.settings=config
    app.state.engine=connect(config)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost","127.0.0.1","testserver"])

    @app.middleware("http")
    async def track(request,call_next):
        trace=uuid4().hex
        if request.method not in ("GET","HEAD","OPTIONS"):
            origin=request.headers.get("origin")
            if origin and origin not in {config.origin,config.origin.replace("127.0.0.1","localhost"),"http://testserver"}:
                return JSONResponse({"detail":"请从本地工作台操作"},403)
            if request.headers.get("x-858")!="desktop":
                return JSONResponse({"detail":"请从工作台提交"},403)
        with operation(trace):
            response=await call_next(request)
            response.headers["x-request-id"]=trace
            response.headers["X-Content-Type-Options"]="nosniff"
            response.headers["Referrer-Policy"]="no-referrer"
            if request.url.path.startswith("/api/"):response.headers["Cache-Control"]="private, no-store"
            if request.url.path=="/":
                response.headers["Content-Security-Policy"]=("default-src 'self'; object-src 'none'; base-uri 'self'; "
                        "frame-ancestors 'none'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'")
            return response

    @app.exception_handler(PermissionError)
    async def denied(_,exc):return JSONResponse({"detail":str(exc)},403)

    @app.exception_handler(jobs.Conflict)
    async def conflict(_,exc):return JSONResponse({"detail":str(exc)},409)

    @app.exception_handler(IntegrityError)
    async def concurrent(_,exc):return JSONResponse({"detail":"数据已被更新，请重新加载"},409)

    @app.exception_handler(ValueError)
    async def invalid(_,exc):return JSONResponse({"detail":"请核对填写内容和选项"},422)

    @app.exception_handler(RequestValidationError)
    async def validate(_,exc):
        bad="、".join(str(x["loc"][-1]) for x in exc.errors()[:3])
        return JSONResponse({"detail":"请检查输入字段 "+bad},422)

    app.include_router(api)
    if benchmark_ticket:
        from .streaming import mount_verified_batch
        mount_verified_batch(app,benchmark_ticket)
    web=ROOT/"web"/"dist"
    if web.is_dir(): app.mount("/",StaticFiles(directory=str(web),html=True),name="web")
    return app


@api.get("/health")
def health(request:Request):
    with engine(request).connect() as c:
        ver=row(c,"SELECT version_num FROM public.platform858_revision")
        n=row(c,"SELECT count(*) AS count FROM module")
    with Redis.from_url(request.app.state.settings.redis,socket_timeout=2) as cache:
        return dict(ok=n["count"]==6,version=ver["version_num"],modules=n["count"],redis=bool(cache.ping()),
            live=bool(cache.get("course858:worker:live")),batch=bool(cache.get("course858:worker:batch")),
            celery=bool(cache.get("course858:worker:celery")))


@api.post("/session")
def login(payload:Session,request:Request,response:Response):
    if payload.account not in {i[0] for i in PEOPLE}: raise PermissionError("请选择演示身份")
    with engine(request).begin() as c:
        access.end_session(c,request.cookies.get(access.COOKIE,""))
        token=access.issue(c,payload.account)
        response.set_cookie(access.COOKIE,token,httponly=True,samesite="strict",max_age=28800,path="/")
        return dashboard.session(c,access.identify(c,token))


@api.get("/session")
def me(request:Request,user:User):
    with engine(request).connect() as c:return dashboard.session(c,user)


@api.get("/hub/{module}")
def hub(module:str,request:Request,user:User):
    user.require(module)
    with engine(request).connect() as c:return dashboard.READ[module](c,user)


def task_view(e,uid,user,after=0):
    with e.connect() as c:
        item=row(c,"""SELECT id,actor,kind,module,attempt,state,result,error,updated_at,revision,lane
             FROM job WHERE id=:id""",id=uid)
        if not item or (user.id!=item["actor"] and user.duty!="admin"):raise PermissionError("找不到此任务")
        user.require(item["module"])
        item["events"]=rows(c,"""SELECT seq,at,step,state,detail FROM job_event
                 WHERE job_id=:id AND seq>:after ORDER BY seq LIMIT 160""",id=uid,after=after)
        return item


@api.get("/jobs/{uid}")
def task(uid:UUID,request:Request,user:User):
    return task_view(engine(request),uid,user)


@api.get("/jobs/{uid}/events")
async def events(uid:UUID,request:Request,user:User,after:int=Query(default=0,ge=0)):
    last=request.headers.get("Last-Event-ID","")
    cursor=max(after,int(last) if last.isdigit() and len(last)<17 else 0)
    e=engine(request)
    token=request.cookies.get(access.COOKIE,"")
    def fresh(offset):
        with e.connect() as c:
            usr=access.identify(c,token)
        return task_view(e,uid,usr,offset)
    initial=await asyncio.to_thread(fresh,cursor)
    async def stream():
        seen=cursor
        packet=initial
        ticks=0
        while not await request.is_disconnected():
            for event in packet["events"]:
                seen=event["seq"]
                yield "id: "+str(seen)+"\nevent: progress\ndata: "+json.dumps(jsonable_encoder(event),ensure_ascii=False)+"\n\n"
            if packet["state"] not in ("queued","running") and len(packet["events"])<160:
                yield "event: done\ndata: "+json.dumps({"state":packet["state"]})+"\n\n"
                break
            ticks+=1
            if ticks%20==0:yield ": heartbeat\n\n"
            await asyncio.sleep(.35)
            try:packet=await asyncio.to_thread(fresh,seen)
            except (PermissionError,HTTPException):break
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})


@api.post("/jobs/{uid}/retry")
def retry(uid:UUID,request:Request,user:User):
    with engine(request).begin() as c:
        j=row(c,"SELECT input,module FROM job WHERE id=:id AND actor=:a",id=uid,a=user.id)
        if not j or j["input"].get("benchmark"):raise jobs.Conflict("基准批次仅能通过专用脚本继续")
        user.require(j["module"])
        jobs.retry(c,uid,user.id)
    return {"job":str(uid)}


class Brief(Ticket):
    topic:Literal["conv","sample","shift"]
    source_id:UUID|None=None
    headline:str=Field(default="",max_length=45)
    audience:str=Field(default="",max_length=45)
    aim:str=Field(default="",max_length=48)
    mode:Literal["recording","slides"]="slides"


@api.post("/content/projects")
def project(payload:Brief,request:Request,user:User):
    user.require("content")
    with engine(request).begin() as c:
        return content.create(c,user.id,payload.model_dump(mode="json",exclude={"key"},exclude_none=True),payload.key)


@api.get("/content/works/{wid}")
def work(wid:UUID,request:Request,user:User,rev:int|None=None):
    user.require("content")
    with engine(request).connect() as c:
        item=content.work_detail(c,wid,rev)
        for f in item["files"]:f.pop("path",None)
        item["history"]=rows(c,"""SELECT revision,author,created_at,title FROM edition
            WHERE work_id=:w ORDER BY revision DESC""",w=wid)
        return item


@api.get("/content/works/{wid}/media/{rev}/{position}")
def download(wid:UUID,rev:int,position:int,request:Request,user:User,save:bool=False):
    user.require("content")
    with engine(request).connect() as c:
        info=content.work_detail(c,wid,rev)
        if not 0<=position<len(info["files"]):raise HTTPException(404,"无此文件")
        item=info["files"][position]
        target=media.file(item["path"])
    if media.digest(target)!=item["sha256"]: raise jobs.Conflict("文件已变化，须重新导出")
    name=f"858-{info['channel']}-v{rev}-{position}"+target.suffix
    return FileResponse(target,filename=name if save else None)


class Edit(Ticket):
    revision:int=Field(ge=1)
    card:int|None=Field(default=None,ge=0,le=3)
    text:str|None=Field(default=None,min_length=1,max_length=120)
    title:str|None=Field(default=None,min_length=1,max_length=60)
    body:str|None=Field(default=None,min_length=10,max_length=2400)


@api.post("/content/works/{wid}/edit")
def edit(wid:UUID,payload:Edit,request:Request,user:User):
    user.require("content")
    with engine(request).begin() as c:
        if content.work_detail(c,wid)["revision"]!=payload.revision:raise jobs.Conflict("请重新读取最新稿件")
        ident=jobs.submit(c,user.id,"content","edit",payload.key,
            {"id":str(wid),**payload.model_dump(exclude={"key"},exclude_none=True)})
        return dict(job=ident)


class Publish(Input):
    revision:int=Field(ge=1)
    views:int=Field(default=680,ge=0,le=2000000)


@api.post("/content/works/{wid}/publish")
def publish(wid:UUID,payload:Publish,request:Request,user:User):
    user.require("content")
    with engine(request).begin() as c:
        receipt=content.publish(c,user.id,wid,payload.revision,payload.views)
        index=jobs.submit(c,user.id,"content","index",f"published-{wid}-{payload.revision}",{"code":"work-"+str(wid)})
        return {**receipt,"job":index}


class Contact(Input):
    person:str=Field(min_length=1,max_length=42)
    channel:Literal["unknown","referral"]="unknown"
    work:UUID|None=None


@api.post("/admissions/threads")
def contact(payload:Contact,request:Request,user:User):
    user.require("admissions")
    with engine(request).begin() as c:
        return {"id":sales.new_thread(c,payload.person,payload.channel,payload.work)}


@api.get("/admissions/threads/{tid}")
def conversation(tid:UUID,request:Request,user:User):
    user.require("admissions")
    with engine(request).connect() as c:return sales.read(c,tid)


class Chat(Ticket):
    message:str|None=Field(default=None,min_length=1,max_length=450)
    audio:str|None=Field(default=None,max_length=90)
    next_day:bool=False


def valid_media(c,user,value,kind):
    if value in {"samples/inquiry.wav" if kind=="asr" else "samples/feedback.png"}:
        return media.file(value)
    check=row(c,"SELECT entity FROM audit WHERE action='media.upload' AND actor=:u AND entity=:e AND detail->>'kind'=:k LIMIT 1",
              u=user.id,e=value,k=kind)
    if not check: raise PermissionError("未找到本次上传")
    return media.file(check["entity"])


@api.post("/admissions/threads/{tid}/messages")
def message(tid:UUID,payload:Chat,request:Request,user:User):
    user.require("admissions")
    with engine(request).begin() as c:
        if payload.audio:valid_media(c,user,payload.audio,"asr")
        prior=row(c,"""SELECT greatest(t.opened_at,
                    (SELECT max(at) FROM inbound WHERE thread_id=t.id),
                    (SELECT max(at) FROM outbound WHERE thread_id=t.id)) AS last_at
                    FROM thread t WHERE t.id=:id FOR UPDATE""",id=tid)
        if not prior:raise jobs.Conflict("找不到会话")
        at=max(datetime.now(timezone.utc),prior["last_at"]+timedelta(seconds=1))
        if payload.next_day:at+=timedelta(days=1)
        answer=sales.incoming(c,tid,"browser-"+payload.key,message=payload.message,clip=payload.audio,at=at)
        jid=jobs.submit(c,user.id,"admissions","reply",f"reply-{tid}-{answer['seq']}",dict(thread=str(tid)),"live")
        return dict(answer,job=jid)


@api.get("/admissions/threads/{tid}/audio/{seq}")
def audio(tid:UUID,seq:int,request:Request,user:User):
    user.require("admissions")
    with engine(request).connect() as c:
        r=row(c,"SELECT clip FROM inbound WHERE kind='voice' AND thread_id=:t AND seq=:s",t=tid,s=seq)
        if not r:raise HTTPException(404)
    return FileResponse(media.file(r["clip"]),media_type="audio/wav")


@api.post("/admissions/threads/{tid}/book")
def book(tid:UUID,request:Request,user:User):
    user.require("admissions")
    with engine(request).begin() as c:return sales.confirm(c,tid,user.id)


class Cash(Ticket):
    cents:int=Field(gt=0,le=1000000)
    refund_of:str|None=Field(default=None,max_length=95)


@api.post("/admissions/bookings/{bid}/settle")
def settle(bid:UUID,payload:Cash,request:Request,user:User):
    user.require("admissions")
    with engine(request).begin() as c:
        return sales.settle(c,user.id,bid,"SIM-"+payload.key,payload.cents,payload.refund_of)


@api.get("/materials/{sid}")
def material(sid:UUID,request:Request,user:User):
    scope="data" if user.duty=="admin" else "admissions"
    user.require(scope)
    with engine(request).connect() as c:
        info=row(c,"""SELECT id,code,revision,name,kind,topic,body,location,cohort,attributes
            FROM source WHERE id=:id AND active AND :m=ANY(permitted)""",id=sid,m=scope)
        if not info:raise HTTPException(404,"当前没有这份材料")
        if info["attributes"].get("sources"):content.verify_sources(c,info["attributes"]["sources"])
        info["linked"]=rows(c,"""SELECT id,code,revision,kind,name,location FROM source
            WHERE topic=:t AND active AND :m=ANY(permitted) AND id<>:id ORDER BY kind LIMIT 8""",
            t=info["topic"],m=scope,id=sid)
    if info["kind"]=="video":
        info["playable"]=(MEDIA/"lectures"/info["topic"]/"lecture.mp4").is_file()
    return info


@api.get("/materials/{sid}/file")
def material_file(sid:UUID,request:Request,user:User):
    document=material(sid,request,user)
    if document["kind"]=="video" and document.get("playable"):
        return FileResponse(media.file(f"lectures/{document['topic']}/lecture.mp4"))
    if document["code"]=="feedback":return FileResponse(media.file("samples/feedback.png"))
    if document["attributes"].get("file"):
        return FileResponse(media.file(document["attributes"]["file"]))
    raise HTTPException(404,"本项为文字资料")


@api.post("/files")
def upload(request:Request,user:User,file:UploadFile=File(...),kind:Literal["asr","ocr"]=Form(...)):
    if kind=="asr" and user.duty not in ("advisor","admin"):raise PermissionError("请使用顾问工作区上传语音")
    if kind=="ocr" and user.duty not in ("teacher","admin","student"):raise PermissionError("进入教学工作区上传")
    raw=file.file.read(8*1024*1024+1)
    if len(raw)>8*1024*1024:raise jobs.Conflict("文件超过 8 MB")
    folder=MEDIA/"uploads"
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(uuid4().hex+(".wav" if kind=="asr" else ".png"))
    try:
        if kind=="asr":
            with wave.open(io.BytesIO(raw)) as f:
                if f.getnchannels()>2 or f.getframerate()<8000 or f.getnframes()/f.getframerate()>90:
                    raise ValueError()
            target.write_bytes(raw)
        else:
            with Image.open(io.BytesIO(raw)) as img:
                if img.width*img.height>8_000_000 or img.format not in ("JPEG","PNG","WEBP"):
                    raise ValueError()
                img.convert("RGB").save(target,"PNG")
    except (OSError,ValueError,wave.Error,EOFError,Image.DecompressionBombError):
        raise jobs.Conflict("请使用 90 秒内的 WAV 或清晰的 PNG、JPEG 图片")
    out=target.relative_to(MEDIA).as_posix()
    with engine(request).begin() as c:
        audit(c,user.id,"admissions" if kind=="asr" else "assessment","media.upload",out,kind=kind)
    return {"path":out}


class Extract(Ticket):
    kind:Literal["ocr","asr"]
    path:str=Field(max_length=90)


@api.post("/recognize")
def recognize(payload:Extract,request:Request,user:User):
    target="data" if user.duty=="admin" else "assessment" if payload.kind=="ocr" else "admissions"
    user.require(target)
    with engine(request).begin() as c:
        valid_media(c,user,payload.path,payload.kind)
        return dict(job=jobs.submit(c,user.id,target,"recognize",payload.key,dict(path=payload.path,kind=payload.kind),"live"))


class LibraryEntry(Input):
    name:str=Field(min_length=2,max_length=60)
    topic:Literal["conv","sample","shift","time","foundation"]
    location:str=Field(min_length=1,max_length=72)
    body:str=Field(min_length=4,max_length=2200)
    kind:Literal["review","note","sample"]="sample"
    previous:UUID|None=None
    receipt:UUID|None=None


@api.post("/data/materials")
def save_document(payload:LibraryEntry,request:Request,user:User):
    user.require("data")
    with engine(request).begin() as c:
        code="upload-"+uuid4().hex[:16]
        rev=1
        attributes={"imported":True}
        if payload.receipt:
            doc=row(c,"""SELECT result FROM job WHERE id=:id AND actor=:a AND kind='recognize'
                AND state='succeeded'""",id=payload.receipt,a=user.id)
            if not doc:raise jobs.Conflict("找不到解析记录")
            attributes.update(file=doc["result"]["path"],receipt=str(payload.receipt))
        if payload.previous:
            orig=row(c,"""SELECT * FROM source WHERE id=:id AND active FOR UPDATE""",id=payload.previous)
            if not orig or not orig["attributes"].get("imported"):raise jobs.Conflict("仅能修订当前导入的资料")
            code=orig["code"]
            rev=orig["revision"]+1
            attributes={**orig["attributes"],**attributes}
            c.execute(text("UPDATE source SET active=false WHERE id=:id"),dict(id=payload.previous))
        sid=put_source(c,code,payload.topic,payload.kind,payload.name,payload.body,payload.location,
              revision=rev,attributes=attributes)
        audit(c,user.id,"data","source.revision",sid,version=rev)
        return dict(id=sid,revision=rev,job=jobs.submit(c,user.id,"data","index",f"{code}-{rev}",dict(code=code)))


@api.post("/data/import")
def intake(payload:Ticket,request:Request,user:User):
    user.require("data")
    with engine(request).begin() as c:return dict(job=jobs.submit(c,user.id,"data","ingest",payload.key,{}))


@api.post("/data/roster/{bid}")
def admit(bid:UUID,request:Request,user:User):
    user.require("data")
    with engine(request).begin() as c:
        valid=next((r for r in data.reconciliation(c) if r["registration"]==str(bid) and r["status"]=="已缴费未入班"),None)
        if not valid:raise jobs.Conflict("此报名尚未核款或已在班")
        changed=row(c,"""INSERT INTO roster(person,cohort,group_code,registration,active)
             SELECT t.person,b.cohort,b.group_code,b.id::text,true FROM booking b JOIN thread t ON b.thread_id=t.id
             WHERE b.id=:id ON CONFLICT (person,cohort) DO UPDATE SET active=true,group_code=excluded.group_code,
             registration=excluded.registration WHERE NOT roster.active RETURNING person""",id=bid)
        if not changed:raise jobs.Conflict("已存在同届在班信息，请核对原报名")
        audit(c,user.id,"data","roster.join",str(bid))
        return changed


@api.get("/data/families/{topic}/{kind}")
def family_matches(topic:str,kind:str,request:Request,user:User):
    user.require("data")
    with engine(request).connect() as c:
        return bank.compare_archive(c,topic,kind)


class Cutoff(Input):
    until:datetime|None=None


@api.post("/data/snapshot")
def snapshot(payload:Cutoff,request:Request,user:User):
    user.require("data")
    cutoff=payload.until or datetime.now(timezone.utc)
    if not cutoff.tzinfo:raise jobs.Conflict("请附上时区")
    with engine(request).begin() as c:return data.snapshot(c,cutoff)


@api.get("/data/snapshot/{uid}")
def report(uid:UUID,request:Request,user:User):
    user.require("data")
    with engine(request).connect() as c:
        r=row(c,"SELECT * FROM report WHERE id=:id AND kind='learning'",id=uid)
        if not r:raise HTTPException(404)
        return dict(r["data"],id=uid,digest=r["digest"][:12],cutoff=r["cutoff"])


class SearchInput(Ticket):
    query:str=Field(min_length=1,max_length=240)
    module:Literal["platform","data","admissions","assessment","tutor","content"]="platform"
    explain:bool=False


@api.post("/search")
def find(payload:SearchInput,request:Request,user:User):
    user.require(payload.module)
    with engine(request).begin() as c:
        return dict(job=jobs.submit(c,user.id,payload.module,"search",payload.key,
            payload.model_dump(exclude={"key"}),"live"))


@api.post("/platform/index")
def index(payload:Ticket,request:Request,user:User):
    user.require("platform")
    with engine(request).begin() as c:return dict(job=jobs.submit(c,user.id,"platform","index",payload.key,{}))


@api.get("/platform/evidence/{code}")
def evidence(code:str,request:Request,user:User,repeat:bool=False):
    from .evaluations.files import DEFAULT
    from .evaluations.scoring import METRICS
    from hashlib import sha256
    user.require("platform")
    if code not in METRICS or repeat and code!="M08":raise HTTPException(404)
    with engine(request).connect() as c:
        latest=row(c,"""SELECT results->>CAST(:key AS text) AS digest FROM experiment
                 WHERE code=:code ORDER BY recorded_at DESC LIMIT 1""",code=code,key="retest_sha256" if repeat else "sha256")
    location=(DEFAULT.parent/"retest" if repeat else DEFAULT)/(code+".jsonl")
    if not latest or not location.is_file():raise HTTPException(404)
    if sha256(location.read_bytes().replace(b"\r\n",b"\n")).hexdigest()!=latest["digest"]:
        raise jobs.Conflict("评测结果已更新，请先核对新旧版本")
    return FileResponse(location,filename=code+("-repeat" if repeat else "")+".jsonl",media_type="application/x-ndjson")


@api.get("/platform/tools/{uid}")
def tool_status(uid:UUID,request:Request,user:User):
    from .protocols import tool_receipt
    user.require("platform","admin")
    with engine(request).connect() as c:
        caller=row(c,"""SELECT actor,module FROM audit
            WHERE entity=:id AND action='tool.begin' LIMIT 1""",id=uid.hex)
        if not caller:raise HTTPException(404)
        return tool_receipt(c,caller["actor"],caller["module"],uid.hex)


@api.get("/platform/calls/{uid}")
def invocation(uid:UUID,request:Request,user:User):
    user.require("platform")
    with engine(request).connect() as c:
        r=row(c,"""SELECT id,module,model,state,prompt_version,operation,duration_ms,
            tokens_in,tokens_out,cost_micro_yuan,output->>'text' AS answer,
              output->'events' AS events,output->'tools' AS tools,output->'class_scores' AS class_scores,
              output->'token_example' AS token_example,output->'layers' AS layers,output->'attention_heads' AS heads,
              output->'kv_heads' AS kv_heads,output->>'device' AS device,started_at,input_digest
            FROM call_receipt WHERE id=:id""",id=uid)
        if not r:raise HTTPException(404)
        return r


class Assignment(Ticket):
    name:str=Field(min_length=1,max_length=60)
    blueprint:bank.Blueprint
    formal:bool=False
    roster:list[str]|None=None
    approved:str|None=Field(default=None,pattern=r"^[a-f0-9]{64}$")

    def request_digest(self):
        # Before the review step, this field did not exist on saved assignment requests.
        return fingerprint(self.model_dump(exclude={"approved"} if self.approved is None else set()))


@api.post("/assessment/papers")
def assign(payload:Assignment,request:Request,user:User):
    user.require("assessment","teacher")
    key="paper-"+user.id+"-"+payload.key
    digest=payload.request_digest()
    with engine(request).begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,5))"),dict(key=key))
        old=row(c,"SELECT payload FROM event WHERE business_key=:k",k=key)
        if old:
            if old["payload"]["digest"]!=digest:raise jobs.Conflict("组卷条件已变化")
            return old["payload"]["result"]
        result=assessment.assign(c,user.id,payload.blueprint,payload.name,payload.formal,payload.roster,
                                 approved=payload.approved)
        c.execute(text("""INSERT INTO event(scope,entity,action,payload,business_key)
           VALUES('assessment',:id,'assign',:payload,:key)"""),dict(id=result.get("id",user.id),
                 payload=Jsonb(dict(digest=digest,result=result)),key=key))
        return result


@api.get("/assessment/papers/{pid}")
def paper(pid:UUID,request:Request,user:User):
    user.require("assessment")
    with engine(request).connect() as c:
        p=assessment.paper(c,pid,user_filter(user))
        if user.duty in {"admin","teacher"}:
            qs=assessment.items(c,[q["id"] for q in p["questions"]])
            p["criteria"]=[{"answer":q["answer"],"rubric":q["rubric"]} for q in qs]
        return p


class Answers(Input):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=False)
    person:str=Field(min_length=1,max_length=45)
    answers:dict[str,str]
    review:bool=False
    images:dict[str,UUID]=Field(default_factory=dict)


@api.post("/assessment/papers/{pid}/submissions")
def submit(pid:UUID,payload:Answers,request:Request,user:User):
    user.require("assessment")
    if user.duty=="student" and payload.person!=user.id:raise PermissionError("请提交自己的答卷")
    with engine(request).begin() as c:
        images={}
        for q,job in payload.images.items():
            doc=row(c,"""SELECT result FROM job WHERE id=:j AND actor=:a AND kind='recognize' AND state='succeeded'
                     AND input->>'kind'='ocr'""",j=job,a=user.id)
            if not doc:raise jobs.Conflict("图片尚未解析")
            images[q]=dict(path=doc["result"]["path"],readable=bool(doc["result"]["text"]),
                             transcript=doc["result"]["text"])
        sid=assessment.receive(c,user.id,pid,payload.person,payload.answers,images)
        jid=jobs.submit(c,user.id,"assessment","review","review-"+sid,
                  dict(id=sid,sample=bool(payload.review and user.duty!="student")),"live")
        return dict(id=sid,job=jid)


@api.get("/assessment/submissions/{sid}")
def submission(sid:UUID,request:Request,user:User):
    user.require("assessment")
    with engine(request).connect() as c:
        sub=assessment.latest(c,sid,user_filter(user))
        sub["items"]=[assessment.public_item(q) for q in assessment.items(c,sub["questions"])]
        sub["history"]=rows(c,"""SELECT version,points,reason,signed_by,issued_at,final FROM grade
             WHERE submission_id=:s AND (final OR :staff) ORDER BY version DESC""",s=sid,staff=user.duty!="student")
        sub["appeals"]=rows(c,"""SELECT at,detail->>'reason' AS reason FROM audit
            WHERE action='grade.appeal' AND entity=:s ORDER BY seq DESC""",s=str(sid))
        sub["plans"]=rows(c,"SELECT id,state,mistake FROM practice WHERE submission_id=:s AND version=:v",s=sid,v=sub["version"])
        for item in sub["images"].values():item.pop("path",None)
        return sub


@api.get("/assessment/submissions/{sid}/image/{qid}")
def original(sid:UUID,qid:str,request:Request,user:User):
    user.require("assessment")
    with engine(request).connect() as c:
        info=assessment.latest(c,sid,user_filter(user))
        if qid not in info["images"]:raise HTTPException(404)
        return FileResponse(media.file(info["images"][qid]["path"]))


class Comment(Input):
    version:int=Field(ge=1)
    reason:str=Field(min_length=1,max_length=190)


class Signature(Comment):
    changes:dict[str,int]=Field(default_factory=dict)


@api.post("/assessment/submissions/{sid}/sign")
def sign(sid:UUID,payload:Signature,request:Request,user:User):
    user.require("assessment","teacher")
    with engine(request).begin() as c:return assessment.sign(c,user.id,sid,payload.version,payload.reason,payload.changes)


@api.post("/assessment/submissions/{sid}/appeal")
def appeal(sid:UUID,payload:Comment,request:Request,user:User):
    user.require("assessment")
    with engine(request).begin() as c:return assessment.appeal(c,user.id,sid,payload.version,payload.reason,user_filter(user))


@api.get("/tutor/plans/{uid}")
def plan(uid:UUID,request:Request,user:User):
    user.require("tutor")
    with engine(request).connect() as c:
        rec=tutor.describe(c,uid,user_filter(user))
        rec["memory"]=tutor.memory(c,rec["person"])
        return rec


@api.post("/tutor/plans/{uid}/explain")
def explain(uid:UUID,payload:Ticket,request:Request,user:User):
    user.require("tutor")
    with engine(request).begin() as c:
        rec=tutor.require(c,uid,user_filter(user))
        return dict(job=jobs.submit(c,user.id,"tutor","diagnosis",payload.key,
                                     dict(id=str(uid),person=rec["person"]),"live"))


class Turn(Input):
    seq:int=Field(ge=0)
    action:Literal["hint","draft","answer","handoff"]
    draft:str=Field(default="",max_length=480)


@api.post("/tutor/plans/{uid}/attempts")
def attempt(uid:UUID,payload:Turn,request:Request,user:User):
    user.require("tutor")
    with engine(request).begin() as c:
        return tutor.interact(c,user.id,uid,payload.seq,payload.action,payload.draft,user_filter(user))


@api.get("/tutor/plans/{uid}/sources/{sid}")
def evidence(uid:UUID,sid:UUID,request:Request,user:User):
    user.require("tutor")
    with engine(request).connect() as c:
        rec=tutor.require(c,uid,user_filter(user))
        if str(sid) not in {r["id"] for r in rec["diagnosis"].get("refs",[])}:
            raise HTTPException(404)
        r=row(c,"""SELECT name,kind,topic,body,location,attributes FROM source
                        WHERE id=:id AND active AND 'tutor'=ANY(permitted)""",id=sid)
        if not r:raise HTTPException(404)
        r.update(start=r["attributes"].get("start"),end=r["attributes"].get("end"),
                 playable=r["kind"]=="video" and (MEDIA/"lectures"/r["topic"]/"lecture.mp4").is_file())
        return r


@api.get("/tutor/plans/{uid}/sources/{sid}/file")
def excerpt(uid:UUID,sid:UUID,request:Request,user:User):
    doc=evidence(uid,sid,request,user)
    if not doc["playable"]:raise HTTPException(404)
    return FileResponse(media.file(f"lectures/{doc['topic']}/lecture.mp4"))


class Feedback(Input):
    seq:int=Field(ge=0)
    feedback:str=Field(min_length=1,max_length=380)


@api.post("/tutor/plans/{uid}/feedback")
def advise(uid:UUID,payload:Feedback,request:Request,user:User):
    user.require("tutor","teacher")
    with engine(request).begin() as c:return tutor.feedback(c,user.id,uid,payload.seq,payload.feedback)


if __name__=="__main__":
    import uvicorn
    os.environ.pop("ACADEMY_CLOUD_BATCH",None)
    config=Settings.read()
    uvicorn.run(create(config),host="127.0.0.1",port=config.web_port,access_log=False,log_level="info")
