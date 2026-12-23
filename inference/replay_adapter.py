"""Reload a saved adapter and re-score held-out IDs in a fresh offline process."""
from __future__ import annotations

from lora import MODEL, OUT, LABELS, prompt, metrics
import json
from hashlib import sha256
from time import perf_counter

import torch
from transformers import AutoModelForCausalLM,AutoTokenizer
from peft import PeftModel


def replay():
    start=perf_counter()
    report=json.loads((OUT/"report.json").read_text(encoding="utf8"))
    raw=(OUT/"samples.jsonl").read_bytes().replace(b"\r\n",b"\n")
    samples=[json.loads(line) for line in raw.splitlines() if line]
    held=[r for r in samples if r["split"]=="test"]
    adapter=OUT/"adapter"
    digest=sha256((adapter/"adapter_model.safetensors").read_bytes()).hexdigest()
    origin=json.loads((MODEL/"origin.json").read_text(encoding="utf8"))
    if (report["data_sha256"]!=sha256(raw).hexdigest() or digest!=report["adapter_sha256"] or
        report["revision"]!=origin["commit"] or report["tested"]!=[r["id"] for r in held] or
        {r["family"] for r in held}&{r["family"] for r in samples if r["split"]!="test"}):
        raise ValueError("样本、权重版本或母题分组异常")
    device="cuda" if torch.cuda.is_available() else "cpu"
    dtype=torch.bfloat16 if device=="cuda" and torch.cuda.is_bf16_supported() else torch.float32
    tokenizer=AutoTokenizer.from_pretrained(MODEL,local_files_only=True,padding_side="left")
    base=AutoModelForCausalLM.from_pretrained(MODEL,dtype=dtype,local_files_only=True,
                                               use_safetensors=True).to(device)
    base.config.use_cache=False
    model=PeftModel.from_pretrained(base,adapter,is_trainable=False,local_files_only=True).eval()
    ids=[tokenizer.encode(label,add_special_tokens=False) for label in LABELS]
    if any(len(t)!=1 for t in ids):raise ValueError("预期每个标签为一个词元")
    pred=[]
    with torch.inference_mode():
        for i in range(0,len(held),2):
            prompts=[tokenizer.apply_chat_template([dict(role="user",content=prompt(r))],
                    tokenize=False,add_generation_prompt=True) for r in held[i:i+2]]
            batch=tokenizer(prompts,padding=True,add_special_tokens=False,return_tensors="pt").to(device)
            logits=model(**batch,logits_to_keep=1).logits[:,-1,:].float()[:,[x[0] for x in ids]]
            pred.extend(list(LABELS)[x] for x in logits.argmax(dim=1).tolist())
    result=metrics(held,pred)
    output=dict(model=report["model"],revision=origin["commit"],adapter_sha256=digest,
                sample_sha256=report["data_sha256"],duration_s=round(perf_counter()-start,2),
                device=device,fresh_process=True,tested=report["tested"],gold=report["gold"],
                scores=result,agrees_with_training=result==report["lora"])
    (OUT/"replay.json").write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("重新加载",device,len(pred),"条，宏平均 F1",result["macro_f1"],"逐例一致",output["agrees_with_training"])
    if not output["agrees_with_training"]:raise ValueError("模型复跑不同，已保留结果，请对照运行环境和精度")


if __name__=="__main__":replay()
