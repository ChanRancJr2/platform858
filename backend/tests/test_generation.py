"""GEN-SIM 1.0, synthetic only, no model installation required."""
from dataclasses import replace

import pytest

from app.generation import Input, prompt, validate
from app.retrieval import Insufficient


CASE = Input("答疑", "XHS", ("限本期基础班", "含两节答疑"))


def test_factual_order_and_bounded_prompt():
    data = prompt(CASE)
    assert len(data) <= 1200
    assert validate(CASE, '{"facts":["限本期基础班","含两节答疑"],"citations":[1,2]}') == "限本期基础班，含两节答疑"
    for invalid in ("", "问"*600, "<|im_end|>", "x\x00", "甲\n/exit"):
        with pytest.raises(Insufficient):
            prompt(replace(CASE, query=invalid))


@pytest.mark.parametrize("bad", [
    '{"facts":["含两节答疑"],"citations":[2]}',
    '{"facts":["限本期基础班","含两节答疑，保证提分"],"citations":[1,2]}',
    '{"facts":["限本期基础班","含两节答疑"],"citations":[2,1]}',
    '{"facts":["限本期基础班","含两节答疑"],"citations":[true,2]}',
    '{"facts":["限本期基础班","含两节答疑"],"citations":[1,3]}',
    '{"facts":["限本期基础班","含两节答疑"],"citations":[1,2],"publish":true}',
    '{"facts":["错"],"facts":["限本期基础班","含两节答疑"],"citations":[1,2]}',
    '{"text":"限本期基础班含两节答疑","citations":[1,2]}',
    '{"facts":["限本期基础班含两节答疑"],"citations":[1,2]}',
    '{"facts":["宽2和3，完全重叠平顶[2,3]","1","2"],"citations":[1,2]}',
    '{"text":"一半', '<think>内容</think>{}', '[]', '{}{}',
])
def test_deny_unsupported_output(bad):
    with pytest.raises(Insufficient):
        validate(CASE, bad)


def test_schema_locks_only_shape_and_leaves_evidence_checks_independent():
    from app.generation import response_schema

    for facts in (("甲",), CASE.facts, ("甲", "乙", "丙", "丁", "戊")):
        data = replace(CASE, facts=facts)
        schema = response_schema(prompt(data))
        for field in ("facts", "citations"):
            definition = schema["properties"][field]
            assert definition["minItems"] == definition["maxItems"] == len(facts)
            assert not {"enum", "const"} & definition["items"].keys()
    math = Input("宽2和3平顶", "DY", ("宽2和3，完全重叠平顶[2,3]",))
    with pytest.raises(Insufficient):
        validate(math, '{"facts":["宽2和3，完全重叠平顶[2,3]","1","2"],"citations":[1,2]}')


def test_memory_guard_and_package_rejection(monkeypatch):
    from app import local_process as child

    monkeypatch.setattr(child, "available_memory", lambda: 4*1024**3 - 1)
    with pytest.raises(child.ProcessFault, match="memory_low"):
        child.ensure_memory()
    monkeypatch.setattr(child, "available_memory", lambda: 4*1024**3)
    child.ensure_memory()
    with pytest.raises(child.ProcessFault, match="digest"):
        child._verify(child.Path(__file__), "0"*64)
