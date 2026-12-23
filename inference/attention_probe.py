"""Check causal masking, head dimensions and token boundaries on the installed local Qwen."""
import json
from pathlib import Path
import os
os.environ.update(TRANSFORMERS_OFFLINE="1",HF_HUB_OFFLINE="1")
import torch
from transformers import AutoModelForCausalLM,AutoTokenizer

LOCAL=Path(__file__).resolve().parents[1]/".local"


def main():
    torch.set_num_threads(3)
    home=LOCAL/"models"/"qwen"
    tok=AutoTokenizer.from_pretrained(home,local_files_only=True)
    device="cuda" if torch.cuda.is_available() and os.getenv("ACADEMY_CPU")!="1" else "cpu"
    model=AutoModelForCausalLM.from_pretrained(home,local_files_only=True,use_safetensors=True,
        dtype=torch.float16 if device=="cuda" else torch.float32,attn_implementation="eager").to(device).eval()
    line="在职，晚上才能听课。"
    ids=tok.encode(line,add_special_tokens=False)
    prompt=tok.apply_chat_template([dict(role="user",content=line)],tokenize=False,add_generation_prompt=True)
    batch=tok(prompt,return_tensors="pt",add_special_tokens=False).to(device)
    length=batch.input_ids.shape[1]
    with torch.inference_mode():
        output=model(**batch,output_attentions=True,use_cache=True,logits_to_keep=1)
    conf=model.config
    matrices=torch.cat(output.attentions).float()
    leak=matrices.triu(1).abs().max().item()
    error=(matrices.sum(-1)-1).abs().max().item()
    layer=model.model.layers[0].self_attn
    dims={k:getattr(layer,k+"_proj").out_features for k in ("q","k","v")}
    if (tuple(matrices.shape)!=(conf.num_hidden_layers,conf.num_attention_heads,length,length)
        or leak>1e-7 or error>0.003 or not torch.isfinite(matrices).all()
        or tok.decode(ids)!=line or conf.hidden_size!=dims["q"]
        or dims["k"]!=dims["v"] or dims["k"]*conf.num_attention_heads!=dims["q"]*conf.num_key_value_heads):
        raise ValueError("注意力、词元或投影维度不一致")
    report=dict(architecture=type(model).__name__,device=device,sample=line,ids=ids,
                decoded=tok.decode(ids),template_tokens=length,hidden_size=conf.hidden_size,
                max_positions=conf.max_position_embeddings,projections=dims,layers=conf.num_hidden_layers,
                heads=conf.num_attention_heads,kv_heads=conf.num_key_value_heads,attention=list(matrices.shape),
                max_future_attention=leak,max_row_error=round(error,8),
                first_head_last_position=[round(x,6) for x in matrices[0,0,-1].tolist()])
    dest=LOCAL/"resume"/"proof"/"attention.json"
    dest.parent.mkdir(exist_ok=True,parents=True)
    dest.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("自注意力实测",report["attention"],"未来位置最大权重",leak,"归一化误差",error)


if __name__=="__main__":main()
