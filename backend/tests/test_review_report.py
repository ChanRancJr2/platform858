import json

import pytest

from app.cloud_contracts import CHAT, EMBED
from app.platform_run import CASES, encode
from app.vector_search import digest
from tests.review_report import build, read_live


def test_report(tmp_path):
    folder = tmp_path / "report"
    build(folder)
    assert len(list(folder.iterdir())) == 17
    assert len(json.loads((folder / "observations.json").read_text("utf8"))) == 16
    page = (folder / "index.html").read_text("utf8")
    assert "未读取云端记录" in page and page.count("<summary>") == 5
    with pytest.raises(FileExistsError):
        build(folder)


@pytest.mark.parametrize("fault", ["unknown", "missing", "duplicate", "input", "mismatch"])
def test_partial_or_wrong_receipts(tmp_path, fault):
    for case, spec in CASES.items():
        row = dict(case=case, refs=spec.required, read=[404, 200, 404],
                   ranks={"fused": list(spec.required)}, action=case+CHAT)
        (tmp_path / f"{case}.json").write_text(json.dumps(row), "utf8")
        for model in (EMBED, CHAT):
            start = dict(case=case, action=case+model, status="unknown",
                         model=model, input=digest(encode(case, model)[1].decode()))
            end = dict(start, status="verified", http=200, request_id=case+model, tokens=35, ms=1)
            path = tmp_path / f"{case}-{model}.jsonl"
            path.write_text(json.dumps(start)+"\n"+json.dumps(end), "utf8")
    assert len(read_live(tmp_path)) == 6
    match fault:
        case "unknown":
            end["status"] = "unknown"
        case "duplicate":
            end["request_id"] = "K03"+CHAT
        case "input":
            start["input"] = end["input"] = "other"
        case "mismatch":
            start["action"] = end["action"] = "new"
    path.write_text(json.dumps(start)+"\n"+(json.dumps(end) if fault != "missing" else ""), "utf8")
    with pytest.raises(ValueError):
        read_live(tmp_path)
