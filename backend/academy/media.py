"""Local media tools. All paths are owned by this instance only."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import wave

from PIL import Image,ImageDraw,ImageFont
import imageio_ffmpeg

from .inference import MEDIA
from .settings import ROOT


def file(relative:str,exist=True):
    path=(MEDIA/relative).resolve(strict=exist)
    if not path.is_relative_to(MEDIA.resolve()):
        raise ValueError("invalid media name")
    return path


def digest(path:Path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()


def command(args,timeout=120):
    return subprocess.run([str(v) for v in args],check=True,stdin=subprocess.DEVNULL,
             stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,
             creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def ffmpeg(args):
    return command([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-hide_banner","-loglevel","error",
                    "-y","-threads","2",*args])


def speech(text:str,dest:Path):
    dest.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",suffix=".txt",dir=dest.parent,delete=False) as t:
        t.write(text)
    try:
        if os.name!="nt": raise RuntimeError("此合成器需要 Windows 中文语音")
        command(["powershell.exe","-NoProfile","-NonInteractive","-File",ROOT/"scripts"/"speech.ps1",
                 "-InputText",t.name,"-OutputWave",dest])
        with wave.open(str(dest)) as reader:
            return reader.getnframes()/reader.getframerate()
    finally:
        Path(t.name).unlink(missing_ok=True)


def example_media():
    folder=MEDIA/"samples"
    folder.mkdir(parents=True,exist_ok=True)
    f=folder/"inquiry.wav"
    if not f.exists():
        speech("我在上班，晚上才有时间，预算一千二百元。能不能先听一节课？",f)
    png=folder/"feedback.png"
    img=Image.new("RGB",(880,330),"#edf2f4")
    draw=ImageDraw.Draw(img)
    font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",29)
    draw.text((40,30),"试听反馈   2027 届   已脱敏",font=font,fill="#1b5c51")
    draw.rounded_rectangle((36,97,842,228),radius=18,fill="#ffffff")
    draw.text((62,119),"基础薄弱，先找端点再画重叠区间，",font=font,fill="#172e3c")
    draw.text((62,164),"这样更容易跟上。",font=font,fill="#172e3c")
    draw.text((40,255),"858 信号与系统   模拟资料",font=font,fill="#49636b")
    img.save(png)
    return f,png


if __name__=="__main__":
    from .inference import runner
    f,png=example_media()
    for kind,params in [
        ("encoder",{"entries":["采样条件","卷积的重叠长度"]}),
        ("reranker",{"entries":[["卷积的重叠长度","卷积的支撑区间取交集"],["卷积的重叠长度","班型价格"]]}),
        ("asr",{"file":"samples/inquiry.wav"}),
        ("ocr",{"file":"samples/feedback.png"})]:
        try:
            r=runner.run(kind,**params)
            print(kind,r.get("device"),len(r["values"][0]) if kind=="encoder" else r.get("text",r.get("values")))
        except Exception as e:
            print("failed",kind,type(e).__name__,str(e)[:120])
