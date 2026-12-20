"""Synthetic provider replay. Real credentials and network are forbidden."""
from base64 import b64encode
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import media_batch as media


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "ROOT", tmp_path / "p0611")
    monkeypatch.setattr(media, "LOCAL", tmp_path)
    monkeypatch.setattr(media.cloud_vault, "load", lambda: pytest.fail("credential access"))
    folder = tmp_path / "p0611-input"
    folder.mkdir()
    for name in media.IMAGES:
        (folder / f"{name}.png").write_bytes(name.encode())
        monkeypatch.setitem(media.IMAGES, name, media.fingerprint(name.encode()))
    calls = []

    def post(path, payload, state):
        kind, sample = state["kind"], state["sample"]
        calls.append((kind, sample))
        body = json.loads(payload)
        assert body["model"] == media.MODELS[kind]
        rid = f"test-{len(calls)}"
        state["http"] = 200
        if kind == "tts":
            state["http"] = 101
            assert body["line"]["item"]["content"][0]["text"] == media.LINES[sample]
            return stream(rid)
        if kind == "asr":
            item, = body["messages"][0]["content"]
            assert item["input_audio"]["data"].startswith("data:audio/wav;base64,UklG")
            output = media.LINES[sample]
        elif kind == "vision":
            output = "0,1,2,3,4,5" if sample == "board" else "0,1,2"
        else:
            output = "x(t−4)"
        return json.dumps({"id": rid, "model": body["model"], "usage": {"total_tokens": 42},
                           "choices": [{"finish_reason": "stop", "message": {
                               "role": "assistant", "content": output}}]}).encode()

    monkeypatch.setattr(media, "post", post)
    return calls


def stream(rid):
    return json.dumps([
        {"type": "response.audio.delta", "response_id": rid,
         "delta": b64encode(b"\x01\x00" * media.RATE).decode()},
        {"type": "response.audio.done", "response_id": rid},
        {"type": "response.done", "response": {"id": rid, "status": "completed",
                                               "usage": {"total_tokens": 99}}}
    ]).encode()


def test_one_text_turn():
    events = iter([{"type": "session.created"}, {"type": "session.updated"},
                   *json.loads(stream("test"))])
    sent = []

    class Socket:
        def recv(self, timeout):
            assert 0 < timeout <= 35
            return json.dumps(next(events))

        def send(self, raw):
            sent.append(json.loads(raw)["type"])

    path, body = media.request("tts", 0, {}, {})
    assert path.endswith(media.MODELS["tts"])
    assert media.speech_wav(media.realtime(Socket(), body, {}))[1:] == ("test", 99)
    assert sent == ["session.update", "conversation.item.create", "response.create"]


def test_media_end_to_end(fake):
    with pytest.raises(PermissionError):
        media.run()
    assert not fake
    assert media.run(confirmed=True)
    assert tuple(fake) == media.PLAN and len(fake) == 7
    assert set(media.history().values()) == {"verified"}
    audio, subtitles, audit = media.assemble()
    assert audio.startswith(b"RIFF") and "00:00:01.000 --> 00:00:02.000" in subtitles
    assert audit == dict(duration_ms=2000, missing_voice=(("voice", 0, 1000, "missing"),),
                         lost_axis=((2, 5),))
    media.export()
    media.export()
    assert all("never-store" not in p.read_text() for p in media.ROOT.glob("*.jsonl"))
    with pytest.raises(FileExistsError):
        media.run(confirmed=True)


@pytest.mark.parametrize("target", ["tts-1.wav", "vision-board.txt", "asr-0.txt", "ocr-board.jsonl"])
def test_modified_output(fake, target):
    assert media.run(confirmed=True)
    (media.ROOT / target).write_bytes(b"edited")
    assert "check_original" in media.history().values()
    with pytest.raises(ValueError):
        media.assemble()


def test_modified_input(fake):
    (media.LOCAL / "p0611-input" / "crop.png").write_bytes(b"other")
    with pytest.raises(ValueError):
        media.run(confirmed=True)
    assert not fake


@pytest.mark.parametrize("kind,sample,value", [
    ("vision", "crop", "0,1,2,3,4,5"), ("vision", "board", "0,1,2"),
    ("ocr", "board", "x(t+4)"), ("asr", 0, "卷积是三角形"),
    ("asr", 1, "请保留完整的横轴"), ("asr", 1, "这幅图仅作示意，请勿保留完整的横轴。"),
])
def test_disagreement(kind, sample, value):
    with pytest.raises(ValueError):
        media.check_content(kind, sample, value)


def test_concurrent_unknown(fake, monkeypatch):
    def timeout(*args):
        fake.append("attempt")
        raise TimeoutError("never-store")

    def submit(_):
        try:
            return media.run(confirmed=True)
        except FileExistsError:
            return "locked"

    monkeypatch.setattr(media, "post", timeout)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert set(pool.map(submit, range(2))) == {False, "locked"}
    assert fake == ["attempt"]
    assert media.history()["ocr"] == "check_original"
    assert "never-store" not in next(media.ROOT.glob("*.jsonl")).read_text()


def test_truncated_stream():
    with pytest.raises(ValueError):
        media.speech_wav(json.dumps(json.loads(stream("test"))[:-1]).encode())


def test_corrected_copy_never_upgrades_original(fake, monkeypatch):
    send = media.post

    def homophone(path, payload, state):
        raw = send(path, payload, state)
        if (state["kind"], state["sample"]) == ("asr", 1):
            obj = json.loads(raw)
            obj["choices"][0]["message"]["content"] = media.LINES[1].replace("仅作", "仅做")
            return json.dumps(obj).encode()
        return raw

    monkeypatch.setattr(media, "post", homophone)
    assert not media.run(confirmed=True)
    log = media.ROOT / "asr-1.jsonl"
    original = log.read_bytes()
    record = json.loads(original.splitlines()[-1])
    assert record["status"] == "rejected" and record["units"] == 42
    with pytest.raises(ValueError):
        media.assemble(preview=True)
    note = {k: record[k] for k in ("action", "input", "response")}
    note.update(audio=media.fingerprint((media.ROOT/"tts-1.wav").read_bytes()),
                observed=record["observation"], caption=media.LINES[1],
                scope="preview_only", reviewer="assistant_listening")
    path = media.ROOT / "listening.json"
    path.write_text(json.dumps(note), "utf8")
    assert media.history()["asr"] == "reviewed"
    with pytest.raises(ValueError):
        media.assemble()
    _, vtt, audit = media.assemble(preview=True)
    assert "仅作" in vtt and "仅做" not in vtt and audit["scope"] == "preview_only"
    assert original == log.read_bytes() and len(fake) == 7
    for key in ("audio", "observed", "response", "action", "caption", "input"):
        path.write_text(json.dumps({**note, key: "other"}), "utf8")
        with pytest.raises(ValueError):
            media.assemble(preview=True)
