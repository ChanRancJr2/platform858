import asyncio
import os
from uuid import uuid4
import pytest
from sqlalchemy import text

from academy import protocols, jobs
from academy.settings import Settings
from academy.db import connect,rows
from academy.fixtures import seed

db=pytest.mark.skipif(os.getenv("ACADEMY_TEST_DB")!="disposable",reason="requires local docker stack")


def test_delegation():
    def draft(key,packet):
        return {"title":packet["topic"]+key}
    result=asyncio.run(protocols.parallel(["wechat","zhihu"],{"topic":"采样"},draft))
    for channel,answer in result.items():
        if isinstance(answer,Exception): raise answer
        assert answer["title"]=="采样"+channel and answer["message_id"]!=answer["reply_id"]


@db
def test_mcp_price_and_errors():
    settings=Settings.read()
    engine=connect(settings)
    with engine.begin() as c:seed(c)
    answer=protocols.mcp(engine,settings,"demo","platform","lookup_price",{"cohort":2027})
    assert [item["price"] for item in answer["rows"]]==[980,1680,2680]
    assert protocols.mcp(engine,settings,"demo","platform","read_errors",{"limit":2})["tool"]=="read_errors"
    engine.dispose()


@db
def test_takeover_and_idempotency():
    engine=connect(Settings.read())
    key=uuid4().hex
    with engine.connect() as c:
        trans=c.begin()
        seed(c)
        uid=jobs.submit(c,"demo","platform","test",key,{"x":1})
        assert jobs.submit(c,"demo","platform","test",key,{"x":1})==uid
        with pytest.raises(jobs.Conflict):
            jobs.submit(c,"demo","platform","test",key,{"x":2})
        old=jobs.claim(c,"batch",uid)
        assert not jobs.claim(c,"batch",uid)
        c.execute(text("UPDATE job SET lease_until=now()-interval '1 second' WHERE id=:id"),{"id":uid})
        fresh=jobs.claim(c,"batch",uid)
        assert fresh["attempt"]==2
        with pytest.raises(jobs.LostLease): jobs.finish(c,old,"succeeded")
        jobs.finish(c,fresh,"succeeded",{"ok":True})
        assert not jobs.claim(c,"batch",uid)
        trans.rollback()
    engine.dispose()
