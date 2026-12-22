"""Safety checks for the optional local delivery tooling. No downloads, containers or trust changes."""

import hashlib
import sqlite3
import tomllib
from pathlib import Path
from uuid import uuid4

import pytest

from delivery import build, tls

ROOT = Path(__file__).resolve().parents[2]


def test_linux_closure_and_manifest():
    lock = tomllib.loads((ROOT / "backend/uv.lock").read_text("utf8"))
    wheels = build.linux_wheels(lock)
    names = {item.name for item in wheels}
    assert {"psycopg", "psycopg-binary", "fastapi", "greenlet", "uvicorn", "alembic"} <= names
    assert names.isdisjoint({"pytest", "pglast", "httpx", "redis", "tzdata", "platform858"})
    assert len(wheels) == len(names) and 0 < sum(w.size for w in wheels) < 30 * 1024**2
    assert all(w.url.startswith("https://files.pythonhosted.org/packages/") for w in wheels)
    assert "manylinux" in next(w.filename for w in wheels if w.name == "sqlalchemy")
    assert all("--hash=sha256:" in w.requirement for w in wheels)


@pytest.mark.parametrize("change", ["wrong_origin", "source", "platform", "unlocked", "ambiguous"])
def test_refuse_unverified_wheel(change):
    lock = tomllib.loads((ROOT / "backend/uv.lock").read_text("utf8"))
    p = next(p for p in lock["package"] if p["name"] == "fastapi")
    w = p["wheels"][0]
    if change == "wrong_origin":
        w["url"] = w["url"].replace("files.pythonhosted.org", "downloads.invalid")
    elif change == "source":
        p["source"] = {"git": "unapproved"}
    elif change == "platform":
        w["url"] = w["url"].replace("py3-none-any", "cp312-cp312-win_amd64")
    elif change == "ambiguous":
        p["wheels"].append(w.copy())
    else:
        w["hash"] = ""
    with pytest.raises(ValueError):
        build.linux_wheels(lock)


def test_offline_corruption_is_not_an_instruction_to_download(tmp_path):
    sample = build.linux_wheels(tomllib.loads((ROOT / "backend/uv.lock").read_text("utf8")))[0]
    with pytest.raises(FileNotFoundError):
        build.ensure_wheel(tmp_path, sample, fetch=False)
    path = tmp_path / sample.filename
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        build.ensure_wheel(tmp_path, sample, fetch=True)
    assert path.read_bytes() == b"corrupt"


def test_leaf_trust_scoped_to_new_profile(tmp_path):
    profile = tmp_path / "new"
    der = b"unit-test-example"
    tls.fresh_profile(profile, der)
    db = profile / "Default/ServerCertificate"
    with sqlite3.connect(db) as c:
        row = c.execute("SELECT sha256hash_hex,der_cert,trust_settings FROM certificates").fetchone()
    assert row == (hashlib.sha256(der).hexdigest(), der, bytes.fromhex("0a020803"))
    with pytest.raises(FileExistsError):
        tls.fresh_profile(profile, b"another")
    assert not (tmp_path / "Default").exists()


def test_reserve_every_drive():
    assert build.capacity({"C": 19, "D": 40, "E": 33}, 3900, 800)
    for limits in ({"C": 14, "D": 40, "E": 33}, {"C": 19, "D": 5, "E": 33},
                   {"C": 19, "D": 40, "E": 19}, {"C": 19, "E": 33}):
        assert not build.capacity(limits, 4096, 500)
    assert not build.capacity({"C": 19, "D": 40, "E": 33}, 2000, 500)
    assert not build.capacity({"C": 19, "D": 40, "E": 33}, 4096, 2049)


def test_descriptor_round_trip_and_refusals():
    from dataclasses import dataclass
    from datetime import UTC, datetime
    from uuid import uuid4

    from app import bundle, claims, desk

    @dataclass
    class Unexpected:
        value: int

    media = b"synthetic"
    digest = hashlib.sha256(media).hexdigest()
    example = (desk.Release((uuid4(),), "合成片", video=media), {uuid4(): (datetime.now(UTC), None)},
               frozenset([claims.GrantBasis(uuid4(), "role", 1)]))
    encoded = bundle.encode(example)
    assert media not in encoded and digest.encode() in encoded
    assert bundle.decode(encoded, {digest: media}) == example
    for blobs in [{}, {digest: b"other"}]:
        with pytest.raises(ValueError):
            bundle.decode(encoded, blobs)
    with pytest.raises(ValueError):
        bundle.encode(Unexpected(1))
    for raw in (b'["eval", "1+1"]', b'{"type":"Desk","type":"Desk"}', b'["dict",[[1,0],[1,1]]]'):
        with pytest.raises(ValueError):
            bundle.decode(raw, {})


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_scoped_https_origin(monkeypatch):
    from types import SimpleNamespace
    import httpx
    from app.main import create_app
    monkeypatch.setenv("APP858_ENV", "test")
    demo = SimpleNamespace(origin="https://127.0.0.1:39994", academy=None, sources=None, studio=None,
                           evaluation=None, market=None)
    transport = httpx.ASGITransport(app=create_app(desk=demo))
    async with httpx.AsyncClient(transport=transport, base_url=demo.origin) as client:
        assert (await client.get("/api/v1/works")).status_code == 401
        assert (await client.get("http://127.0.0.1:39994/api/v1/works")).status_code in (403,404)
        assert (await client.get("/api/v1/works", headers={"Host":"localhost:39994"})).status_code in (403,404)
    for bad in ("https://localhost:39994","https://0.0.0.0:80","https://127.0.0.1:70000"):
        demo.origin = bad
        with pytest.raises(ValueError):
            create_app(desk=demo)


