"""Provider-free D118 release rehearsal. Each row is a different logical action."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from app import media_batch
from app import scoped_batch as batch


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "LEDGER", tmp_path / "ledger")
    monkeypatch.setattr(batch, "SOURCE", tmp_path / "in")
    batch.SOURCE.mkdir()
    for name in batch.FILES:
        content = name.encode()
        (batch.SOURCE / name).write_bytes(content)
        monkeypatch.setitem(batch.FILES, name, batch.fingerprint(content))
    calls = []
    monkeypatch.setattr(media_batch.cloud_vault, "load", lambda: pytest.fail("credential access"))

    def fake(path, body, row):
        req = json.loads(body)
        calls.append(row["name"])
        row.update(http=200)
        output = {
            "market": "先看两个矩形是否等宽，再猜平顶。暂停画一遍吧！",
            "tutor": "平顶区间[2,5]，最高值2。短矩形完全被长矩形覆盖。〔练习甲〕",
            "condition": "2,2,2",
            "comparison": "1,3,1,3",
            "restore": "[3,4],3",
            "reprise": batch.LINES[0],
            "first": "".join(batch.LINES),
            "second": "".join(batch.LINES),
        }[row["name"]]
        assert "/chat/completions" in path
        assert req["stream"] is False and "tools" not in req
        assert len(req["messages"]) == 1
        return json.dumps(
            {
                "id": "sample" + str(len(calls)),
                "model": row["model"],
                "usage": {"total_tokens": 14, "prompt_tokens": 10, "completion_tokens": 4},
                "choices": [{"message": {"role": "assistant", "content": output}, "finish_reason": "stop"}],
            }
        ).encode()

    monkeypatch.setattr(media_batch, "post", fake)
    return calls


def test_each_action_at_most_once(local, monkeypatch):
    with pytest.raises(PermissionError):
        batch.once("market")
    with pytest.raises(ValueError):
        batch.once("arbitrary", confirmed=True)
    with pytest.raises(ValueError):
        batch.once("comparison", confirmed=True)
    for name in batch.ORDER:
        if name == "restore":
            with pytest.raises(ValueError):
                batch.once(name, confirmed=True)
            monkeypatch.setattr(batch, "after_restore", lambda: True)
        assert batch.once(name, confirmed=True)["status"] == "verified"
        with pytest.raises(FileExistsError):
            batch.once(name, confirmed=True)
    rows = batch.history()
    assert len(rows) == len(local) == 8 and local == list(batch.ORDER)
    assert sum(row["seconds"] for row in rows) == 30
    assert sum(row["model"] == "qwen4-max" for row in rows) == 5
    assert all(row["cost"] is None for row in rows)
    target = batch.LEDGER / "market.jsonl"
    target.write_text(target.read_text().replace("sample1", "sample2"))
    with pytest.raises(ValueError):
        batch.history()


def test_missing_usage_or_content_never_replays(local, monkeypatch):
    post = media_batch.post

    def changed(*args):
        obj = json.loads(post(*args))
        obj.pop("usage")
        return json.dumps(obj).encode()

    monkeypatch.setattr(media_batch, "post", changed)
    row = batch.once("market", confirmed=True)
    assert row["status"] == "review" and row["request_id"] == "sample1" and row["usage"] is None
    with pytest.raises(ValueError):
        batch.once("tutor", confirmed=True)
    assert local == ["market"]


def test_concurrent_unknown_is_a_fence(local, monkeypatch):
    def timeout(*_):
        local.append("timeout")
        raise TimeoutError()

    monkeypatch.setattr(media_batch, "post", timeout)

    def attempt(_):
        try:
            return batch.once("market", confirmed=True)["status"]
        except FileExistsError:
            return "busy"

    with ThreadPoolExecutor(3) as pool:
        assert sorted(pool.map(attempt, range(3))) == ["busy", "busy", "unknown"]
    assert len(local) == 1
    with pytest.raises(ValueError):
        batch.once("tutor", confirmed=True)


def test_modified_media_denied_before_any_egress(local):
    (batch.SOURCE / "first.wav").write_bytes(b"changed")
    with pytest.raises(ValueError):
        batch.once("market", confirmed=True)
    assert not local


def test_bad_facts_retained_with_usage(local, monkeypatch):
    post = media_batch.post

    def wrong(*args):
        obj = json.loads(post(*args))
        obj["choices"][0]["message"]["content"] = "保证上岸"
        return json.dumps(obj).encode()

    monkeypatch.setattr(media_batch, "post", wrong)
    row = batch.once("market", confirmed=True)
    assert row["status"] == "rejected" and row["usage"]["total_tokens"] == 14
    assert row["observation"] == "保证上岸"
    with pytest.raises(ValueError):
        batch.once("tutor", confirmed=True)
    assert len(local) == 1


@pytest.mark.parametrize(
    "name,result",
    [
        ("condition", "2,3,2"),
        ("comparison", "1,3,2,3"),
        ("restore", "[3,4],4"),
        ("tutor", "平顶区间[2,5]，最高值3。短矩形被覆盖。〔练习甲〕"),
        ("second", "".join(batch.LINES).replace("仅作", "仅做")),
    ],
)
def test_unsafe_outputs_block(name, result):
    assert not batch.check(name, result)


def test_tutor_needs_interval_value_full_overlap_and_citation():
    text = "平顶区间[2,5]，最高值2。此时长矩形完全覆盖短矩形。〔练习甲〕"
    assert batch.check("tutor", text)
    for phrase in ("最高值2", "完全", "覆盖", "短矩形", "〔练习甲〕"):
        assert not batch.check("tutor", text.replace(phrase, ""))


def test_review_is_separate_and_cannot_cover_missing_usage(local, monkeypatch):
    batch.once("market", confirmed=True)
    post = media_batch.post

    def sample(*args):
        obj = json.loads(post(*args))
        if args[2]["name"] == "tutor":
            obj["choices"][0]["message"]["content"] = (
                "平顶区间[2,5]，最高值2。短矩形宽2在平移量t∈[2,5]时其支撑[t-2,t]"
                "完全落入长矩形支撑[0,5]内，故交集长度恒为2达到最大〔练习甲〕"
            )
        elif args[2]["name"] == "condition":
            obj["choices"][0]["message"]["content"] = "2,2,3"
        else:
            obj.pop("usage")
        return json.dumps(obj).encode()

    monkeypatch.setattr(media_batch, "post", sample)
    batch.once("tutor", confirmed=True)
    before = (batch.LEDGER / "tutor.jsonl").read_bytes()
    with pytest.raises(ValueError):
        batch.once("condition", confirmed=True)
    assert batch.hold_latest(confirmed=True) == "equivalent-closed-interval"
    assert (batch.LEDGER / "tutor.jsonl").read_bytes() == before
    assert batch.once("condition", confirmed=True)["status"] == "rejected"
    assert batch.hold_latest(confirmed=True) == "isolate"
    assert batch.once("comparison", confirmed=True)["status"] == "review"
    with pytest.raises(ValueError):
        batch.hold_latest(confirmed=True)
    with pytest.raises(ValueError):
        batch.once("reprise", confirmed=True)
    assert local == list(batch.ORDER[:4])
