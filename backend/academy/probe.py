"""Fixed synthetic gateway verification. Sending requires the approved batch switch."""
import argparse
from .fixtures import COURSE,seed
from .db import connect
from .settings import Settings
from .gateway import call,report_budget,QWEN,DEEPSEEK,TRIAL


def main():
    p=argparse.ArgumentParser()
    p.add_argument("model",choices=[QWEN,DEEPSEEK])
    p.add_argument("--version",default="v1")
    a=p.parse_args()
    engine=connect(Settings.read())
    with engine.begin() as c:
        seed(c)
    stream=[]
    msg=[{"role":"system","content":"你是信号与系统助教。仅依据资料回答，给出页码，限 60 字。"},
         {"role":"user","content":"资料："+COURSE["conv"][1]+" 讲义第 18 页。为什么图形中间是平台？"}]
    result=call(engine,module="platform",task=TRIAL+"/model-probe",operation="answer",
                messages=msg,model=a.model,version=a.version,max_tokens=220,emit=stream.append)
    if not result["cached"]:
        assert "".join(stream)==result["text"]
    print(a.model,"stream events",result["events"],"tokens",result["usage"]["prompt_tokens"],
          result["usage"]["completion_tokens"],"cached",result["cached"],"evidence",result["id"])
    print("source citation","18" in result["text"],"terminology","重叠" in result["text"])
    print(report_budget())


if __name__=="__main__":
    main()
