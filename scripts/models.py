"""Download fixed model weights for local evaluation. No remote model code or credentials."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import time
from urllib.request import Request, urlopen

HOME = Path(__file__).resolve().parents[1] / ".local" / "models"
MODELS = {
    "encoder": ("BAAI/bge-small-zh-v1.5","7999e1d3359715c523056ef9478215996d62a620",
                "config.json special_tokens_map.json tokenizer.json tokenizer_config.json vocab.txt model.safetensors"),
    "reranker": ("BAAI/bge-reranker-base","2cfc18c9415c912f9d8155881c133215df768a70",
                "config.json sentencepiece.bpe.model special_tokens_map.json tokenizer.json tokenizer_config.json model.safetensors"),
    "qwen": ("Qwen/Qwen2.5-0.5B-Instruct","7ae557604adf67be50417f59c2c2f167def9a775",
                "config.json generation_config.json merges.txt tokenizer.json tokenizer_config.json vocab.json model.safetensors"),
    "asr": ("funasr/paraformer-zh","54ce23dcc980db731399f0defd4b2ed57e420a75",
                "am.mvn config.yaml configuration.json seg_dict tokens.json model.pt"),
}


def fetch(url, path: Path, record):
    expected = record.get("lfs", {}).get("oid", "")
    size=record["size"]
    target=path.with_suffix(path.suffix+".part")
    if path.is_file() and path.stat().st_size==size:
        with path.open("rb") as f:
            if not expected or hashlib.file_digest(f,"sha256").hexdigest()==expected:
                return
    for attempt in range(4):
        try:
            offset=target.stat().st_size if target.exists() else 0
            if offset!=size:
                req=Request(url,headers={"Range":f"bytes={offset}-"} if 0<offset<size else {})
                with urlopen(req,timeout=120) as r:
                    mode="ab" if r.status==206 and offset and r.headers.get("Content-Range","").startswith(f"bytes {offset}-") else "wb"
                    with target.open(mode) as f:
                        shutil.copyfileobj(r,f,1<<20)
            if target.stat().st_size!=size:
                raise RuntimeError("incomplete file")
            if expected:
                with target.open("rb") as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=expected:
                        raise ValueError("weight checksum mismatch")
            target.replace(path)
            print(path.parent.name,path.name,size,flush=True)
            return
        except Exception as exc:
            print("download error",path.name,type(exc).__name__,getattr(exc,"code",None),flush=True)
            if attempt==3:
                raise RuntimeError("download failed: "+path.name) from None
            time.sleep(2**attempt)


def install(key):
    model,rev,filenames=MODELS[key]
    dest=HOME/key
    dest.mkdir(parents=True,exist_ok=True)
    url=f"https://huggingface.co/api/models/{model}/tree/{rev}"
    with urlopen(url,timeout=60) as response:
        refs={r["path"]:r for r in json.load(response)}
    for file in filenames.split():
        record=refs[file]
        if file.endswith((".pt",".safetensors")) and not record.get("lfs",{}).get("oid"):
            raise RuntimeError("weight digest missing")
        fetch(f"https://huggingface.co/{model}/resolve/{rev}/{file}", dest/file, record)
    (dest/"origin.json").write_text(json.dumps({"model":model,"commit":rev,
       "files":{k:refs[k] for k in filenames.split()}},indent=2),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("models",nargs="*")
    a=p.parse_args()
    errors=[]
    for name in (a.models or MODELS):
        try:
            install(name)
        except Exception as e:
            print(name,type(e).__name__,getattr(e,"code",None),flush=True)
            errors.append(name)
    if errors:
        raise SystemExit("未完成 "+", ".join(errors))