def test_maintenance_and_format_are_not_advisory():
    from app.local_runtime import Activation, accepts
    version = "a" * 64
    run = Activation("lab858_" + "7"*16, version, "f"*32, "api", "b"*64)
    state = dict(db=run.database, release=run.release, generation=run.generation, revision="0012",
                 checkpoint=1, phase="active", role="runtime_api", descriptor="b"*64, extension="1.0.0")
    assert accepts(run, state)
    for key, wrong in dict(db="test", release="c"*64, generation="e"*32, revision="0011", checkpoint=2,
                           phase="locked", role="postgres", descriptor="d"*64, extension="0.9").items():
        assert not accepts(run, dict(state, **{key: wrong}))
    assert accepts(run, dict(state, phase="core"))
    worker = Activation(run.database, version, run.generation, "worker", run.descriptor)
    assert not accepts(worker, dict(state, phase="core", role="runtime_worker"))
    assert accepts(worker, dict(state, role="runtime_worker"))
    with pytest.raises(ValueError):
        Activation("existing", version, run.generation, "api", run.descriptor)

def test_only_packaged_files_can_enter_image(tmp_path):
    from app.local_runtime import check_release
    stage = tmp_path / "application"
    stage.mkdir()
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<script src="/assets/index-test.js"></script>', "utf8")
    (dist / "assets/index-test.js").write_text("void 0", "utf8")
    (dist / "assets/index-test.css").write_text("body{}", "utf8")
    (dist / "other.txt").write_text("private", "utf8")
    from delivery.image import application
    info = application(stage, dist)
    assert check_release(stage) == info
    assert not (stage / "web/dist/other.txt").exists()
    assert (stage / "backend/migrations/versions/0012_teaching.sql").is_file()
    assert not (stage / "backend/tests").exists()
    assert not (stage / "backend/app/cloud_vault.py").exists()
    (stage / "web/dist/index.html").write_text("changed", "utf8")
    with pytest.raises(ValueError):
        check_release(stage)


def test_reject_other_docker_context(monkeypatch):
    from delivery import docker
    monkeypatch.setenv("DOCKER_HOST", "tcp://docker.invalid")
    with pytest.raises(ValueError):
        docker.local_only()
    monkeypatch.delenv("DOCKER_HOST")
    monkeypatch.setenv("DATABASE_URL", "unapproved")
    with pytest.raises(ValueError):
        docker.local_only()


def test_pair_file_integrity_and_exclusivity(tmp_path):
    from delivery import archives
    source = tmp_path / "source"
    source.mkdir()
    (source / "signed.mp4").write_bytes(b"approved")
    expected = archives.inventory(source)
    with archives.reserve(tmp_path, "pair01") as folder:
        with pytest.raises(FileExistsError):
            with archives.reserve(tmp_path, "pair01"):
                pytest.fail("two backup writers")
        archives.copy_set(source, folder / "media", expected)
        assert archives.inventory(folder / "media") == expected
        (folder / "media/signed.mp4").write_bytes(b"altered!")
        with pytest.raises(ValueError):
            archives.verify_set(folder / "media", expected)
        (folder / "media/signed.mp4").rename(folder / "media/other.mp4")
        with pytest.raises(ValueError):
            archives.verify_set(folder / "media", expected)
    for bad in ("../pair01", "pair01/other", "C:/", "pair1", "pair00"):
        with pytest.raises(ValueError):
            with archives.reserve(tmp_path, bad):
                pytest.fail("bad backup name")


def test_update_requires_before_evidence():
    from delivery.reconcile import changes
    before = {"example": {"a": {"id": "a", "count": 1}}}
    after = {"example": {"a": {"id": "a", "count": 2}, "b": {"id": "b", "count": 3}}}
    diff = changes(before, after)
    assert [(r["before"], r["after"]["count"]) for r in diff] == [(before["example"]["a"], 2), (None, 3)]
    assert changes(after, after) == []
    with pytest.raises(ValueError):
        changes(after, before)
    with pytest.raises(ValueError):
        changes(before, {"another": {}})



def test_restore_cannot_open_before_reconciliation_or_skip_core():
    from delivery.stack import Stack
    lab = Stack("d" * 64, "restore")
    for phase in ("active", "core"):
        with pytest.raises(ValueError, match="recovery"):
            lab.phase("locked", phase)
    with pytest.raises(ValueError, match="recovery"):
        lab.phase("core", "active")


