from concurrent.futures import ThreadPoolExecutor

import pytest

from academy.gateway import *


def test_limits_never_exceed_approved_amount(tmp_path):
    path=tmp_path/"fees.sqlite"
    for model,limit in LIMITS.items():
        packet={"model":model,"max_tokens":limit.output}
        for i in range(limit.count):
            reserve(path,str(uuid4()),model,packet)
        with pytest.raises(Blocked,match="batch_budget"):
            reserve(path,str(uuid4()),model,packet)
    assert sum(r["reserved_micro_yuan"] for r in report_budget(path)) <= TOTAL


def test_unknown_no_repeat_and_privacy(tmp_path):
    path=tmp_path/"fees.sqlite"
    packet={"model":QWEN,"max_tokens":128}
    reserve(path,"a",QWEN,packet)
    settle(path,"a","unknown",None)
    with pytest.raises(Blocked,match="duplicate_call"):
        reserve(path,"a",QWEN,packet)
    for invalid in ({"messages":"x"*9000},{"messages":"fake@example.com"},{"max_tokens":1800}):
        with pytest.raises(Blocked):
            reserve(path,"x",QWEN,packet|invalid)
    assert report_budget(path)[0]["state"]=="unknown"


def test_receipt_requires_complete_stream():
    lines=['data: {"choices":[{"delta":{"content":"课程"},"finish_reason":"stop"}]}',
           'data: {"choices":[],"usage":{"prompt_tokens":60,"completion_tokens":2}}']
    with pytest.raises(Blocked): parse_stream(lines)
    assert parse_stream(lines+["data: [DONE]"])["text"]=="课程"


def test_fail_closed(monkeypatch):
    monkeypatch.delenv("ACADEMY_CLOUD_BATCH",raising=False)
    with pytest.raises(Blocked,match="cloud_disabled"):
        call(None,module="tutor",task="manual",operation="test",messages=[])
