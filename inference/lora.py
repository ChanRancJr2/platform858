"""Local Qwen LoRA, compared with direct prompting and retrieval on unseen families."""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import argparse
import hashlib
import json
import os
import random
import time

ROOT=Path(__file__).resolve().parents[1]
LOCAL=ROOT/".local"
MODEL=LOCAL/"models"/"qwen"
OUT=LOCAL/"resume"/"lora"
os.environ.update(TRANSFORMERS_OFFLINE="1",HF_HUB_OFFLINE="1",TOKENIZERS_PARALLELISM="false",
                  HF_HUB_DISABLE_TELEMETRY="1",OMP_NUM_THREADS="3",MKL_NUM_THREADS="3")
LABELS={"A":"范围定位","B":"时移方向","C":"采样条件","D":"代数运算"}
# Each row is a distinct task family. Numeric variants of one row stay in its split.
FAMILIES={
    "A":[
       ("conv-intersection","卷积求重叠长度，答卷把两个区间的并集宽度 {n} 当成了积分长度。"),
       ("rect-left","做矩形卷积时只用了一个信号的起点 {n}，漏掉了另一个下限。"),
       ("shift-support","时移后只移动了区间左端，右端仍然写 {n} 秒。"),
       ("conv-right","画交集时把右端点取成较大的 {n}，未取较小终点。"),
       ("conv-plateau","两个宽度不等的矩形卷积，分段界点漏掉了 {n}，整个中间重叠段消失。"),
       ("conv-disjoint","两个支撑区间根本没有交集，却把负的重叠长度 -{n} 写入答案。")],
    "B":[
       ("delay","x(t-{n}) 被画成向左移动，和推迟的方向相反。"),
       ("advance","把 x(t+{n}) 解释成延时，所有点都向右移动了。"),
       ("impulse","冲激 δ(t-{n}) 的位置被画在负半轴。"),
       ("step","阶跃 u(t+{n}) 的跳变时刻写成正数，混淆了提前和推迟。"),
       ("delay-sequence","序列 x[k-{n}] 对应的平移箭头指向左方。"),
       ("peak","原来峰值在零点，代入 t+{n} 后却说峰在 {n} 秒，平移方向弄反。")],
    "C":[
       ("sampling-rate","最高频率 {n} 千赫，采样频率直接取成最高频率，没有检查两倍条件。"),
       ("overlap","频谱搬移后相邻镜像已经重叠 {n} 赫兹，却断言能无失真重建。"),
       ("radian","给的是最高角频率 {n}π，却当作普通频率代入奈奎斯特条件。"),
       ("undersample","采样率只有最高频率的 1.{n} 倍，答卷说不会出现混叠。"),
       ("edge","采样率正好两倍，未考虑端点 {n} 千赫的谱线相位就保证可还原。"),
       ("period","把采样周期上界取成 1 除以带宽 {n}，漏检奈奎斯特极限。")],
    "D":[
       ("subtract","卷积区间端点都正确，最后的减法把 {n}+2 减 {n} 算成 3。"),
       ("height","积分上下限正确，两个高度都为 {n}，相乘时漏了一个因子。"),
       ("units","采样条件列式正确，最后把 {n} 毫秒换成秒时少除一个 1000。"),
       ("sum","时移方向和步骤都正确，但最后 2 加 {n} 的算术出错。"),
       ("primitive","积分范围已经核对正确，对 2t 求原函数时仍多乘了系数 {n}。"),
       ("fraction","代入和公式均正确，在最后一步把 1/{n} 与 1/{n} 相加算成 1/(2×{n})。")],
}


def examples():
    data=[]
    for key,families in FAMILIES.items():
        for i,(family,template) in enumerate(families):
            split="train" if i<4 else ("valid" if i==4 else "test")
            for n in (2,3,5,7) if split=="train" else (4,6):
                data.append(dict(id=family+f"-{n}",family=family,text=template.format(n=n),label=key,split=split))
    groups=[{x["family"] for x in data if x["split"]==p} for p in ("train","valid","test")]
    assert not any(groups[i]&groups[j] for i in range(3) for j in range(i))
    return data


def metrics(items,pred):
    matrix={label:{key:0 for key in LABELS} for label in LABELS}
    errors=[]
    for row,out in zip(items,pred,strict=True):
        matrix[row["label"]][out]+=1
        if row["label"]!=out:errors.append(row["id"])
    f1={}
    for k in LABELS:
        true=matrix[k][k]
        denom=sum(matrix[k].values())+sum(row[k] for row in matrix.values())
        f1[k]=round(2*true/denom,5) if denom else 0
    return dict(macro_f1=round(sum(f1.values())/len(f1),4),class_f1=f1,confusion=matrix,
                errors=errors,predictions=pred)


def prompt(item,neighbors=()):
    guide="判断首要错因，只返回一个字母。A 范围定位；B 时移方向；C 采样条件；D 代数运算。"
    refs="".join(f"\n例：{n['text']} 错因：{n['label']}" for n in neighbors)
    return guide+refs+"\n作答："+item["text"]+"\n错因："


