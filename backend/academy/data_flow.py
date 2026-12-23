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


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--hourly",action="store_true")
    args=parser.parse_args()
    if args.hourly:
        intake.serve(name="course858-hourly",cron="0 * * * *")
    else:
        print(intake())
