"""MCP tools and A2A message/send, hosted in process with no public network bindings."""
from __future__ import annotations

import asyncio
import json
from time import perf_counter
from typing import Literal
from datetime import timedelta
from uuid import uuid4

from pydantic import BaseModel,Field,ConfigDict
from sqlalchemy import text
from psycopg.types.json import Jsonb

from .db import row,rows,audit
from .fixtures import offers,YEAR,DAY,fingerprint
from .search import retrieve


class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)


class PriceInput(Strict):
    cohort:int=Field(default=YEAR,ge=2000,le=2100)


class QueryInput(PriceInput):
    question:str=Field(min_length=1,max_length=200)
    codes:list[str]|None=Field(default=None,min_length=1,max_length=12)


class ErrorInput(Strict):
    limit:int=Field(default=5,ge=1,le=20)


class PriceRow(Strict):
    code:str
    name:str
    cohort:int
    price_cents:int=Field(ge=0)
    price:int=Field(ge=0)
    replay_days:int=Field(ge=0)
    reviews:int=Field(ge=0)
    support:str
    plan:str
    start_on:str
    end_on:str


class CitationRow(Strict):
    id:str
    code:str
    title:str
    topic:str
    kind:str
    location:str
    revision:int=Field(gt=0)
    text:str
    passage:str
    score:float=Field(allow_inf_nan=False)


class ErrorRow(Strict):
    topic:str
    mistake:str
    total:int=Field(gt=0)


INPUTS={"lookup_price":PriceInput,"search_handouts":QueryInput,"read_errors":ErrorInput}
RESULTS={"lookup_price":PriceRow,"search_handouts":CitationRow,"read_errors":ErrorRow}


class Response(Strict):
    call_id:str=Field(pattern=r"^[0-9a-f]{32}$")
    rows:list[dict]
    tool:Literal["lookup_price","search_handouts","read_errors"]

    def checked(self):
        for item in self.rows:
            RESULTS[self.tool].model_validate(item)
            if self.tool=="lookup_price" and item["price"]*100!=item["price_cents"]:
                raise ValueError("报价单位不一致")
        return self.model_dump()


def server(engine,settings,actor,module,call_id,digest):
    from mcp.server.fastmcp import FastMCP
    service=FastMCP("858-course-readonly",log_level="ERROR")

    def result(name,data):
        answer=Response(call_id=call_id,rows=json.loads(json.dumps(data,default=str)),tool=name)
        # Commit at the tool boundary before returning an MCP frame. A client can lose the frame.
        checked=answer.checked()
        with engine.begin() as c:
            c.execute(text("""INSERT INTO checkpoint(module,scope,node,revision,dependencies,output)
                VALUES(:m,:s,:n,1,:d,:v)"""),dict(m=module,s="mcp/"+call_id,n=name,d=digest,v=Jsonb(checked)))
        return answer

    @service.tool()
    def lookup_price(cohort:int=YEAR)->Response:
        """查询合成课程在本次招生期的有效价格、服务、批改频次与回放期。"""
        if module not in {"admissions","platform"}: raise PermissionError("用途不匹配")
        with engine.connect() as c: data=offers(c,cohort)
        return result("lookup_price",data)

    @service.tool()
    def search_handouts(question:str,cohort:int=YEAR,codes:list[str]|None=None)->Response:
        """检索当前应用有权使用的讲义页和录播时间码。"""
        query=QueryInput(question=question,cohort=cohort,codes=codes)
        data=retrieve(engine,settings,query.question,module,query.cohort,codes=set(codes) if codes else None)
        return result("search_handouts",data["hits"])

    @service.tool()
    def read_errors(limit:int=5)->Response:
        """按知识点聚合经确认的错因，不返回学员身份或答卷。"""
        if module not in {"content","platform","tutor","assessment"}: raise PermissionError("用途不匹配")
        if not 1<=limit<=20: raise ValueError("条数")
        with engine.connect() as c:
            data=rows(c,"""SELECT q.topic,p.mistake,count(*) AS total FROM practice p
               JOIN question q ON q.id=p.question_id JOIN grade g ON g.submission_id=p.submission_id AND g.version=p.version
               WHERE g.final AND p.state<>'superseded' GROUP BY q.topic,p.mistake
               ORDER BY total DESC,q.topic LIMIT :limit""",limit=limit)
        return result("read_errors",data)
    return service


