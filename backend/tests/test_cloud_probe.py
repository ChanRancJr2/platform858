"""No cloud I/O. Transport fixture also verifies the request boundary."""
from concurrent.futures import ThreadPoolExecutor
import json
import sys

import pytest

from app import cloud_probe as probe
from app.cloud_contracts import CHAT, PASSAGES
from test_cloud_contracts import batch

KEY = "sk-" + "x" * 20


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "STATE", tmp_path)
    pending = []

    class Fake:
        def __init__(self, host, timeout):
            assert host == "ws-test.cn-beijing.maas.aliyuncs.com" and timeout == 30

        def request(self, method, path, body, headers):
            assert method == "POST" and headers["Authorization"] == "Bearer " + KEY
            pending.append((path, json.loads(body)))

        def getresponse(self):
            return self

        status = 200

        def read(self, limit):
            assert limit == probe.LIMIT + 1
            if pending[-1][0].endswith("embeddings"):
                return json.dumps(batch()).encode()
            return json.dumps({"id": "sim-chat", "model": CHAT,
                               "choices": [{"message": {"role": "assistant",
                                           "content": PASSAGES[0]}, "finish_reason": "stop"}],
                               "usage": {"total_tokens": 21}}).encode()

        def close(self):
            pass

    monkeypatch.setattr(probe, "HTTPSConnection", Fake)
    yield pending, Fake
    for path in tmp_path.glob("*.jsonl"):
        text = path.read_text()
        assert KEY not in text and "Bearer" not in text and "content" not in text


def run(kind="chat", workspace="ws-test", key=KEY):
    return probe.run_once(kind, workspace, key, free_only_confirmed=True)


def test_default_is_offline(calls, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["probe", "chat"])
    assert probe.main() == 0
    with pytest.raises(ValueError):
        probe.run_once("chat", "ws-test", KEY)
    assert not calls[0]


@pytest.mark.parametrize("key", ["sk-sp-" + "x"*20, "SK-SP-" + "x"*20, "", KEY + "\n"])
def test_reject_before_attempt(calls, key, tmp_path):
    with pytest.raises(ValueError):
        run(key=key)
    assert not list(tmp_path.iterdir()) and not calls[0]


@pytest.mark.parametrize("workspace", ["token-plan", "ws-test.example", "ws-test/other", ""])
def test_no_endpoint_override(calls, workspace):
    with pytest.raises(ValueError):
        run(workspace=workspace)
    assert not calls[0]


def test_both(calls):
    assert run()["status"] == "verified"
    assert run("embedding")["tokens"] == 26
    assert [item[0] for item in calls[0]] == [
        "/compatible-mode/v1/chat/completions", "/compatible-mode/v1/embeddings"]


def test_double_submit(calls):
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, ["chat", "chat"]))
    assert sorted(r["status"] for r in results) == ["check_original", "verified"]
    assert len(calls[0]) == 1


@pytest.mark.parametrize("code", [302, 401, 403, 429, 500])
def test_no_retry(calls, code):
    calls[1].status = code
    assert run()["status"] == ("unknown" if code in (302, 500) else "blocked")
    assert run()["status"] == "check_original"
    assert len(calls[0]) == 1


def test_timeout(calls):
    def timeout(self):
        raise TimeoutError(KEY)
    calls[1].getresponse = timeout
    assert run()["status"] == "unknown"
    assert run()["status"] == "check_original"
    assert len(calls[0]) == 1


@pytest.mark.parametrize("fault", ["truncated", "oversize", "echo", "missing_usage"])
def test_bad_success_is_not_an_approval(calls, fault):
    def read(self, limit):
        if fault == "truncated":
            return b"{"
        if fault == "oversize":
            return b" " * limit
        body = batch()
        if fault == "echo":
            body["id"] = KEY
        else:
            del body["usage"]
        return json.dumps(body).encode()

    calls[1].read = read
    receipt = run("embedding")
    assert receipt["status"] == ("usage_unknown" if fault == "missing_usage" else "unknown")
    assert KEY not in json.dumps(receipt)
    assert run("embedding")["status"] == "check_original"


def test_noninteractive_live_refused(calls, monkeypatch):
    from io import StringIO
    monkeypatch.setattr(sys, "argv", ["probe", "chat", "--live"])
    monkeypatch.setattr(sys, "stdin", StringIO("FREE"))
    assert probe.main() == 2
    assert not calls[0]


