"""M10. Exercises already in the bank. Frozen synthetic second-reader labels precede inference."""
from .. import assessment,bank,gateway
from ..db import connect
from ..settings import Settings
from .files import save


# (existing key, submitted text, independently assigned expected points, mandatory inspection, audit draw)
LABELS=(
 ("sample-number-2-v1","14 kHz",3,False,False),
 ("sample-number-2-v1","14000 Hz",3,False,True),
 ("sample-number-2-v1","14 s",0,False,False),
 ("sample-number-2-v1","模糊",None,True,False),
 ("shift-proof-3-v0","7+5；12000 ms",5,False,False),
 ("shift-proof-3-v0","12 s",2,False,False),
 ("shift-proof-3-v0","2-1;1 s",0,False,False),
 ("shift-proof-3-v0","t/t;12 s",2,True,True),
 ("shift-proof-3-v0","7+5;12 s",None,True,False),
 ("shift-proof-3-v0","5+7;12 s",5,False,False),
)


def collect(e):
    pool={q["id"]:q for q in bank.bank()}
    data=[]
    for n,(key,text,expected,must,audit) in enumerate(LABELS):
        q=pool[key]
        image=dict(readable=True,transcript="1 s") if n==8 else None
        entry=dict(id=f"submission-{n+1}",source="模拟答卷与独立标注，Qwen 初评和程序复核实测",
             bank_id=key,original=text,image=image,expected=expected,must_inspect=must,sampled=audit,
             model=gateway.QWEN,version_prompt="v1")
        try:
            proposal,ref=assessment.suggest(e,q,text)
            decision=assessment.check(q,text,proposal,image=image,call_id=ref)
            entry.update(proposal=proposal,call=ref,flags=decision["flags"],points=decision["points"],
                         steps=decision["steps"])
        except gateway.Blocked as exc:
            entry.update(error=type(exc).__name__,flags=["模型无可用回执"],points=None)
        data.append(entry)
        print(entry["id"],entry["points"],entry["flags"],flush=True)
    return data


if __name__=="__main__":
    engine=connect(Settings.read())
    try:save("M10",collect(engine))
    finally:engine.dispose()
    print(gateway.report_budget())
