"""Run the simulated learner through real dialogue, enrollment and attribution services."""
from __future__ import annotations

from datetime import datetime,timedelta,timezone
from uuid import UUID
from sqlalchemy import text

from . import sales,jobs,content,data
from .db import connect,row,rows
from .fixtures import seed
from .settings import Settings
from .gateway import report_budget


def run():
    settings=Settings.read()
    engine=connect(settings)
    start=datetime(2026,12,1,11,30,tzinfo=timezone.utc)
    with engine.begin() as c:
        seed(c)
        work=row(c,"""SELECT w.id,w.revision FROM work w JOIN job j
              ON j.input->>'project'=w.project_id::text WHERE j.business_key='launch-demo-v2' AND w.channel='red'""")
        if not work:raise RuntimeError("先执行内容制作")
        receipt=content.publish(c,"demo",work["id"],work["revision"],2380,at=start-timedelta(hours=12))
        tid=sales.new_thread(c,"模拟学员-04",work=work["id"],at=start)
        print(tid,receipt)
    steps=[
      ["备考 2027 届，基础薄弱，可以发入门试听吗？",None],
      ["试听能听懂，但是自己做不出来。"],
      ["是推导中间卡住了。请比较各班批改次数、学费和答疑方式。"],
      ["确认报 2027 届基础班，我想报名。"],
    ]
    for turn,lines in enumerate(steps):
        with engine.begin() as c:
            for j,txt in enumerate(lines):
                kw=dict(message=txt) if txt else dict(clip="samples/inquiry.wav")
                for delivery in range(2):
                    msg=sales.incoming(c,tid,f"wx-case-v4-{turn}-{j}",**kw,
                              at=start+timedelta(days=turn,seconds=j))
                    if delivery: assert msg["duplicate"]
            uid=jobs.submit(c,"demo","admissions","reply","syn-consult-v4-"+str(turn),
                            dict(thread=tid,benchmark=True),"live")
            state=row(c,"SELECT state FROM job WHERE id=:id",id=uid)
            if state["state"] in ("failed","blocked"): jobs.retry(c,uid,"demo")
        jobs.run_once(engine,settings,"live",{"reply":sales.reply},uid)
        with engine.connect() as c:
            state=row(c,"SELECT state,error FROM job WHERE id=:id",id=uid)
            print(turn,state,flush=True)
            assert state["state"]=="succeeded",state["error"]
            snapshot=sales.read(c,tid)
            reply=snapshot["replies"][turn]
            print(reply["through"],reply["body"][:90],reply["facts"]["last_action"],reply["tools"])
            assert reply["through"]==turn+2
    with engine.begin() as c:
        assert len(snapshot["replies"])==4 and len(snapshot["messages"])==5
        assert snapshot["facts"]["budget"]==1200 and snapshot["facts"]["ready"]
        bid=sales.confirm(c,tid,"demo",start+timedelta(days=3,hours=1))["id"]
        assert "预算多少" not in snapshot["replies"][2]["body"]
        sales.settle(c,"demo",bid,"TEST-IN-04",98000,at=start+timedelta(days=4))
        assert sales.settle(c,"demo",bid,"TEST-IN-04",98000)["reused"]
        sales.settle(c,"demo",bid,"TEST-REFUND-04",10000,refund_of="TEST-IN-04",at=start+timedelta(days=5))
        print("转换",data.conversions(c,start+timedelta(days=15)))
        print("反馈",data.material_feedback(c))
        print("核班",data.reconciliation(c)[:2])
    print(report_budget())
    engine.dispose()


if __name__=="__main__":
    run()
