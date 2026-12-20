"""One opt-in Beijing media exercise. Inputs are two pinned diagrams and fixed speech."""
import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
from http.client import HTTPSConnection
import io
import json
from pathlib import Path
import re
import socket
from time import monotonic
from unicodedata import normalize
from uuid import uuid4
import wave

from . import cloud_vault
from .cloud_probe import _host, _record
from .evidence_checks import Control, Span, gaps
from .media_review import Transcription, reconcile, parse_vtt, review
from .platform_run import unique

LOCAL = Path(__file__).resolve().parents[2] / ".local"
ROOT = LOCAL / "p0611"
IMAGES = {
    "board": "c736823203b0de30662ab9c5e8b89575984979a404966bdb4fe99cc54e27d3d4",
    "crop": "74426c65d2a4bd0b31848428d55084a834678c154dffcc5a74879a07889bea04",
}
LINES = ("这两个矩形必须等宽，结果才是三角形。", "这幅图仅作示意，请保留完整的横轴。")
PLAN = (("ocr", "board"), ("vision", "board"), ("vision", "crop"),
        ("tts", 0), ("asr", 0), ("tts", 1), ("asr", 1))
MODELS = {"ocr": "qwen4-max", "vision": "qwen4-max",
          "tts": "qwen-audio-3.1-realtime-flash", "asr": "qwen3-asr-flash"}
RATE = 24000
LIMIT = 2_000_000


def fingerprint(data):
    return sha256(data).hexdigest()


def images():
    result = {}
    for name, expected in IMAGES.items():
        raw = (LOCAL / "p0611-input" / f"{name}.png").read_bytes()
        if fingerprint(raw) != expected:
            raise ValueError("review frame")
        result[name] = raw
    return result


def data_uri(mime, raw):
    return f"data:{mime};base64," + b64encode(raw).decode("ascii")