def train(epochs=3):
    import torch
    from transformers import AutoTokenizer,AutoModelForCausalLM
    from peft import LoraConfig,get_peft_model,TaskType
    from worker import score
    import worker
    import gc
    torch.manual_seed(858)
    torch.set_num_threads(3)
    device="cuda" if torch.cuda.is_available() else "cpu"
    dtype=torch.bfloat16 if device=="cuda" and torch.cuda.is_bf16_supported() else torch.float32
    start=time.time()
    OUT.mkdir(exist_ok=True,parents=True)
    data=examples()
    raw="".join(json.dumps(item,ensure_ascii=False)+"\n" for item in data)
    (OUT/"samples.jsonl").write_text(raw,encoding="utf-8")
    training,valid,test=([r for r in data if r["split"]==part] for part in ("train","valid","test"))
    vectors=torch.tensor(score("encoder",[t["text"] for t in training+test])["values"])
    top=(vectors[len(training):] @ vectors[:len(training)].T).topk(2).indices
    neighbors=[[training[i] for i in group] for group in top.tolist()]
    worker.models.clear()
    gc.collect()
    if device=="cuda":torch.cuda.empty_cache()
    tokenizer=AutoTokenizer.from_pretrained(MODEL,local_files_only=True,padding_side="left")
    base=AutoModelForCausalLM.from_pretrained(MODEL,dtype=dtype,use_safetensors=True,
                                               local_files_only=True).to(device)
    base.config.use_cache=False
    tokens=[tokenizer.encode(k,add_special_tokens=False) for k in LABELS]
    assert all(len(x)==1 for x in tokens)
    ids=[x[0] for x in tokens]
    model=base
    print("start",device,dtype,"train",len(training),"val",len(valid),"test",len(test),flush=True)

    def logits(lines):
        formatted=[tokenizer.apply_chat_template([{"role":"user","content":s}],tokenize=False,add_generation_prompt=True) for s in lines]
        batch=tokenizer(formatted,padding=True,add_special_tokens=False,return_tensors="pt").to(device)
        last=model(**batch,logits_to_keep=1).logits[:,-1,:].float()
        return last[:,ids]

    def evaluate(items,rag=None):
        model.eval()
        predictions=[]
        with torch.inference_mode():
            for i in range(0,len(items),2):
                batch=[prompt(item,rag[j] if rag else []) for j,item in enumerate(items[i:i+2],start=i)]
                predictions.extend([list(LABELS)[j] for j in logits(batch).argmax(dim=1).tolist()])
        return metrics(items,predictions)

    direct=evaluate(test)
    retrieval=evaluate(test,neighbors)
    print("prompt",direct["macro_f1"],"rag",retrieval["macro_f1"],flush=True)
    params=dict(r=8,lora_alpha=16,lora_dropout=0.05,target_modules=["q_proj","v_proj"],bias="none")
    model=get_peft_model(base,LoraConfig(task_type=TaskType.CAUSAL_LM,**params))
    model.print_trainable_parameters()
    optimizer=torch.optim.AdamW((p for p in model.parameters() if p.requires_grad),lr=2e-4)
    rng=random.Random(858)
    epochs_run=[]
    for epoch in range(epochs):
        rng.shuffle(training)
        model.train()
        losses=[]
        for i in range(0,len(training),4):
            batch=training[i:i+4]
            optimizer.zero_grad(set_to_none=True)
            target=torch.tensor([list(LABELS).index(r["label"]) for r in batch],device=device)
            loss=torch.nn.functional.cross_entropy(logits([prompt(t) for t in batch]),target)
            if not torch.isfinite(loss):raise RuntimeError("loss not finite")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(),1.0)
            optimizer.step()
            losses.append(round(loss.item(),6))
        val=evaluate(valid)
        stats={"epoch":epoch+1,"losses":losses,"valid_macro_f1":val["macro_f1"]}
        epochs_run.append(stats)
        print(stats,flush=True)
    adapter=OUT/"adapter"
    model.save_pretrained(adapter,safe_serialization=True)
    tuned=evaluate(test)
    result=dict(model="Qwen/Qwen2.5-0.5B-Instruct",revision=json.loads((MODEL/"origin.json").read_text())["commit"],
        type="first-error constrained A-D classification",seed=858,torch=str(torch.__version__),
        device=device,config=params,batch_size=4,learning_rate=2e-4,labels=LABELS,
        count=dict(Counter(t["split"] for t in data)),epochs=epochs_run,seconds=round(time.time()-start,2),
        trainable=model.get_nb_trainable_parameters()[0],data_sha256=hashlib.sha256(raw.encode()).hexdigest(),
        adapter_sha256=hashlib.sha256((adapter/"adapter_model.safetensors").read_bytes()).hexdigest(),
        families={p:sorted({r["family"] for r in data if r["split"]==p}) for p in ("train","valid","test")},
        tested=[x["id"] for x in test],gold=[x["label"] for x in test],
        retrieved=[[r["id"] for r in ex] for ex in neighbors],
        prompt=direct,rag=retrieval,lora=tuned)
    (OUT/"report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print("LoRA",tuned["macro_f1"],"seconds",result["seconds"],flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--epochs",type=int,default=3)
    train(p.parse_args().epochs)
