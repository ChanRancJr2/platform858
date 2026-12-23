import os
from uuid import uuid4

from pydantic import ValidationError
import pytest

from academy import protocols
from academy.db import row
from academy.settings import Settings


def test_tool_schema_is_bidirectional():
    with pytest.raises(ValidationError):
        protocols.PriceInput.model_validate(dict(cohort="2027",other=True))
    with pytest.raises(ValidationError):
        protocols.Response(call_id=uuid4().hex,tool="read_errors",
                           rows=[{"topic":"signal","mistake":"missing","total":0}]).checked()
    with pytest.raises(ValidationError):
        protocols.ErrorInput(limit=1000)
    with pytest.raises(ValidationError):
        protocols.QueryInput(question="a"*201)


@pytest.fixture()
def runtime():
    if os.getenv("ACADEMY_TEST_DB")!="disposable":pytest.skip("requires an isolated database")
    from academy.evaluations.lab import database
    cfg=Settings.read()
    with database(cfg,str(uuid4())) as engine:
        yield engine,cfg


def test_lost_frame_recovers_same_result_without_reinvocation(runtime,monkeypatch):
    engine,cfg=runtime
    uid=uuid4().hex
    sent=[]
    direct=protocols.mcp_request

    async def lost(*args,**kwargs):
        sent.append(await direct(*args,**kwargs))
        raise TimeoutError("lost response for test")

    monkeypatch.setattr(protocols,"mcp_request",lost)
    args=engine,cfg,"demo","admissions","lookup_price",{"cohort":2027}
    with pytest.raises(TimeoutError):protocols.mcp(*args,call_id=uid)
    with engine.connect() as c:
        result=protocols.tool_receipt(c,"demo","admissions",uid)
        assert not protocols.tool_receipt(c,"advisor","admissions",uid)
        assert not protocols.tool_receipt(c,"demo","content",uid)
        assert result["answer"]==sent[0] and result["count"]==3 and result["status"]=="completed"
        assert result["answer"]["rows"][0]["price_cents"]==98000
        assert result["duration_ms"]>=0
    assert protocols.mcp(*args,call_id=uid)==sent[0]
    assert len(sent)==1
    with pytest.raises(ValueError,match="请求"):
        protocols.mcp(*args[:-1],{"cohort":2026},call_id=uid)


def test_unknown_outcome_requires_query_instead_of_retry(runtime,monkeypatch):
    engine,cfg=runtime
    uid=uuid4().hex
    async def lost(*args,**kwargs):
        raise TimeoutError("interrupted before durable response")
    monkeypatch.setattr(protocols,"mcp_request",lost)
    args=engine,cfg,"demo","platform","read_errors",{}
    with pytest.raises(TimeoutError):protocols.mcp(*args,call_id=uid)
    with pytest.raises(RuntimeError,match="原调用号"):protocols.mcp(*args,call_id=uid)
    with engine.connect() as c:
        assert protocols.tool_receipt(c,"demo","platform",uid)["status"]=="unknown"
        assert row(c,"SELECT count(*) n FROM audit WHERE action='tool.begin'")["n"]==1
