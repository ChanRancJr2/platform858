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


def communicate(req):
    import torch
    from transformers import AutoTokenizer, AutoModelForCausalLM
    if "local-chat" not in models:
        device="cuda" if torch.cuda.is_available() and os.getenv("ACADEMY_CPU")!="1" else "cpu"
        torch.set_num_threads(3)
        token=AutoTokenizer.from_pretrained(HOME/"qwen",local_files_only=True)
        model=AutoModelForCausalLM.from_pretrained(HOME/"qwen",local_files_only=True,
                    dtype=torch.float16 if device=="cuda" else torch.float32,use_safetensors=True)
        models["local-chat"]=(token,model.to(device).eval(),device)
    token,model,device=models["local-chat"]
    prompt=token.apply_chat_template(req["messages"],tokenize=False,add_generation_prompt=True)
    batch=token(prompt,return_tensors="pt").to(device)
    length=batch.input_ids.shape[1]
    if length>3072:raise ValueError("input too long")
    extra={}
    with torch.inference_mode():
        if req.get("labels"):
            # Restrict only the final answer to valid class tokens. Keep model scores for inspection.
            options=req["labels"]
            if options!=list("ABCDEFGH"[:len(options)]) or len(options)<2:raise ValueError("labels")
            ids=[token.encode(x,add_special_tokens=False) for x in options]
            if any(len(i)!=1 for i in ids):raise ValueError("single token classes required")
            scores=model(**batch,use_cache=False,logits_to_keep=1).logits[0,-1,[i[0] for i in ids]].float()
            weights=torch.softmax(scores,dim=0).tolist()
            text=options[int(scores.argmax())]
            extra["class_scores"]={k:round(v,6) for k,v in zip(options,weights,strict=True)}
            size=1
        else:
            y=model.generate(**batch,do_sample=False,max_new_tokens=min(384,req.get("max_tokens",128)),
                             repetition_penalty=1.08,pad_token_id=token.eos_token_id)
            selected=y[0,length:]
            text=token.decode(selected,skip_special_tokens=True)
            size=len(selected)
    return {"text":text,"device":device,"model":"Qwen2.5-0.5B-Instruct",**extra,
            "usage":{"prompt_tokens":length,"completion_tokens":size},
            "token_example":token.convert_ids_to_tokens(batch.input_ids[0,:6]),"layers":model.config.num_hidden_layers,
            "attention_heads":model.config.num_attention_heads,"kv_heads":model.config.num_key_value_heads}


def handle(req):
    name=req["name"]
    if name=="local-chat":return communicate(req)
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
