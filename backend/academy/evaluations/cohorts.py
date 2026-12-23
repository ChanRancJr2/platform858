"""M01, M03 and M11 use simulated actions. Dates, duplicates and exclusions are explicit."""
from __future__ import annotations

from datetime import datetime,timedelta,timezone
from collections import Counter
from uuid import uuid4
from .. import sales,data
from ..db import row
from ..settings import Settings
from .lab import database
from .files import save

BASE=datetime(2026,11,5,19,tzinfo=timezone(timedelta(hours=8)))
DAY=timedelta(days=1)


def marketing():
    for arm in ("experience","cluster"):
        for n,(ch,topic) in enumerate((("wechat","shift"),("red","sample"),("wechat","sample"),("red","shift"))):
            code=f"{arm}-{n}"
            published=BASE+n*DAY
            cutoff=BASE+16*DAY
            contacts=[]
            for i in range((1,2,2,1)[n] if arm=="experience" else (3,2,3,2)[n]):
                contacts.append(dict(id=f"{code}-{i}",person=f"{code}-p{i}",intent=True,
                  at=(published+timedelta(hours=3+i)).isoformat(),source_known=True))
            contacts.extend([contacts[0].copy(),dict(contacts[0],id=code+"-reply"),
                 dict(contacts[0],id=code+"-day7",person=code+"-late",at=(published+7*DAY).isoformat()),
                 dict(contacts[0],id=code+"-noise",person=code+"-bot",intent=False),
                 dict(contacts[0],id=code+"-unknown",person=code+"-anon",source_known=False)])
            yield dict(id=code,arm=arm,channel=ch,topic=topic,published=published.isoformat(),
                     cutoff=cutoff.isoformat(),views_7d=[226,180,202,192][n],contacts=contacts,
                     source="模拟发布回执、七日浏览与咨询事件")


def enrollment(arm):
    for n in range(10):
        opened=BASE if n!=9 else BASE+timedelta(hours=1)
        ident=arm+"-"+str(n+1)
        pay=n in {"basic":(0,1,4,5,8,9),"advisor":(0,1,2,3,4,5,8,9),
                  "manual":(0,1,2,4,5,8,9)}[arm]
        ledger=[]
        if pay:
            receipt=dict(receipt=ident+"-paid",verified=(opened+(14 if n==8 else 3)*DAY).isoformat(),
                         cents=98000,refund_of=None)
            ledger=[receipt,receipt.copy()]
            if n in (4,5):
                ledger.append(dict(receipt=ident+"-refund",verified=(opened+8*DAY).isoformat(),
                              cents=(98000 if n==4 else 10000),refund_of=receipt["receipt"]))
        yield dict(id=ident,arm=arm,person=ident,channel="referral",opened=opened.isoformat(),
              cutoff=(BASE+14*DAY).isoformat(),confirmed=(opened+2*DAY).isoformat() if n!=6 else None,
              payments=ledger,source="人工对照行为模拟" if arm=="manual" else "模拟咨询、报名及核款退费")


def check_payments(records):
    """Replay each assignment in a fresh DB and independently compare the SQL grouping."""
    from .scoring import payment_outcome
    for arm in ("basic","advisor","manual"):
        group=[p for p in records if p["arm"]==arm]
        with database(Settings.read(),uuid4().hex) as engine,engine.begin() as c:
            for item in group:
                at=datetime.fromisoformat(item["opened"])
                tid=sales.new_thread(c,item["person"],"referral",at=at)
                sales.incoming(c,tid,item["id"],message="确认本期班型",at=at)
                sales.dispatch(c,tid,dict(seq=1,body="测试报名",facts=dict(ready=True,group="starter",cohort=2027),
                                           sources=[],tools=[]),"demo")
                if item["confirmed"]:
                    bid=sales.confirm(c,tid,"demo",datetime.fromisoformat(item["confirmed"]))["id"]
                    for event in item["payments"]:
                        sales.settle(c,"demo",bid,event["receipt"],event["cents"],event["refund_of"],
                                     datetime.fromisoformat(event["verified"]))
            observed=data.conversions(c,datetime.fromisoformat(group[0]["cutoff"]))
            assert len(observed)==1
            outcomes=Counter(payment_outcome(r)["state"] for r in group)
            assert observed[0]["paid"]==outcomes["paid"]
            assert observed[0]["persons"]==len(group)-outcomes["immature"]
            for r in group:r["verified_sql"]={k:observed[0][k] for k in ("paid","persons")}


def retention():
    for arm in ("standard","tutor"):
        for n in range(8):
            start=BASE+n*DAY
            case=arm+"-"+str(n+1)
            correct=n in ((0,2,4,5,6) if arm=="standard" else (0,1,2,3,4,5,6))
            attempt=None if n==7 else dict(at=(start+7*DAY+timedelta(hours=2)).isoformat(),
                correct=correct,unseen=n!=6,hints=1 if n==5 else 0,first=True,independent=n!=5)
            yield dict(id=case,person=case,arm=arm,minutes=40,difficulty=2,assigned=start.isoformat(),
                  paired=str(n+1),attempt=attempt,source="模拟分组、等时学习与一周后独立测试，无真实学习成效推断")


if __name__=="__main__":
    save("M01",list(marketing()))
    bookings=[p for arm in ("basic","advisor","manual") for p in enrollment(arm)]
    check_payments(bookings)
    save("M03",bookings)
    save("M11",list(retention()))
