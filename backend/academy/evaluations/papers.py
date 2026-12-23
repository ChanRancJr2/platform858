"""M09. Keep real solver and retrieval times separate from simulated human work."""
from time import perf_counter
from uuid import uuid4
from .. import assessment,bank
from ..db import connect
from ..settings import Settings
from .files import save


def measure():
    plans=[
       (dict(topics=["sample","shift"]),2,(270,126,64),(25,45,16)),
       (dict(topics=["sample","shift"],number=2,total=13,minutes=25),2,(316,150,75),(30,68,30)),
       (dict(topics=["shift"],choice=1,number=1,proof=0,total=5),2,(183,114,47),(19,52,24)),
       (dict(topics=["sample"],choice=1,proof=1,number=0,total=7),2,(230,125,55),(20,49,22)),
       (dict(topics=["sample","shift"],total=9),2,None,None),
       (dict(topics=["sample","shift"],minutes=4),2,None,None),
       (dict(topics=["sample","shift"]),0,None,None)]
    output=[]
    engine=connect(Settings.read())
    with engine.connect() as c:
        for n,(spec,limit,manual,assisted) in enumerate(plans):
            bp=bank.Blueprint.model_validate(spec)
            start=perf_counter()
            actual=bank.solve(assessment.pool(c),bp,limit=limit)
            ms=round((perf_counter()-start)*1000,3)
            r=dict(id=f"paper-{n+1}",source="当前题库与 CP-SAT 实测，教师各操作时间模拟",
                   limit_s=limit,blueprint=bp.model_dump(),measured_ms=ms,solver=actual)
            if manual:
                assert actual["status"]=="feasible" and actual["points"]==bp.total
                q=assessment.items(c,actual["selected"])
                assert len(q)==len({i["family"] for i in q}) and actual["minutes"]<=bp.minutes
                r.update(manual_s=dict(select=manual[0],check=manual[1],confirm=manual[2]),
                       assisted_s=dict(configure=assisted[0],check=assisted[1],confirm=assisted[2]))
            else:assert actual["status"]==("conflict" if limit else "timeout")
            output.append(r)
    engine.dispose()
    save("M09",output)


if __name__=="__main__":measure()