@pytest.mark.parametrize(("sample", "code"), [
    ("", "key_empty"),
    ("\x16", "key_paste_failed"),
    ("sk-sp-" + "x"*24, "subscription_key_blocked"),
    ("sk-abc****123", "key_masked"),
    ("sk-abc…123", "key_masked"),
    ("Bearer " + KEY, "key_wrapped"),
    ('"' + KEY + '"', "key_wrapped"),
    (" " + KEY, "key_whitespace"),
    (KEY + "\u200b", "key_whitespace"),
    ("not-a-valid-key", "invalid_key_prefix"),
    ("sk-test", "invalid_key_length"),
    (KEY, "format_ok"),
])
def test_private_diagnosis(sample, code, monkeypatch, calls, capsys, tmp_path):
    monkeypatch.setattr(sys, "argv", ["probe", "chat", "--check-key"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(probe, "getpass", lambda _: sample)
    assert probe.main() == (0 if sample == KEY else 2)
    capture = capsys.readouterr()
    assert code in capture.out
    assert not sample or sample not in capture.out + capture.err
    assert not calls[0] and not list(tmp_path.iterdir())


@pytest.mark.parametrize("case", ["subscription_key_blocked", "receipt_error", "input_interrupted"])
def test_live_stop_reason(case, monkeypatch, calls, capsys, tmp_path):
    monkeypatch.setattr(sys, "argv", ["probe", "chat", "--live"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    answers = iter(["ws-test", "FREE"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    def read_key(_):
        if case == "input_interrupted":
            raise probe.GetPassWarning(KEY)
        return "sk-sp-" + KEY if case == "subscription_key_blocked" else KEY

    monkeypatch.setattr(probe, "getpass", read_key)
    if case == "receipt_error":
        monkeypatch.setattr(probe, "STATE", tmp_path / "not_a_dir")
        probe.STATE.touch()
    assert probe.main() == 2
    capture = capsys.readouterr()
    assert case in capture.out and KEY not in capture.out + capture.err and not calls[0]


@pytest.mark.parametrize("live", [False, True])
def test_dialog_entry(live, monkeypatch, calls, capsys):
    mode = "--live" if live else "--check-key"
    monkeypatch.setattr(sys, "argv", ["probe", "chat", mode, "--dialog"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    answers = iter(["ws-test", "FREE"] if live else [])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(probe, "_dialog_key", lambda confirmed: KEY if confirmed == live else "")
    assert probe.main() == 0
    assert len(calls[0]) == int(live)
    capture = capsys.readouterr()
    assert KEY not in capture.out + capture.err
    assert ("verified" if live else "format_ok") in capture.out


@pytest.mark.parametrize("value", [None, "", KEY])
def test_masked_dialog_without_real_window(monkeypatch, value):
    from types import SimpleNamespace
    tkinter = pytest.importorskip('tkinter')
    from tkinter import simpledialog

    closed = []
    root = SimpleNamespace(withdraw=lambda: None, destroy=lambda: closed.append(True))
    monkeypatch.setattr(tkinter, "Tk", lambda: root)

    def ask(title, prompt, *, parent, show):
        assert show == "*" and parent is root and "不联网" in prompt
        return value

    monkeypatch.setattr(simpledialog, "askstring", ask)
    if value is None:
        with pytest.raises(probe.InputError, match="dialog_cancelled"):
            probe._dialog_key(False)
    else:
        assert probe._dialog_key(False) == value
    assert closed == [True]


def test_dotted_workspace_key_is_accepted_without_leaking(monkeypatch, calls, capsys, tmp_path):
    # Artificial segments, deliberately not a provider-issued credential.
    synthetic = "sk-ws-" + ".".join(("test", "fixture", "only", "not_a_real_key"))
    monkeypatch.setattr(sys, "argv", ["probe", "chat", "--check-key", "--dialog"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(probe, "_dialog_key", lambda live: synthetic)
    assert probe.main() == 0
    capture = capsys.readouterr()
    assert "format_ok" in capture.out and synthetic not in capture.out + capture.err
    assert not calls[0] and not list(tmp_path.iterdir())
    monkeypatch.setattr(sys.modules[__name__], "KEY", synthetic)
    assert run(key=synthetic)["status"] == "verified"
    assert synthetic not in (tmp_path / "chat.jsonl").read_text()


@pytest.mark.parametrize("invalid", [
    "sk-sp-" + "test.fixture.only", "sk-ws-" + "test...masked",
    "sk-ws-" + "test..empty.part", KEY + ".", "sk-." + "x" * 20,
    KEY + ".bad\r\nheader", KEY + ".bad text", KEY + ".bad:field",
])
def test_invalid_segments_never_reach_transport(invalid, calls, tmp_path):
    with pytest.raises(probe.InputError):
        run(key=invalid)
    assert not calls[0] and not list(tmp_path.iterdir())