async def mcp_request(engine,settings,actor,module,name,arguments,call_id):
    from mcp.shared.memory import create_connected_server_and_client_session
    srv=server(engine,settings,actor,module,call_id,fingerprint([actor,module,name,arguments]))
    async with create_connected_server_and_client_session(srv,read_timeout_seconds=timedelta(seconds=200)) as session:
        tools=await session.list_tools()
        if name not in [t.name for t in tools.tools]: raise ValueError("未知工具")
        response=await session.call_tool(name,arguments)
        if response.isError:
            raise RuntimeError("MCP tool rejected")
        packet=response.structuredContent or json.loads(response.content[0].text)
        answer=Response.model_validate(packet)
        if answer.tool!=name or answer.call_id!=call_id:raise ValueError("工具返回不符")
        return answer.checked()


def tool_receipt(c,actor,module,call_id):
    """Poll by the caller's original ID. A pending request never triggers another invocation."""
    meta=row(c,"""SELECT at,trace,detail FROM audit WHERE entity=:uid AND actor=:a AND module=:m
        AND action IN ('tool.begin','tool.end') ORDER BY seq DESC LIMIT 1""",uid=call_id,a=actor,m=module)
    if not meta:return None
    info=meta["detail"]
    done=row(c,"""SELECT output FROM checkpoint WHERE module=:m AND scope=:s AND node=:n
                AND dependencies=:d AND revision=1""",m=module,s="mcp/"+call_id,n=info["name"],d=info["digest"])
    if not done and info["status"]=="completed":return {**info,"status":"unknown"}
    if done:
        answer=Response.model_validate(done["output"]).checked()
        if info.get("result_digest") and info["result_digest"]!=fingerprint(answer):raise ValueError("回执完整性异常")
        if info["name"]=="search_handouts" and answer["rows"]:
            ids=[x["id"] for x in answer["rows"]]
            n=row(c,"""SELECT count(*) AS n FROM source WHERE id=ANY(CAST(:ids AS uuid[]))
                AND active AND :m=ANY(permitted)""",m=module,ids=ids)
            if n["n"]!=len(set(ids)):return {**info,"status":"outdated"}
        if info["name"]=="lookup_price":
            current=offers(c,info["arguments"]["cohort"])
            if fingerprint(current)!=fingerprint(answer["rows"]):return {**info,"status":"outdated"}
        info={**info,"answer":answer,"status":"completed","count":len(answer["rows"]),"result_digest":fingerprint(answer)}
    return dict(info,call_id=call_id,at=meta["at"],trace=meta["trace"],module=module)


