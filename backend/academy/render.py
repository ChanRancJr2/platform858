"""Turn verified material into editable cards, a timed source clip or narrated video."""
from __future__ import annotations

import json
import shutil
import re
import math
import os
from pathlib import Path
from uuid import uuid4

from .media import speech,ffmpeg,command,digest,file
from .fixtures import COURSE,TOPICS,fingerprint
from .settings import ROOT
from .inference import MEDIA


def relative(path): return path.relative_to(MEDIA).as_posix()


def item(path,kind,**metadata):
    return dict(path=relative(path),kind=kind,bytes=path.stat().st_size,sha256=digest(path),**metadata)


def slides(folder,cards,format,topic,label,*,offset=0,total=None):
    request=folder/"render.json"
    request.write_text(json.dumps(dict(cards=cards,format=format,topic=topic,label=label,offset=offset,
                                      total=total or len(cards)),ensure_ascii=False),
                       encoding="utf8")
    try:
        command(["node",ROOT/"web"/"render.mjs",request],timeout=90)
    finally:
        request.unlink(missing_ok=True)
    return [folder/f"slide-{offset+n}.png" for n in range(len(cards))]


def caption_time(seconds):
    ms=round(seconds*1000)
    h,ms=divmod(ms,3600000)
    m,ms=divmod(ms,60000)
    s,ms=divmod(ms,1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def subtitles(folder,lines):
    output=folder/"captions.srt"
    at=0.0
    text=[]
    for duration,line in lines:
        pieces=[line[i:i+22] for i in range(0,len(line),22)] or ["课程示例"]
        for part in pieces:
            stop=at+duration/len(pieces)
            text.append(f"{len(text)+1}\n{caption_time(at)} --> {caption_time(stop)}\n{part}\n")
            at=stop
    output.write_text("\n".join(text),encoding="utf8")
    return output


def mux(folder,visual,subs,destination):
    ffmpeg(["-i",visual,"-i",subs,"-map","0:v:0","-map","0:a:0","-map","1:0","-c:v","copy",
            "-c:a","copy","-c:s","mov_text","-metadata:s:s:0","language=zho",
            "-disposition:s:0","default","-movflags","+faststart",destination])
    # Decode video and audio. Require a readable embedded subtitle stream too.
    ffmpeg(["-i",destination,"-map","0:s:0","-f","srt","-"])
    ffmpeg(["-i",destination,"-map","0:v:0","-map","0:a:0","-f","null","-"])


def narrated(folder,images,cards,dest,minimum=0):
    segments=[]
    lines=[]
    for i,(image,card) in enumerate(zip(images,cards,strict=True)):
        voice=folder/f"voice-{i}.wav"
        spoken=card["text"]
        seconds=speech(spoken,voice)
        duration=max(seconds+.23,minimum/len(cards))
        segment=folder/f"part-{i}.mp4"
        ffmpeg(["-loop","1","-framerate","12","-i",image,"-i",voice,"-af","apad",
                "-t",f"{duration:.3f}","-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p",
                "-threads","2","-c:a","aac","-ar","44100","-b:a","96k",segment])
        lines.append((duration,spoken))
        segments.append(segment)
    manifest=folder/"segments.txt"
    manifest.write_text("".join(f"file '{part.name}'\n" for part in segments),encoding="utf8")
    merged=folder/"full.mp4"
    ffmpeg(["-f","concat","-safe","1","-i",manifest,"-c","copy",merged])
    sub=subtitles(folder,lines)
    mux(folder,merged,sub,dest)
    for path in [*segments,merged,manifest,*folder.glob("voice-*.wav")]: path.unlink(missing_ok=True)
    return sum(s for s,_ in lines),sub


def recording(topic):
    """Create the synthetic source independently of the editor's script."""
    folder=MEDIA/"lectures"/topic
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/"lecture.mp4"
    marker=folder/"ready.json"
    if target.is_file() and marker.is_file():
        try:
            ready=json.loads(marker.read_text(encoding="utf8"))
            if ready["bytes"]==target.stat().st_size and digest(target)==ready["sha256"]:return target
        except (KeyError,ValueError,OSError):
            pass
    title,body,page,_=COURSE[topic]
    sentences=[v+"。" for v in body.split("。") if v]
    cards=[dict(title=title,text=part,source=page) for part in sentences]
    images=slides(folder,cards,"wide",topic,"原课录播")
    length,_=narrated(folder,images,cards,target,minimum=26)
    marker.write_text(json.dumps(item(target,"source",seconds=length)),encoding="utf8")
    return target


def clip(folder,topic,source,begin,end,dest):
    """Trim synthetic recording on the original timeline, carrying clipped captions."""
    raw=folder/"clip.mp4"
    ffmpeg(["-ss",str(begin),"-t",str(end-begin),"-i",source,"-map","0:v:0","-map","0:a:0",
            "-c:v","libx264","-threads","2","-preset","veryfast","-c:a","aac",raw])
    def seconds(value):
        h,m,s=value.split(":")
        return int(h)*3600+int(m)*60+float(s.replace(",","."))
    parts=[]
    for block in (source.parent/"captions.srt").read_text(encoding="utf8").strip().split("\n\n"):
        _,span,text=block.split("\n",2)
        a,b=map(seconds,span.split(" --> "))
        a,b=max(a,begin)-begin,min(b,end)-begin
        if b>a:
            parts.append(f"{len(parts)+1}\n{caption_time(a)} --> {caption_time(b)}\n{text}\n")
    subtitle=folder/"captions.srt"
    subtitle.write_text("\n".join(parts),encoding="utf8")
    mux(folder,raw,subtitle,dest)
    raw.unlink()
    return end-begin,subtitle


def produce(work,rev,channel,label,topic,title,body,cards,mode,previous=None,changed=None):
    folder=MEDIA/"works"/str(work)/f"{rev}-{uuid4().hex[:8]}"
    folder.mkdir(parents=True)
    try:
        copy=folder/"article.md"
        copy.write_text(f"# {title}\n\n{body}\n",encoding="utf8")
        files=[item(copy,"copy")]
        fmt={"bili":"wide","douyin":"vertical","red":"card"}.get(channel,"banner")
        if previous and changed is not None:
            updated=slides(folder,[cards[changed]],fmt,topic,label,offset=changed,total=len(cards))[0]
            paths=[file(f["path"]) for f in previous if f["kind"]=="image"]
            if len(paths)!=len(cards): raise ValueError("卡片数量改变，需整组更新")
            paths[changed]=updated
        else:
            paths=slides(folder,cards,fmt,topic,label)
        files.extend([item(path,"image",position=i) for i,path in enumerate(paths)])
        if channel in ("bili","douyin"):
            dest=folder/"course.mp4"
            if mode=="recording" and channel=="bili":
                start,stop={"conv":(3,21),"sample":(2,20),"shift":(2,19)}[topic]
                duration,caption=clip(folder,topic,recording(topic),start,stop,dest)
                attrs=dict(origin="recording",start=start,end=stop)
            else:
                duration,caption=narrated(folder,paths,cards,dest)
                attrs=dict(origin="slides+tts")
            files.extend([item(dest,"video",seconds=round(duration,2),**attrs),item(caption,"captions")])
        return files
    except Exception:
        # Keep failed attempts for troubleshooting; they are never registered or served.
        (folder/"failed").touch()
        raise
