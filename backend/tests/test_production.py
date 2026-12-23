import os
from uuid import uuid4
import pytest
from sqlalchemy import text

from academy import content,jobs
from academy.evaluations.lab import database
from academy.fixtures import put_source,COURSE
from academy.settings import Settings


@pytest.mark.parametrize("passage",["测试讲义。","资料说明，供内部演示。请按章节复习。","甲"*2200])
def test_local_storyboard(passage):
    brief=dict(fact=passage,headline="讲义回顾",audience="备考学员",aim="查看学习计划",page="第 2 页")
    for channel in content.CHANNELS:
        draft=content.local_draft(channel,brief)
        content.proofread(draft)
        assert len(draft["cards"])==3
        if channel=="wechat":assert passage[:4] in draft["body"]


@pytest.mark.skipif(os.environ.get("ACADEMY_TEST_DB")!="disposable",reason="requires local Compose")
def test_imported_brief_is_scoped_and_idempotent():
    with database(Settings.read(),uuid4().hex) as engine,engine.begin() as c:
        name,body,location,*_=COURSE["sample"]
        sid=put_source(c,"test-import","sample","note",name,body,location,attributes={"imported":True})
        brief=dict(source_id=str(sid),mode="slides",topic="sample")
        with pytest.raises(jobs.Conflict,match="索引"):
            content.create(c,"demo",brief,"a")
        c.execute(text("UPDATE chunk SET embedding=array_fill(0::real, ARRAY[512])::public.vector WHERE source_id=:id"),{"id":sid})
        for update,err in [({"topic":"shift"},"索引"),({"mode":"recording"},"录播")]:
            with pytest.raises(jobs.Conflict,match=err):
                content.create(c,"demo",{**brief,**update},"a")
        old=content.create(c,"demo",brief,"a")
        assert content.create(c,"demo",brief,"a")==old
        with pytest.raises(jobs.Conflict,match="变化"):
            content.create(c,"demo",{**brief,"headline":"另一个标题"},"a")
