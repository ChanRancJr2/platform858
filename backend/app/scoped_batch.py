"""One non-repeatable set of synthetic, opt-in Beijing calls. No network access on import."""

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from unicodedata import normalize
from uuid import uuid4

from . import media_batch
from .cloud_probe import _record
from .media_batch import LINES, data_uri, fingerprint
from .platform_run import unique
from .pulse_proof import verify_overlap

LOCAL = Path(__file__).resolve().parents[2] / ".local"
SOURCE = LOCAL / "review-windows-v1"
LEDGER = LOCAL / "beijing-course-once-v1"
DR = LOCAL / "p09-recovery" / "verified.json"
ORDER = ("market", "tutor", "condition", "comparison", "reprise", "first", "second", "restore")
PATH = "/compatible-mode/v1/chat/completions"
FILES = {
    "condition.png": "8d6cf5062d8475c42950b1206432eefebba6aa2540935f2331555b5e8a2c43f3",
    "comparison.png": "ac74b6b60fc3a19559baf684cf8c471e1b96f205aadad2b6ed749402d354a966",
    "first.wav": "38527378c75ef5813162f9eb3e44460505508deab3aba1c331ab81c5c794371d",
    "reprise.wav": "a0733bf58d34321ba2993330117377d85e5c7e26ce7d7f0a0a5c1c4572be8439",
    "second.wav": "76d3cee465d811e9495281b9b08311a10e9f6511681cb1720d8dc67854d112bb",
}
SECONDS = {"first": 12, "reprise": 6, "second": 12}
PROMPTS = {
    "market": (
        "仅按合成练习写一句用于竖屏视频的中文互动文案。事实：从零开始的单位高度连续矩形，"
        "两块等宽时卷积为三角形，宽度不同时有平顶。须含“等宽”“平顶”和“暂停”三个词，"
        "让考生暂停画图。限60字，只输出文案，不含真实经历、成绩、课程承诺、话题标签或链接。"
    ),
    "tutor": (
        "这是合成练习，非考试。仅据〔练习甲〕解题：两个高度为1、从0开始的连续矩形宽2和5，"
        "卷积等于翻转平移后区间交集的长度。短矩形完全被覆盖时达到最大。求平顶闭区间和最高值。"
        "请独立计算。仅输出一行：平顶区间[a,b]，最高值c。再用一句话说明短矩形完全被覆盖的原因，"
        "结尾标注〔练习甲〕，数字用阿拉伯数字。"
    ),
    "condition": "从图片左侧读出两个矩形的宽度，接着读出右图标注的峰值时刻。只给依次排列的三个阿拉伯整数，用英文逗号分隔，不解释。",
    "comparison": "读图片左上明确给出的两个矩形宽度和右图标明的平顶区间左右端点。依次只给四个阿拉伯整数，用英文逗号分隔，不带括号。",
    "restore": (
        "合成灾后独立算例。两个从零开始、单位高度的连续矩形，宽为3和4。卷积等于交叠长度。"
        "求平顶区间、最高值。只输出[a,b],c，字母用阿拉伯整数替代，无其他内容。"
    ),
}
PROFILE = "synthetic-course-v1"
VISION = "qwen4-max"
ASR = "qwen3-asr-flash"


def sources():
    result = {}
    if SOURCE.is_symlink() or SOURCE.is_junction():
        raise ValueError("source")
    for key, checksum in FILES.items():
        path = SOURCE / key
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 500000:
            raise ValueError("source")
        raw = path.read_bytes()
        if fingerprint(raw) != checksum:
            raise ValueError("source")
        result[key] = raw
    return result


def payload(name, files):
    if name not in ORDER:
        raise ValueError("unknown action")
    if name in SECONDS:
        config = {"model": ASR, "asr_options": {"language": "zh", "enable_itn": False}}
        content = [
            {"type": "input_audio", "input_audio": {"data": data_uri("audio/wav", files[name + ".wav"])}}
        ]
    else:
        config = {"model": VISION, "enable_thinking": False, "max_tokens": 512, "enable_search": False}
        content = [{"type": "text", "text": PROMPTS[name]}]
        if name + ".png" in files:
            content.insert(
                0, {"type": "image_url", "image_url": {"url": data_uri("image/png", files[name + ".png"])}}
            )
    request = dict(config, stream=False, messages=[{"role": "user", "content": content}])
    return json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def preflight():
    files = sources()
    return {name: payload(name, files) for name in ORDER}


