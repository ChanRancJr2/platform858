"""MCP tools and A2A message/send, hosted in process with no public network bindings."""
from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from uuid import uuid4

from pydantic import BaseModel,Field,ConfigDict
from sqlalchemy import text
from psycopg.types.json import Jsonb

from .db import rows,audit
from .fixtures import offers,YEAR,DAY,fingerprint
from .search import retrieve


class Response(BaseModel):
    model_config=ConfigDict(extra="forbid")
    call_id:str
    rows:list[dict]
    tool:str


def server(engine,settings,actor,module):
    from mcp.server.fastmcp import FastMCP
    service=FastMCP("858-course-readonly",log_level="ERROR")

    def result(name,data):
        trace=uuid4().hex
        with engine.begin() as c:
            audit(c,actor,module,"mcp."+name,trace,count=len(data))
        return Response(call_id=trace,rows=json.loads(json.dumps(data,default=str)),tool=name)

    @service.tool()
    def lookup_price(cohort:int=YEAR)->Response:
        """查询合成课程在本次招生期的有效价格、服务、批改频次与回放期。"""
        if module not in {"admissions","platform"}: raise PermissionError("用途不匹配")
        with engine.connect() as c: data=offers(c,cohort)
        return result("lookup_price",data)

    @service.tool()
    def search_handouts(question:str,cohort:int=YEAR)->Response:
        """检索当前应用有权使用的讲义页和录播时间码。"""
        if not 1<=len(question)<=200: raise ValueError("问题长度")
        data=retrieve(engine,settings,question,module,cohort)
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


async def mcp_request(engine,settings,actor,module,name,arguments):
    from mcp.shared.memory import create_connected_server_and_client_session
    srv=server(engine,settings,actor,module)
    async with create_connected_server_and_client_session(srv,read_timeout_seconds=timedelta(seconds=200)) as session:
        tools=await session.list_tools()
        if name not in [t.name for t in tools.tools]: raise ValueError("未知工具")
        response=await session.call_tool(name,arguments)
        if response.isError:
            raise RuntimeError("MCP tool rejected")
        packet=response.structuredContent or json.loads(response.content[0].text)
        answer=Response.model_validate(packet)
        if answer.tool!=name: raise ValueError("工具返回不符")
        return answer.model_dump()


def mcp(engine,settings,actor,module,name,arguments):
    return asyncio.run(mcp_request(engine,settings,actor,module,name,arguments))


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
