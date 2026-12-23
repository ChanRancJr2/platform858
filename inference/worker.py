"""Offline inference, in an isolated environment. Only JSON lines on stdout."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import sys
import traceback
import warnings

ROOT=Path(__file__).resolve().parents[1]
HOME=ROOT/".local"/"models"
os.environ.update(TRANSFORMERS_OFFLINE="1",HF_HUB_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
                  MODELSCOPE_CACHE=str(HOME/"ms"),TOKENIZERS_PARALLELISM="false",OMP_NUM_THREADS="3",
                  MKL_NUM_THREADS="3",NUMBA_CACHE_DIR=str(HOME/"numba"))
warnings.filterwarnings("ignore",category=FutureWarning)
models={}


def encoder(name):
    import torch
    from transformers import AutoModel, AutoModelForSequenceClassification,AutoTokenizer
    if name not in models:
        torch.set_num_threads(3)
        cls=AutoModel if name=="encoder" else AutoModelForSequenceClassification
        path=HOME/name
        token=AutoTokenizer.from_pretrained(path,local_files_only=True)
        dev="cuda" if torch.cuda.is_available() and os.getenv("ACADEMY_CPU")!="1" else "cpu"
        model=cls.from_pretrained(path,local_files_only=True,use_safetensors=True,
                    dtype=torch.float16 if dev=="cuda" else torch.float32).to(dev).eval()
        models[name]=(token,model,dev)
    return models[name]


def score(name,entries):
    import torch
    token,model,device=encoder(name)
    values=[]
    with torch.inference_mode():
        for i in range(0,len(entries),8):
            batch=entries[i:i+8]
            if name=="reranker":
                batch=[tuple(pair) for pair in batch]
            args=token(batch,padding=True,truncation=True,max_length=384,return_tensors="pt").to(device)
            y=model(**args)
            if name=="encoder":
                part=torch.nn.functional.normalize(y.last_hidden_state[:,0].float(),p=2,dim=1)
            else:
                part=torch.sigmoid(y.logits.view(-1).float())
            values.extend(part.cpu().tolist())
    return {"values":values,"device":device,"model":name}


def audio(path):
    from funasr import AutoModel
    import torch
    torch.set_num_threads(3)
    if "asr" not in models:
        models["asr"]=AutoModel(model=str(HOME/"asr"),disable_update=True,disable_pbar=True,
                                 device="cpu",ncpu=3,trust_remote_code=False)
    result=models["asr"].generate(input=str(path),batch_size=1,disable_pbar=True)
    return {"text":result[0]["text"],"model":"funasr/paraformer-zh","device":"cpu"}


def recognize(path):
    from rapidocr_onnxruntime import RapidOCR
    if "ocr" not in models:
        models["ocr"]=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)
    lines,_=models["ocr"](str(path))
    return {"text":"\n".join(x[1] for x in lines or []),"model":"RapidOCR","device":"cpu"}


def handle(req):
    name=req["name"]
    if name in ("encoder","reranker"):
        return score(name,req["entries"])
    if name in ("asr","ocr"):
        path=(ROOT/".local"/"resume"/"media"/req["file"]).resolve(strict=True)
        if not path.is_relative_to((ROOT/".local"/"resume"/"media").resolve()):
            raise ValueError("file must belong to this workspace")
        return audio(path) if name=="asr" else recognize(path)
    raise ValueError("unsupported task")


if __name__=="__main__":
    out=sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        for line in sys.stdin:
            try:
                result={"result":handle(json.loads(line))}
            except Exception as e:
                traceback.print_exc()
                result={"error":type(e).__name__}
            print(json.dumps(result,ensure_ascii=False),file=out,flush=True)