def after_restore():
    if not DR.is_file() or DR.is_symlink():
        return False
    gate = json.loads(DR.read_text("utf8"), object_pairs_hook=unique)
    return (
        gate.get("status") == "reconciled"
        and gate.get("permissions_rechecked") is True
        and gate.get("no_duplicate_dispatch") is True
        and gate.get("core_ready") is True
        and gate.get("media_verified") is True
        and gate.get("pending_unknowns_blocked") is True
        and bool(re.fullmatch("[0-9a-f]{64}", gate.get("backup_digest", "")))
    )


def check(name, value):
    value = re.sub(r"\s+", "", normalize("NFKC", value))
    if name in SECONDS:
        expected = LINES[:1] if name == "reprise" else LINES
        return media_batch.clean(value) == media_batch.clean("".join(expected))
    if name == "market":
        return (
            len(value) <= 60
            and all(w in value for w in ("等宽", "平顶", "暂停"))
            and not re.search(
                r"保过|保证|学员|上岸|提分|https|报名|必过|(?<!不)等宽.{0,4}(?:出现|就有|产生)平顶", value
            )
        )
    if name == "tutor":
        return bool(
            re.fullmatch(r"平顶区间\[2,5\],最高值2[。.].{4,110}〔练习甲〕[。.]?", value)
            and "短矩形" in value
            and "覆盖" in value
            and ("完全" in value or "全部" in value)
            and not re.search("无法|不能|没有|未被|并不|不完全|部分覆盖", value)
        )
    return value == {"condition": "2,2,2", "comparison": "1,3,1,3", "restore": "[3,4],3"}.get(name)


def inspect(raw, row, seen):
    obj = json.loads(raw, object_pairs_hook=unique)
    rid = obj.get("id")
    if (
        not isinstance(rid, str)
        or not re.fullmatch(r"[a-zA-Z0-9_:.-]{1,128}", rid)
        or rid.startswith("sk-")
        or rid in seen
    ):
        raise ValueError("receipt")
    row.update(request_id=rid, status="review")
    usage = obj.get("usage")
    if isinstance(usage, dict):
        cleaned = {
            k: v
            for k, v in usage.items()
            if k
            in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "input_tokens",
                "output_tokens",
                "seconds",
                "audio_tokens",
            )
            and type(v) is int
            and 0 <= v < 2**40
        }
        if cleaned:
            row["usage"] = cleaned
    (option,) = obj["choices"]
    message = option["message"]
    if (
        obj.get("error")
        or obj.get("model") != row["model"]
        or option.get("finish_reason") != "stop"
        or message.get("role") != "assistant"
        or message.get("tool_calls")
        or message.get("function_call")
    ):
        raise ValueError("response")
    value = message["content"].strip()
    if not value or len(value) > 2048 or re.search("sk-|Bearer |api[_-]?key|https?://", value, re.IGNORECASE):
        raise ValueError("content")
    row["observation"] = value
    if not (row["usage"] or {}).get("total_tokens"):
        raise ValueError("meter")
    if row["model"] == VISION and (
        row["usage"].get("prompt_tokens", 0) > 4096 or row["usage"].get("completion_tokens", 0) > 512
    ):
        raise ValueError("meter")
    row["status"] = "verified" if check(row["name"], value) else "rejected"


def _hold(row):
    if (
        row["status"] != "rejected"
        or row["name"] not in ORDER[1:]
        or row.get("http") != 200
        or row.get("check")
        or not row.get("request_id")
        or not row.get("response")
        or not row.get("observation")
        or not (row.get("usage") or {}).get("total_tokens")
    ):
        raise ValueError("not a content-only rejection")
    observation = row["observation"]
    if row["name"] == "tutor" and not verify_overlap(observation, 2, 5, "练习甲"):
        raise ValueError("inconclusive tutor review")
    return {
        "action": row["action"],
        "locked": fingerprint((LEDGER / (row["name"] + ".jsonl")).read_bytes()),
        "rule": "content-only-v1",
        "adopt": False,
        "review": "equivalent-closed-interval" if row["name"] == "tutor" else "isolate",
    }


def independent(row):
    if row["status"] == "verified":
        return True
    sidecar = LEDGER / (row["name"] + ".held")
    return (
        row["status"] == "rejected"
        and sidecar.is_file()
        and not sidecar.is_symlink()
        and json.loads(sidecar.read_text(encoding="utf8"), object_pairs_hook=unique) == _hold(row)
    )