def request(kind, sample, frames, speech):
    body = {"model": MODELS[kind]}
    if kind == "tts":
        body["setup"] = {"type": "session.update", "session": {
            "instructions": "你是中文朗读员。仅逐字朗读用户发来的原句，不加任何开场、回应、解释或结尾。",
            "voice": "longanqian_v3.1", "modalities": ["audio", "text"],
            "output_audio_format": "pcm", "enable_search": False}}
        body["line"] = {"type": "conversation.item.create", "item": {
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": LINES[sample]}]}}
        return "/api-ws/v1/realtime?model=" + MODELS[kind], body
    if kind == "asr":
        content = [{"type": "input_audio", "input_audio": {"data": data_uri("audio/wav", speech[sample])}}]
        body["asr_options"] = {"enable_itn": False, "language": "zh"}
    else:
        if kind == "ocr":
            prompt = "只抄录右上角色块中第二行的数学表达式，以纯文本输出，保留符号，不加说明。"
        else:
            prompt = "从左到右读出图中横轴下方所有实际可见的数字刻度。仅输出用英文逗号隔开的整数，不补全图外内容。"
        body["enable_thinking"] = False
        body["max_tokens"] = 96
        content = [{"type": "image_url", "image_url": {"url": data_uri("image/png", frames[sample])}},
                   {"type": "text", "text": prompt}]
    body.update(messages=[{"role": "user", "content": content}], stream=False)
    return "/compatible-mode/v1/chat/completions", body


def realtime(ws, body, state):
    """One text turn, with a hard deadline and no tool handler."""
    deadline = monotonic() + 35
    packets = []
    size = 0
    phase = "session.created"
    for _ in range(512):
        raw = ws.recv(timeout=max(0, deadline-monotonic()))
        size += len(raw)
        if size > LIMIT or not isinstance(raw, str):
            raise ValueError("stream")
        event = json.loads(raw, object_pairs_hook=unique)
        kind = event["type"]
        if kind == "error" or "function_call" in kind:
            state["status"] = "blocked"
            raise ValueError("stream")
        if phase == "session.created" and kind == phase:
            ws.send(json.dumps(body["setup"], ensure_ascii=False))
            phase = "session.updated"
        elif phase == "session.updated" and kind == phase:
            ws.send(json.dumps(body["line"], ensure_ascii=False))
            ws.send(json.dumps({"type": "response.create"}))
            phase = "responding"
        elif phase == "responding" and kind in {
                "response.audio.delta", "response.audio.done", "response.done"}:
            packets.append(event)
            if kind == "response.done":
                return json.dumps(packets).encode()
    raise ValueError("stream")


def speech_wav(raw):
    pcm = bytearray()
    packets = json.loads(raw, object_pairs_hook=unique)
    if len(packets) < 3 or packets[-1]["type"] != "response.done":
        raise ValueError("stream")
    response = packets[-1]["response"]
    rid = response["id"]
    if (response["status"] != "completed" or packets[-2]["type"] != "response.audio.done"
            or any(p["response_id"] != rid for p in packets[:-1])):
        raise ValueError("stream")
    for packet in packets[:-2]:
        if packet["type"] != "response.audio.delta":
            raise ValueError("stream")
        pcm.extend(b64decode(packet["delta"], validate=True))
    if len(pcm) % 2 or not RATE < len(pcm) <= 24 * RATE or not any(pcm) or pcm.startswith(b"RIFF"):
        raise ValueError("audio")
    file = io.BytesIO()
    with wave.open(file, "wb") as writer:
        writer.setparams((1, 2, RATE, 0, "NONE", ""))
        writer.writeframes(pcm)
    return file.getvalue(), rid, response["usage"]["total_tokens"]


def clean(text):
    return re.sub(r"[\s,.!?。]", "", normalize("NFKC", text))


def verify(kind, sample, raw, *, diagnostics=None):
    if kind == "tts":
        return speech_wav(raw)
    obj = json.loads(raw, object_pairs_hook=unique)
    choice, = obj["choices"]
    msg = choice["message"]
    if (obj.get("error") or obj["model"] != MODELS[kind] or choice["finish_reason"] != "stop"
            or msg.get("tool_calls") or msg.get("function_call") or msg["role"] != "assistant"):
        raise ValueError("response")
    content = normalize("NFKC", msg["content"]).strip()
    if (diagnostics is not None and len(content) <= 120 and "sk-" not in content
            and re.fullmatch(r"[一-鿿0-9xXtT()., +−，、。!?$\\{}\s-]+", content)):
        diagnostics["observation"] = content
    return content.encode(), obj["id"], obj["usage"]["total_tokens"]


def check_content(kind, sample, content):
    if kind == "ocr":
        box = ("KB01.media.v1", 5, (716, 42, 424, 126))
        ref = Transcription(*box, "x(t-4)")
        actual = Transcription(*box, re.sub(r"\s", "", content).replace("−", "-"))
        if reconcile(ref, actual, Control(1, 1, True))[0] != "matched":
            raise ValueError("formula")
    elif kind == "vision":
        ticks = tuple(re.split(r"[,\s、]+", content))
        expected = ("0", "1", "2", "3", "4", "5") if sample == "board" else ("0", "1", "2")
        if ticks != expected:
            raise ValueError("axis")
    elif kind != "asr" or clean(content) != clean(LINES[sample]):
        raise ValueError("transcript")


def post(path, payload, state):
    workspace, key = cloud_vault.load()
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
               "Accept-Encoding": "identity"}
    if state["kind"] == "tts":
        from websockets.sync.client import connect

        host = _host(workspace)
        with socket.create_connection((host, 443), timeout=10) as sock:
            with connect("wss://" + host + path, sock=sock, proxy=None, compression=None,
                         additional_headers={"Authorization": headers["Authorization"]},
                         open_timeout=12, close_timeout=2, max_size=LIMIT) as ws:
                state["http"] = 101
                return realtime(ws, json.loads(payload), state)
    conn = HTTPSConnection(_host(workspace), timeout=35)
    try:
        conn.request("POST", path, payload, headers)
        response = conn.getresponse()
        state["http"] = response.status
        if response.status != 200:
            if response.status in (400, 401, 403, 404, 429):
                state["status"] = "blocked"
            raise ValueError("http")
        raw = response.read(LIMIT+1)
        if len(raw) > LIMIT or key.encode() in raw:
            raise ValueError("response")
        return raw
    finally:
        conn.close()


def run(*, confirmed=False):
    if confirmed is not True:
        raise PermissionError("confirmation required")
    frames = images()
    ROOT.mkdir(exist_ok=False)
    speech, ids = {}, set()
    for kind, sample in PLAN:
        name = f"{kind}-{sample}"
        path, body = request(kind, sample, frames, speech)
        payload = json.dumps(body, ensure_ascii=False).encode()
        row = dict(action=str(uuid4()), kind=kind, sample=sample, model=MODELS[kind],
                   status="unknown", input=fingerprint(payload))
        with (ROOT / f"{name}.jsonl").open("x", encoding="utf8") as log:
            _record(log, row)
            start = monotonic()
            try:
                raw = post(path, payload, row)
                row["response"] = fingerprint(raw)
                value, rid, units = verify(kind, sample, raw, diagnostics=row)
                if (not re.fullmatch(r"[a-zA-Z0-9_:.-]{1,128}", rid) or rid.startswith("sk-")
                        or rid in ids or type(units) is not int or units <= 0):
                    raise ValueError("receipt")
                ids.add(rid)
                row.update(request_id=rid, units=units)
                if kind != "tts":
                    check_content(kind, sample, value.decode())
                    row["observation"] = value.decode()
                suffix = "wav" if kind == "tts" else "txt"
                with (ROOT / f"{name}.{suffix}").open("xb") as out:
                    out.write(value)
                if kind == "tts":
                    speech[sample] = value
                row.update(status="verified", result=fingerprint(value))
            except Exception as exc:
                row["check"] = str(exc) if type(exc) is ValueError and str(exc) in {
                    "http", "stream", "audio", "response", "formula", "axis", "transcript", "receipt"
                } else "review"
                if row["check"] in {"transcript", "axis", "formula"}:
                    row["status"] = "rejected"
            row["ms"] = round((monotonic()-start)*1000)
            _record(log, row)
        print(name, row["status"], row.get("http"), row.get("check", "ok"), row["ms"], flush=True)
        if row["status"] != "verified":
            return False
    return True


def correction(row):
    """Only a local preview may use a listened-to, source-bound homophone correction."""
    note = json.loads((ROOT / "listening.json").read_text("utf8"), object_pairs_hook=unique)
    observed = row["observation"]
    if (row.get("status") not in {"unknown", "rejected"} or row.get("check") != "transcript"
            or row["kind"] != "asr" or row["sample"] != 1 or row["http"] != 200
            or clean(observed) != clean(LINES[1]).replace("仅作示意", "仅做示意")
            or not re.fullmatch("[a-f0-9]{64}", row["response"])
            or note != {"action": row["action"], "response": row["response"],
                        "audio": fingerprint((ROOT / "tts-1.wav").read_bytes()),
                        "input": row["input"], "observed": observed, "caption": LINES[1],
                        "scope": "preview_only", "reviewer": "assistant_listening"}):
        raise ValueError("unresolved transcript")
    return note["caption"]


def history():
    states = {}
    seen = set()
    for kind, sample in PLAN:
        path = ROOT / f"{kind}-{sample}.jsonl"
        try:
            start, end = [json.loads(s, object_pairs_hook=unique) for s in path.read_text("utf8").splitlines()]
            suffix = ".wav" if kind == "tts" else ".txt"
            if (start["status"] != "unknown" or end["http"] != (101 if kind == "tts" else 200)
                    or end["model"] != MODELS[kind] or end["kind"] != kind or end["sample"] != sample
                    or any(start[k] != end[k] for k in ("input", "action", "model", "kind", "sample"))):
                raise ValueError("identity")
            if (kind, sample) == ("asr", 1) and end["status"] != "verified":
                correction(end)
                if states.get(kind) != "verified":
                    raise ValueError("missing first part")
                states[kind] = "reviewed"
                continue
            if (end["status"] != "verified" or end["request_id"] in seen or not end["request_id"]
                    or type(end["units"]) is not int or end["units"] <= 0
                    or fingerprint(path.with_suffix(suffix).read_bytes()) != end["result"]):
                raise ValueError("receipt")
            seen.add(end["request_id"])
            if states.get(kind) == "pending":
                states[kind] = "check_original"
            states.setdefault(kind, "verified")
        except (ValueError, OSError, KeyError, TypeError):
            states[kind] = ("check_original" if path.exists() or states.get(kind, "pending") != "pending"
                            else "pending")
    return states


def caption_time(ms):
    return f"00:00:{ms // 1000:02}.{ms % 1000:03}"


def assemble(*, preview=False):
    """Rebuild normalized source captions from the exact two decoded audio lengths."""
    states = history()
    reviewed = states["asr"] == "reviewed"
    if not all(status == "verified" or (preview and status == "reviewed") for status in states.values()):
        raise ValueError("receipts")
    frames = images()
    speech = {}
    ids = set()
    for kind, sample in PLAN:
        base = ROOT / f"{kind}-{sample}"
        record = json.loads(base.with_suffix(".jsonl").read_text("utf8").splitlines()[-1])
        _, body = request(kind, sample, frames, speech)
        if (record["input"] != fingerprint(json.dumps(body, ensure_ascii=False).encode())
                or record["action"] in ids):
            raise ValueError("lineage")
        ids.add(record["action"])
        if kind == "tts":
            speech[sample] = base.with_suffix(".wav").read_bytes()
        else:
            if reviewed and (kind, sample) == ("asr", 1):
                correction(record)
                continue
            content = base.with_suffix(".txt").read_text("utf8")
            if content != record.get("observation"):
                raise ValueError("observation")
            check_content(kind, sample, content)

    controls = Control(1, 1, True)
    parts, captions = [], []
    samples = 0
    for index, text in enumerate(LINES):
        with wave.open(io.BytesIO(speech[index]), "rb") as reader:
            if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) != (1, 2, RATE):
                raise ValueError("wav")
            parts.append(reader.readframes(reader.getnframes()))
        start = round(samples * 1000 / RATE)
        samples += len(parts[-1]) // 2
        end = round(samples * 1000 / RATE)
        captions.append(f"{caption_time(start)} --> {caption_time(end)}\n{text}")
    vtt = "WEBVTT\n\n" + "\n\n".join(captions) + "\n"
    original = parse_vtt("KB01.media.v1", "voice", vtt)
    missing = review(original, original[1:], controls)
    axis = Span("KB01.media.v1", "axis", 0, 5)
    lost = gaps(axis, (Span(axis.source_version, axis.track, 0, 2),))
    if missing != (("voice", 0, original[0].span.end, "missing"),) or lost != ((2, 5),):
        raise ValueError("recheck")
    combined = io.BytesIO()
    with wave.open(combined, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(b"".join(parts))
    audit = {"duration_ms": end, "missing_voice": missing, "lost_axis": lost}
    if reviewed:
        audit.update(scope="preview_only", corrected="asr-1", billing="check_original")
    return combined.getvalue(), vtt, audit


def export():
    audio, captions, audit = assemble(preview=True)
    for name, data in (("lesson.wav", audio), ("lesson.vtt", captions.encode()),
                       ("audit.json", json.dumps(audit).encode())):
        target = ROOT / name
        if target.exists() and target.read_bytes() == data:
            continue
        with target.open("xb") as out:
            out.write(data)
    print(audit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirmed-free-only", action="store_true")
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args()
    if args.export:
        export()
    elif not args.confirmed_free_only:
        print(history())
    else:
        from websockets.sync import client  # Check optional transport before any call.
        if not run(confirmed=True):
            raise SystemExit(1)