def mcp(engine,settings,actor,module,name,arguments,*,call_id=None):
    from langchain_core.tools import StructuredTool
    if name not in INPUTS:raise ValueError("未知工具")
    params=INPUTS[name].model_validate(arguments).model_dump()
    call_id=call_id or uuid4().hex
    if len(call_id)!=32 or any(ch not in "0123456789abcdef" for ch in call_id):raise ValueError("调用号")
    digest=fingerprint([actor,module,name,params])
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:uid,858))"),dict(uid=call_id))
        if row(c,"SELECT 1 AS used FROM audit WHERE action='tool.begin' AND entity=:uid LIMIT 1",uid=call_id):
            previous=tool_receipt(c,actor,module,call_id)
            if not previous or previous["digest"]!=digest:raise ValueError("工具调用号与请求不一致")
            if previous["status"]!="completed":raise RuntimeError("按原调用号查询工具状态")
            return previous["answer"]
        audit(c,actor,module,"tool.begin",call_id,name=name,arguments=params,digest=digest,status="pending")

    def invoke(**values):
        return asyncio.run(mcp_request(engine,settings,actor,module,name,values,call_id))
    tool=StructuredTool.from_function(func=invoke,name=name,description="858 只读工具 "+name,args_schema=INPUTS[name])
    start=perf_counter()
    result=None
    status="failed"
    try:
        packet=tool.invoke(params)
        result=Response.model_validate(packet).checked()
        status="completed"
        return result
    except TimeoutError:
        status="unknown"
        raise
    finally:
        elapsed=round((perf_counter()-start)*1000)
        with engine.begin() as c:
            if not result:
                saved=row(c,"""SELECT output FROM checkpoint WHERE module=:m AND scope=:s AND node=:n
                    AND dependencies=:d AND revision=1""",m=module,s="mcp/"+call_id,n=name,d=digest)
                if saved:
                    result=saved["output"]
                    status="completed"
            audit(c,actor,module,"tool.end",call_id,name=name,arguments=params,digest=digest,status=status,
                  duration_ms=elapsed,count=len(result["rows"]) if result else 0,
                  result_digest=fingerprint(result) if result else None)


async def delegate(channel,brief,write):
    """Perform an A2A JSON-RPC request over ASGI transport; no external publication."""
    import httpx
    from a2a.server.agent_execution import AgentExecutor
    from a2a.server.apps import A2AStarletteApplication
    from a2a.server.request_handlers import DefaultRequestHandler
    from a2a.server.tasks import InMemoryTaskStore
    from a2a.types import (AgentCard,AgentCapabilities,AgentSkill,Message,MessageSendParams,
                           Part,Role,SendMessageRequest,TextPart,SendMessageSuccessResponse)
    from a2a.utils import new_agent_text_message

    class ChannelWriter(AgentExecutor):
        async def execute(self,context,event_queue):
            payload=json.loads(context.get_user_input())
            if payload["channel"]!=channel:
                raise ValueError("错发制作任务")
            article=await asyncio.to_thread(write,channel,payload["brief"])
            message=new_agent_text_message(json.dumps(article,ensure_ascii=False),
                                           context_id=context.context_id,task_id=context.task_id)
            await event_queue.enqueue_event(message)

        async def cancel(self,context,event_queue):
            raise RuntimeError("cancel at the project boundary")

    agent_card=AgentCard(name="858 "+channel,url="http://agent.local/",description="单渠道制作",
            version="1.0",capabilities=AgentCapabilities(),default_input_modes=["text/plain"],
            default_output_modes=["text/plain"],skills=[AgentSkill(id=channel,name=channel,
                    description="根据获准的资料和指定受众撰稿",tags=["858","course"])])
    handler=DefaultRequestHandler(agent_executor=ChannelWriter(),task_store=InMemoryTaskStore())
    asgi=A2AStarletteApplication(agent_card=agent_card,http_handler=handler).build()
    mid=uuid4().hex
    req=SendMessageRequest(id=mid,params=MessageSendParams(message=Message(
        message_id=mid,role=Role.user,parts=[Part(root=TextPart(
        text=json.dumps(dict(channel=channel,brief=brief),ensure_ascii=False)))])))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi),base_url="http://agent.local") as client:
        response=await client.post("/",json=req.model_dump(by_alias=True,mode="json",exclude_none=True))
        response.raise_for_status()
        rpc=SendMessageSuccessResponse.model_validate(response.json())
    if rpc.id!=mid or not isinstance(rpc.result,Message):
        raise ValueError("A2A 响应不符")
    data=json.loads(rpc.result.parts[0].root.text)
    return dict(data,channel=channel,message_id=mid,reply_id=rpc.result.message_id)


async def parallel(channels,brief,write):
    tasks=[delegate(channel,brief,write) for channel in channels]
    return dict(zip(channels,await asyncio.gather(*tasks,return_exceptions=True),strict=True))