def hold_latest(*, confirmed=False):
    """Record the operator's separate review. Do not edit the rejected receipt or issue requests."""
    if confirmed is not True:
        raise PermissionError("operator review required")
    row = history()[-1]
    evidence = _hold(row)
    with (LEDGER / (row["name"] + ".held")).open("x", encoding="utf8", newline="\n") as stream:
        _record(stream, evidence)
    return evidence["review"]


def history():
    if LEDGER.is_symlink() or LEDGER.is_junction():
        raise ValueError("ledger")
    rows = []
    unique_ids = set()
    prior = None
    for name in ORDER:
        record = LEDGER / (name + ".jsonl")
        if not record.exists():
            continue
        if record.is_symlink() or name != ORDER[len(rows)] or (rows and not independent(rows[-1])):
            raise ValueError("sequence")
        lines = record.read_text(encoding="utf8").splitlines()
        if len(lines) not in (1, 2):
            raise ValueError("ledger")
        first = json.loads(lines[0], object_pairs_hook=unique)
        row = json.loads(lines[-1], object_pairs_hook=unique)
        if (
            first.get("status") != "unknown"
            or row["name"] != name
            or row["action"] != first["action"]
            or row["profile"] != PROFILE
            or row["prior"] != prior
            or row["input"] != first["input"]
            or row["model"] != (ASR if name in SECONDS else VISION)
        ):
            raise ValueError("ledger")
        if row["status"] in ("verified", "rejected"):
            if (
                (row["status"] == "verified") != check(name, row["observation"])
                or not row["usage"]["total_tokens"]
                or row["request_id"] in unique_ids
            ):
                raise ValueError("ledger")
            unique_ids.add(row["request_id"])
        rows.append(row)
        prior = fingerprint(record.read_bytes())
    return rows


def once(name, *, confirmed=False):
    if confirmed is not True:
        raise PermissionError("fresh approval required")
    if name not in ORDER:
        raise ValueError("action")
    LEDGER.mkdir(exist_ok=True)
    log = LEDGER / (name + ".jsonl")
    if log.exists():
        raise FileExistsError("already reserved")
    batch = preflight()
    rows = history()
    if (
        len(rows) != ORDER.index(name)
        or any(not independent(r) or r["input"] != fingerprint(batch[r["name"]]) for r in rows)
        or (name == "restore" and not after_restore())
    ):
        raise ValueError("sequence")
    prior = fingerprint((LEDGER / (rows[-1]["name"] + ".jsonl")).read_bytes()) if rows else None
    body = batch[name]
    row = {
        "name": name,
        "action": str(uuid4()),
        "kind": "asr" if name in SECONDS else "course",
        "model": ASR if name in SECONDS else VISION,
        "started": datetime.now(UTC).isoformat(),
        "profile": PROFILE,
        "input": fingerprint(body),
        "status": "unknown",
        "prior": prior,
        "seconds": SECONDS.get(name, 0),
        "usage": None,
        "cost": None,
        "paid_ceiling": 0,
    }
    # Exclusive create and a durable unknown marker precede any credential access or network I/O.
    with log.open("x", encoding="utf8", newline="\n") as stream:
        _record(stream, row)
        start = monotonic()
        try:
            raw = media_batch.post(PATH, body, row)
            row["response"] = fingerprint(raw)
            inspect(raw, row, {r["request_id"] for r in rows})
        except Exception as error:  # noqa: BLE001 - never expose vendor or credential errors
            label = str(error) if type(error) is ValueError else ""
            row["check"] = (
                label if label in {"http", "response", "content", "receipt", "meter"} else "unconfirmed"
            )
        row["ms"] = round((monotonic() - start) * 1000)
        _record(stream, row)
    return row


def summary(row):
    # Exact IDs and content stay in the local record.
    return {key: row.get(key) for key in ("name", "status", "check", "http", "ms", "seconds", "usage")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("preview", "history", "isolate", *ORDER))
    parser.add_argument("--confirmed-free", action="store_true")
    options = parser.parse_args()
    try:
        if options.action == "preview":
            print({k: len(v) for k, v in preflight().items()})
        elif options.action == "isolate":
            print(hold_latest(confirmed=options.confirmed_free))
        elif options.action == "history":
            print([summary(r) for r in history()])
        else:
            row = once(options.action, confirmed=options.confirmed_free)
            print(summary(row))
            return int(row["status"] != "verified")
    except Exception:  # noqa: BLE001 - sanitized operator boundary
        print("No authorization, preflight failed, or original receipt must be checked. Do not resend.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
