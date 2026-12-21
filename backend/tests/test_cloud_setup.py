"""Only synthetic credentials and temporary files. No provider calls."""
import json
import os

import pytest

from app import cloud_vault as vault, cloud_probe as probe, cloud_directory as catalog

FAKE = "sk-ws-" + "only.synthetic.fixture"
SPACE = "ws-test"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "FILE", tmp_path / "beijing.dpapi")
    monkeypatch.setattr(probe, "STATE", tmp_path / "probes")
    monkeypatch.setattr(probe, "HTTPSConnection", lambda *a, **kw: pytest.fail("unexpected transport"))


@pytest.fixture
def panel():
    pytest.importorskip("tkinter")
    from app import cloud_setup
    return cloud_setup


def test_six_projects_one_gateway():
    assert set(catalog.PROJECTS) == {f"{i:02}" for i in range(1, 7)}
    assert set(catalog.for_project("04")) == set(catalog.CAPABILITIES)
    for project in catalog.PROJECTS:
        assert set(probe.MODELS) <= set(catalog.for_project(project))
    for kind, model in probe.MODELS.items():
        assert catalog.CAPABILITIES[kind].model == model
    assert set(probe.MODELS) == {"chat", "embedding"}
    with pytest.raises(ValueError):
        catalog.for_project("07")


@pytest.mark.skipif(os.name != "nt", reason="Windows user protection")
def test_windows_user_roundtrip_and_rotation():
    vault.save(SPACE, FAKE)
    assert vault.load() == (SPACE, FAKE)
    raw = vault.FILE.read_bytes()
    assert FAKE.encode() not in raw and SPACE.encode() not in raw
    with pytest.raises(probe.InputError):
        vault.save(SPACE, "sk-sp-" + FAKE)
    assert vault.FILE.read_bytes() == raw
    vault.save(SPACE, FAKE + "-rotated")
    assert vault.load() == (SPACE, FAKE + "-rotated")
    vault.FILE.write_bytes(b"invalid")
    with pytest.raises(OSError):
        vault.load()
    vault.forget()
    assert not vault.FILE.exists()


def test_save_error_preserves_previous(monkeypatch):
    vault.FILE.write_bytes(b"prior")
    monkeypatch.setattr(vault, "_crypt", lambda data, decrypt: b"broken")
    with pytest.raises(ValueError):
        vault.save(SPACE, FAKE)
    assert vault.FILE.read_bytes() == b"prior"
    assert list(vault.FILE.parent.iterdir()) == [vault.FILE]


def receipt(kind):
    probe.STATE.mkdir(exist_ok=True)
    row = {"action": "test-" + kind, "model": probe.MODELS[kind], "status": "unknown"}
    confirmed = dict(row, status="verified", http=200, tokens=12)
    (probe.STATE / (kind + ".jsonl")).write_text(json.dumps(row) + "\n" + json.dumps(confirmed))


def test_skip_previous_and_reuse(panel, monkeypatch):
    receipt("chat")
    calls = []
    monkeypatch.setattr(vault, "load", lambda: (SPACE, FAKE))

    def send(kind, space, key, *, free_only_confirmed):
        assert free_only_confirmed and (space, key) == (SPACE, FAKE)
        calls.append(kind)
        receipt(kind)
        return {"status": "verified"}

    monkeypatch.setattr(probe, "run_once", send)
    assert panel.pending() == ["embedding"]
    assert panel.verify_remaining(["embedding"]) == "cancelled"
    assert panel.verify_remaining(["chat", "embedding"], confirmed=True) == "check_original"
    assert not calls
    assert panel.verify_remaining(["embedding"], confirmed=True) == "verified"
    assert panel.pending() == []
    assert panel.verify_remaining(["embedding"], confirmed=True) == "check_original"
    assert calls == ["embedding"]


@pytest.mark.parametrize("body", ["", "partial", '{"status":"unknown"}', '{"status":"blocked"}'])
def test_hold_without_decryption(panel, body, monkeypatch):
    monkeypatch.setattr(vault, "load", lambda: pytest.fail("unexpected decryption"))
    probe.STATE.mkdir()
    (probe.STATE / "chat.jsonl").write_text(body)
    assert panel.pending() == []
    assert panel.verify_remaining(["embedding"], confirmed=True) == "check_original"


def test_stop_after_one_failure(panel, monkeypatch):
    calls = []
    monkeypatch.setattr(vault, "load", lambda: (SPACE, FAKE))

    def send(kind, *args, **kwargs):
        calls.append(kind)
        return {"status": "unknown"}

    monkeypatch.setattr(probe, "run_once", send)
    assert panel.verify_remaining(panel.pending(), confirmed=True) == "check_original"
    assert calls == ["chat"]


def test_reported_free_stop_does_not_open_a_batch():
    expected = {"deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-1214",
                "kimi-k3.1-pro", "glm-5.4", "qwen4-max"}
    assert catalog.FREE_STOP_REPORTED == expected
    for project in catalog.PROJECTS:
        models = {catalog.CAPABILITIES[k].model for k in catalog.for_project(project)}
        assert expected - {"qwen4-max"} <= models
    assert catalog.CAPABILITIES["vision"].model == "qwen4-max"
    assert not expected.intersection(probe.MODELS.values())
    assert not any(k.startswith("candidate/") for k in catalog.MEDIA)