def test_monitor_distinguishes_stale_heartbeat_from_waiting_work():
    from delivery.faults import alerts
    assert alerts([True, False, False], 299) == []
    assert alerts([False] * 3, 299) == ["heartbeat"]
    assert alerts([True] * 3, 300) == ["backlog"]
    assert alerts([False] * 3, 300) == ["heartbeat", "backlog"]
    assert alerts([False, False, False, True], 0) == []
    with pytest.raises(ValueError):
        alerts([True], -1)


def test_recovery_requires_independent_cutoff_and_verified_operations():
    from delivery.recovery import Control
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    valid = dict(base="a" * 64, gap="b" * 64, end="c" * 64, at=now,
                 calls=frozenset({uuid4()}), operations=frozenset({uuid4()}))
    Control(**valid)
    for changes in ({"base": ""}, {"gap": valid["base"]}, {"at": now.replace(tzinfo=None)},
                    {"calls": frozenset()}, {"operations": frozenset()}, {"at": now + timedelta(days=1)}):
        with pytest.raises(ValueError):
            Control(**(valid | changes))


@pytest.mark.parametrize("path,method,expected", [
    ("/api/v1/reception", "GET", True),
    ("/api/v1/reception/abc/post", "POST", True),
    ("/api/v1/operations/current", "GET", True),
    ("/api/v1/operations/current", "POST", False),
    ("/api/v1/reception2", "GET", False),
    ("/api/v1/works", "GET", False),
    ("/api/v1/teaching", "GET", False),
])
def test_core_paths(path, method, expected):
    from app.desk_api import core_route
    assert core_route(path, method) is expected


def test_rollback_is_only_for_a_compatible_locked_test_stack():
    from delivery.rollback import eligible
    source, target = "d"*64, "c"*64
    assert eligible("test", "locked", "0012", 1, source, target)
    for changes in (("demo", "locked", "0012", 1, source, target),
                    ("restore", "locked", "0012", 1, source, target),
                    ("test", "active", "0012", 1, source, target),
                    ("test", "locked", "0011", 1, source, target),
                    ("test", "locked", "0012", 2, source, target),
                    ("test", "locked", "0012", 1, target, target)):
        assert not eligible(*changes)


def test_logical_backup_number_race(tmp_path):
    from delivery.rehearsal import competition
    assert competition(tmp_path) == {"contenders": 2, "winners": 1}
    assert not list(tmp_path.iterdir())


def test_decline_before_heavy_action(monkeypatch):
    from delivery import scenarios
    sent = []
    def full(amount):
        assert amount == 512
        raise RuntimeError("storage or memory reserve reached")
    monkeypatch.setattr(build, "resources", full)
    with pytest.raises(RuntimeError, match="reserve"):
        scenarios.admit_retry(lambda: sent.append(1))
    assert sent == []
    monkeypatch.setattr(build, "resources", lambda _: {"available_mib": 4096})
    scenarios.admit_retry(lambda: sent.append(1))
    assert sent == [1]


def test_image_stages_the_same_text_from_windows_and_clean_git(tmp_path, monkeypatch):
    from delivery import image
    from app.local_runtime import check_release

    # Copy only the inputs the packager needs. No Git checkout or installed web assets required.
    src = tmp_path / "source"
    files = [ROOT / "backend/app" / (m + ".py") for m in image.MODULES]
    files.extend(ROOT / f for f in ("backend/app/bge_manifest.json", "backend/alembic.ini",
                                    "backend/migrations/env.py", "web/package-lock.json"))
    files.extend(p for p in (ROOT / "backend/migrations/versions").iterdir()
                 if p.suffix in (".py", ".sql"))
    for origin in files:
        dest = src / origin.relative_to(ROOT)
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(origin.read_bytes().replace(b"\r\n", b"\n"))
    dist = src / "web/dist"
    (dist / "assets").mkdir(parents=True)
    for name in ("index.html", "assets/index-test.js", "assets/index-test.css"):
        (dist / name).write_bytes(b"built\r\n")
    monkeypatch.setattr(build, "ROOT", src)
    first = image.application(tmp_path / "clean", dist)
    examples = ("backend/app/admissions.py", "backend/app/bge_manifest.json",
                "backend/migrations/versions/0005_search.sql", "backend/alembic.ini")
    for name in examples:
        p = src / name
        p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n", 1))
    staged = tmp_path / "windows"
    assert image.application(staged, dist) == first == check_release(staged)
    for name in examples:
        assert b"\r\n" in (src / name).read_bytes()
        assert (staged / name).read_bytes() == (tmp_path / "clean" / name).read_bytes()
    assert (staged / "web/dist/assets/index-test.js").read_bytes() == b"built\r\n"
    # Manifest verification on an existing release must remain byte-exact.
    (staged / examples[0]).write_bytes((src / examples[0]).read_bytes())
    with pytest.raises(ValueError, match="release file mismatch"):
        check_release(staged)
    with (src / examples[0]).open("ab") as f:
        f.write(b"\n# change\n")
    assert image.application(tmp_path / "modified", dist) != first
