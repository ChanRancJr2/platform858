"""Run an explicit local ingestion job. Optional schedule lives only in this process."""
import os
from pathlib import Path
import argparse

from .settings import Settings, LOCAL

for key in ("PREFECT_API_URL","PREFECT_API_KEY","PREFECT_PROFILE"):
    os.environ.pop(key,None)
home=LOCAL/"resume"/"prefect-desktop"
home.mkdir(exist_ok=True,parents=True)
os.environ.update(PREFECT_HOME=str(home),PREFECT_SERVER_ANALYTICS_ENABLED="false",
                  PREFECT_LOGGING_LEVEL="WARNING",
                  PREFECT_SERVER_EPHEMERAL_STARTUP_TIMEOUT_SECONDS="90")

from prefect import flow,task
from . import data
from .db import connect

HOURLY="0 * * * *"


@task(name="读取合成授权导出",retries=1)
def export():
    return list(data.messages())


@task(name="脱敏、跨日切分并登记",retries=1)
def write(records):
    engine=connect(Settings.read())
    try:
        with engine.begin() as c:
            return data.ingest(c,records)
    finally:
        engine.dispose()


@flow(name="858 合成咨询导入", persist_result=False, log_prints=False)
def intake():
    return write(export())


def verify_hourly():
    """Advance a synthetic clock across two hourly slots, without registering a schedule."""
    import asyncio
    from datetime import datetime,timezone,timedelta
    import json
    from prefect.server.schemas.schedules import CronSchedule
    from .db import row
    start=datetime(2026,12,23,15,55,tzinfo=timezone.utc)
    cron=CronSchedule(cron=HOURLY,timezone="Asia/Shanghai")
    slots=asyncio.run(cron.get_dates(n=2,start=start))
    if slots!=[start+timedelta(minutes=5),start+timedelta(minutes=65)]:
        raise RuntimeError("整点批次计算不符")
    receipts=[]
    engine=connect(Settings.read())
    try:
        for slot in slots:
            state=intake(return_state=True)
            result=state.result()
            if not state.is_completed():raise RuntimeError("导入未完成")
            with engine.connect() as c:
                counts=row(c,"""SELECT count(DISTINCT i.batch) AS batches,count(*) AS cases
                   FROM intake i JOIN conversation_case t USING(batch)
                   WHERE left(i.batch,12)=:batch""",batch=result["batch"])
            if counts!=dict(batches=1,cases=result["cases"]):raise RuntimeError("入库数不符")
            receipts.append(dict(scheduled=slot.isoformat(),flow_run=str(state.state_details.flow_run_id),
                                 state=state.name,summary=result,persisted=counts))
    finally:
        engine.dispose()
    if receipts[0]["flow_run"]==receipts[1]["flow_run"] or not receipts[1]["summary"]["reused"]:
        raise RuntimeError("缺少独立回放记录")
    target=LOCAL/"resume"/"proof"/"intake.json"
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(dict(simulated_clock=True,cron=HOURLY,timezone=cron.timezone,
                     runs=receipts),indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print("两次 Prefect 导入完成，核对整点、批次与案例数",counts)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--hourly",action="store_true")
    mode.add_argument("--verify-hourly",action="store_true")
    args=parser.parse_args()
    if args.hourly:
        intake.serve(name="course858-hourly",cron=HOURLY)
    elif args.verify_hourly:verify_hourly()
    else:
        print(intake())
