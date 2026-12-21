"""Two independent material processes and controlled production. No model or channel requests."""

import os
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from uuid import uuid4

import pytest
from app import course_jobs, studio
from app.desk import MediaNotice, document
from app.materials import decide
from campaign_lab import local, make_job, permit, proof
from desk_lab import BASE, COOKIE
from sourcing_lab import (
    ROOT,
    Browser,
    brief,
    card,
    database,
    deployed,
    desk_db,
    draft,
    edit_payload,
    engine,
    file,
    materials,
    migrated,
    release,
    reporting,
    room,
    sample,
    scenario,
    search,
    serve,
    setup,
    source_db,
    vectors,
)
from sqlalchemy import text
from tests.course_sources import LESSONS, SOUNDS, boards
from tests.course_windows import COURSES


def sample_frames(name, run):
    if not run:
        return {}
    import json

    directory = ROOT / ".local" / run
    files = json.loads((directory / (name + "-complete.json")).read_text("utf8"))["outputs"]
    frames = {}
    for t, _ in LESSONS[name][1]:
        file = name + "-" + str(t) + ".png"
        value = (directory / file).read_bytes()
        assert sha256(value).hexdigest() == files[file]
        frames[t] = value
    return frames


def recording(name, job, recovery, run):
    length, shots, voices = LESSONS[name]
    slides = boards()
    selected = [(t, key) for t, key in shots if key not in ("intro", "practice", "blocked", "extra")]
    intervals = []
    for start, key in selected:
        end = next((t for t, _ in shots if t > start), length)
        slide = slides[key]
        intervals.append(studio.Scene(start, end, slide["title"], slide["note"], (slide["a"], slide["b"])))
    lines = tuple((t * 1000, t * 1000 + (3840, 4080)[i], SOUNDS[i][1]) for t, i in voices)
    clip = (ROOT / ".local" / run / (name + "-clean.mp4")).read_bytes() if run else None
    return studio.Source(
        name,
        job,
        recovery,
        COURSES[name],
        length,
        tuple(intervals),
        lines,
        sample_frames(name, run),
        ("unknown", "succeeded"),
        2500 if name == "V-01" else 480,
        2570 if name == "V-01" else 540,
        clip,
    )


def configure(c, desk, d, t):
    local(c)
    run = os.environ.get("APP858_COURSE_RUN")
    first = make_job(c, t, d, 7200, checksum=COURSES["V-01"])
    rec = d["recovery"]
    key = course_jobs.start(c, first, rec, 1)
    assert course_jobs.record(c, first, rec, key, "succeeded", "annotated-v1")
    second = desk.notices[0].job
    tracks = {name: recording(name, job, rec, run) for name, job in (("V-01", first), ("V-02", second))}
    recipes = {}
    master = uuid4()

    def recipe(fmt, aspect, rev, right):
        obj = master if fmt == "video" and aspect == "9:16" else uuid4()
        body = {
            "format": fmt,
            "aspect": aspect,
            "viewport": [0, 0, right, 540],
            "regions": [[410, 160, 960, 476]],
        }
        ref = document(c, desk, obj, "template", rev, body, module="02")
        r = studio.Recipe(ref, rev, fmt, aspect, tuple(body["viewport"]), tuple(map(tuple, body["regions"])))
        recipes[ref] = r
        return ref

    recipe("video", "9:16", 1, 720)
    portrait = recipe("video", "9:16", 2, 960)
    wide = recipe("video", "16:9", 1, 960)
    page = recipe("text", "3:4", 1, 960)
    slots = {}
    dependencies = {}
    for label, s in desk.slots.items():
        family = label.split("-")[0]
        slots[label] = replace(s, trial={"DY": portrait, "BL": wide}.get(family, page))
        dependencies[s.work] = tuple(k for k in tracks if k in s.packet.title)
    target = slots["DY-B"]
    editing, auth = permit(c, d, target.scope.version, "external_edit")
    job = studio.External(uuid4(), target.work, "DY-B-r1", "DY-B", editing, auth)
    settings = studio.Studio(tracks, recipes, dependencies, job)
    extra = set(recipes) | {desk.plan, job.product, first.task.task, second.task.task}
    assignments = dict(desk.assignments)
    role, duty, old = assignments[t.account]
    assignments[t.account] = role, duty, old | extra
    for slot in slots.values():
        for source in dependencies[slot.work]:
            clip = tracks[source].clip
            if clip:
                assert sha256(clip).hexdigest() == slot.packet.digest
    return replace(
        desk,
        slots=slots,
        studio=settings,
        assignments=assignments,
        notices=desk.notices + (MediaNotice("V-01", first, rec),),
    )


@pytest.fixture
def production(room, sample):
    desk, tokens, d = room
    with desk.engine.begin() as c:
        desk = configure(c, desk, d, sample[0])
    return desk, tokens, d


def listing(b):
    result = b.get("editor", "studio")
    assert result.status_code == 200
    info = result.json()
    b.csrf["editor"] = info["csrf"]
    return info


def accept(b, aspect, revision, approved=True, code=200):
    template = next(v for v in listing(b)["recipes"] if v["aspect"] == aspect and v["version"] == revision)
    cmd = {
        "expected_revision": template["revision"],
        "approved": approved,
        "profile": template["profile"],
        "reason": "已核横轴、主体、画幅和提示文字",
    }
    return b.post("editor", "studio/recipes/" + template["id"] + "/trials", cmd, code=code)


def item(b, name):
    return next(r for r in listing(b)["tracks"] if r["name"] == name)


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_jobs(production):
    desk, tokens, d = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert b.get("manager", "studio").status_code == 404
        snap = listing(b)
        assert len(snap["tracks"]) == 2 and snap["minutes"] == 165 and snap["extra"] == 0
        assert snap["ready"] == ["V-01"] and not snap["mixed"]
        first = item(b, "V-01")
        assert first["chapters"][0]["cuts"] == [2500, 2515, 2523, 2531]
        assert first["gap"] == [[2500, 2515]] and len(first["lines"]) == 3
        assert any(x["match"] == "similar" for x in snap["pairs"])
        assert any(x["match"] == "variant" for x in snap["pairs"])
        r = item(b, "V-02")
        assert len(r["lines"]) == 0 and r["state"] == "failed"
        path = "studio/tasks/" + r["id"] + "/"
        k = str(uuid4())
        with ThreadPoolExecutor(3) as pool:
            replies = list(
                pool.map(
                    lambda _: b.post(
                        "editor", path + "retry", {"expected_revision": r["revision"]}, code=(200, 409)
                    ),
                    range(3),
                )
            )
        assert sorted(replies) == [200, 409, 409]
        v = item(b, "V-02")
        lookup = {"expected_revision": v["revision"], "attempt": v["attempt"]}
        b.post("editor", path + "checks", dict(lookup, attempt=str(uuid4())), code=409)
        assert b.post("editor", path + "checks", lookup, k)["state"] == "unknown"
        assert b.post("editor", path + "checks", lookup, k)["replayed"]
        v = item(b, "V-02")
        b.post("editor", path + "retry", {"expected_revision": v["revision"]}, code=409)
        assert (
            b.post("editor", path + "checks", dict(lookup, expected_revision=v["revision"]))["state"]
            == "succeeded"
        )
        assert listing(b)["mixed"] and listing(b)["extra"] == 45
        v = item(b, "V-02")
        assert len(v["lines"]) == 2
        b.post("editor", path + "checks", dict(lookup, expected_revision=v["revision"]), code=409)
        with desk.engine.begin() as c:
            local(c)
            rec = desk.studio.tracks["V-02"]
            target = rec.job.task
            old = c.scalar(text("SELECT id FROM attempt WHERE step_id=:s AND try_no=1"), {"s": target.step})
            assert not course_jobs.record(c, rec.job, rec.recovery, old, "failed", "late")
            c.execute(
                text("INSERT INTO grant_revocation VALUES(:id,:ref,now())"),
                {"id": target.grant, "ref": d["permission"]},
            )
        assert len(listing(b)["tracks"]) == 1 and listing(b)["pairs"] == [] and not listing(b)["mixed"]
        assert b.get("editor", "operations/current", k).status_code == 404
        assert b.get("editor", path + "frames/480").status_code == 404
    print("AC06,07,09 two lesson clocks, 165+45, retry race, unknown, independent V-01, permission loss")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_trial_and_external(production):
    desk, tokens, _ = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        for name in ("讲义", "V-01", "V-02"):
            release(b, name)
        assert accept(b, "9:16", 1)["state"] == "cropped"
        assert accept(b, "16:9", 1)["state"] == "approved"
        brief(b, "BL-B")
        path, w = draft(b, "BL-B")
        assert b.post("editor", path + "submissions", edit_payload(w))["state"] == "review"
        brief(b, "BL-A")
        blocked, w = draft(b, "BL-A")
        b.post("editor", blocked + "submissions", edit_payload(w), code=409)
        brief(b, "XHS-A")
        article, w = draft(b, "XHS-A")
        b.post("editor", article + "submissions", edit_payload(w), code=409)
        assert accept(b, "3:4", 1)["state"] == "approved"
        b.post("editor", article + "submissions", edit_payload(w))
        brief(b, "DY-B")
        path, w = draft(b, "DY-B")
        b.post("editor", path + "submissions", edit_payload(w), code=409)
        assert accept(b, "9:16", 2)["state"] == "approved"
        accept(b, "9:16", 2, code=409)
        job = desk.studio.external
        target = "studio/products/" + str(job.product) + "/"
        out = b.post("editor", target + "packages", edit_payload(w))
        assert out["state"] == "packaged"
        video = desk.slots["DY-B"].releases["DY-B"].video
        content = b64encode(video).decode() if video else None
        package = {"expected_revision": 1, "manifest": out["resource_id"], "content": content}
        b.post("editor", target + "returns", dict(package, content="YQ=="), code=409)
        b.post("editor", target + "returns", dict(package, manifest=str(uuid4())), code=409)
        if video:
            b.post("editor", target + "returns", dict(package, content=None), code=409)
        with ThreadPoolExecutor(2) as pool:
            accepted = list(pool.map(lambda _: b.post("editor", target + "returns", package), range(2)))
        assert {r["state"] for r in accepted} == {"returned_file", "duplicate"}
        assert len({r["resource_id"] for r in accepted}) == 1
        w = b.read(slot="DY-B")
        assert w["revision"] == 2 and w["content"]["release"] == "DY-B" and w["complete"]
        b.post("editor", path + "submissions", edit_payload(w))
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(text("SELECT count(*) FROM media_version WHERE product_id=:p"), {"p": job.product})
                == 2
            )
            assert (
                str(c.scalar(text("SELECT media_id FROM edition WHERE work_id=:work"), {"work": job.work}))
                == accepted[0]["resource_id"]
            )
    print(
        "AC08 approved chart and landscape, crop hold, fixed template, external edit twice, new version submitted"
    )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_production_ui(production, channel):
    desk, tokens, _ = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-01")
        brief(b, "DY-B")
        draft(b, "DY-B")
        scenario(client, tokens, channel, "studio", ["editor"])
        first = desk.studio.tracks["V-02"]
        assert item(b, "V-02")["tries"] == 2 and item(b, "V-02")["state"] == "succeeded"
        assert b.read(slot="DY-B")["state"] == "review"
        assert b.get("reviewer", f"studio/tasks/{first.job.task.task}/frames/480").status_code == 404


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_mixed_timeline(production):
    desk, tokens, d = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        first, second = listing(b)["tracks"]

        def payload(v):
            return {"task": v["id"], "expected_revision": v["revision"]}

        path = "studio/sequences"
        initial = {"sources": [payload(first), payload(second)]}
        b.post("editor", path, initial, code=409)
        key = str(uuid4())
        single = b.post("editor", path, {"sources": [payload(first)]}, key)
        source = listing(b)["sequences"][0]
        assert source["duration"] == 70 and source["id"] == single["resource_id"]
        single_url = path + "/" + source["id"] + "/0"
        assert b.get("reviewer", single_url).status_code == 404
        route = "studio/tasks/" + second["id"] + "/"
        b.post("editor", route + "retry", {"expected_revision": second["revision"]})
        for _ in range(2):
            state = item(b, "V-02")
            b.post(
                "editor",
                route + "checks",
                {"expected_revision": state["revision"], "attempt": state["attempt"]},
            )
        b.post("editor", path, initial, code=409)
        latest = item(b, "V-02")
        mixed = {"sources": [payload(first), payload(latest)]}
        mixed_key = str(uuid4())
        receipt = b.post("editor", path, mixed, mixed_key)
        assert b.post("editor", path, mixed)["resource_id"] == receipt["resource_id"]
        assert len(listing(b)["sequences"]) == 2
        assert b.post("editor", path, {"sources": [payload(first)]})["state"] == "reused"
        assert listing(b)["sequences"][0]["id"] == source["id"]
        b.post("editor", path, {"sources": [payload(first)] * 2}, code=409)
        url = path + "/" + receipt["resource_id"] + "/"

        def partial():
            return client.get(
                BASE + url + "0", headers={"cookie": COOKIE + "=" + tokens["editor"], "range": "bytes=8-15"}
            )

        if os.environ.get("APP858_COURSE_RUN"):
            fragment = partial()
            assert fragment.status_code == 206 and fragment.content == desk.studio.tracks["V-01"].clip[8:16]
            for i, name in enumerate(("V-01", "V-02")):
                assert b.get("editor", url + str(i)).content == desk.studio.tracks[name].clip
        with desk.engine.begin() as c:
            target = desk.studio.tracks["V-02"].job.task
            c.execute(
                text("INSERT INTO p032_v1.grant_revocation VALUES(:grant,:proof,now())"),
                {"grant": target.grant, "proof": d["permission"]},
            )
        assert b.get("editor", url + "0").status_code == 404
        assert partial().status_code == 404
        assert b.get("editor", "operations/current", mixed_key).status_code == 404
        assert b.get("editor", "operations/current", key).status_code == 200
        assert listing(b)["sequences"] == [source]
        if os.environ.get("APP858_COURSE_RUN"):
            assert b.get("editor", single_url).status_code == 200
    print("AC09 mixed body, old receipt, new lookup denied after source loss. Single track survives.")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("withdraw", [True, False])
def test_external_expiry_and_rollback(production, withdraw):
    desk, tokens, d = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-01")
        brief(b, "DY-B")
        path, w = draft(b, "DY-B")
        accept(b, "9:16", 2)
        job = desk.studio.external
        target = "studio/products/" + str(job.product) + "/"
        key = str(uuid4())
        out = b.post("editor", target + "packages", edit_payload(w), key)
        video = desk.slots["DY-B"].releases["DY-B"].video
        package = {
            "expected_revision": 1,
            "manifest": out["resource_id"],
            "content": b64encode(video).decode() if video else None,
        }
        assert "private test" not in str(
            b.post("editor", target + "returns", dict(package, content={"oops": "private test"}), code=422)
        )
        b.post("reviewer", target + "returns", package, code=404)
        b.post("editor", path + "drafts", dict(edit_payload(w), patch={"title": "改稿后清单失效"}))
        b.post("editor", target + "returns", package, code=409)
        assert listing(b)["external"]["stale"] and not listing(b)["external"]["manifest"]
        changed = b.read(slot="DY-B")
        second = b.post("editor", target + "packages", edit_payload(changed))
        assert second["revision"] == 2 and second["resource_id"] != out["resource_id"]
        b.post("editor", target + "packages", edit_payload(changed), code=409)
        b.post("editor", target + "returns", package, code=409)
        package["manifest"] = second["resource_id"]
        if not withdraw:
            assert b.post("editor", target + "returns", package)["state"] == "returned_file"
            v = b.read(slot="DY-B")
            assert v["revision"] == 3 and v["content"]["title"] == "改稿后清单失效"
            assert b.post("editor", target + "returns", package)["state"] == "duplicate"
            b.post("editor", path + "submissions", edit_payload(v))
            print("AC08 new manifest preserves the changed title and reuses one approved clip")
            return
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(text("SELECT count(*) FROM media_version WHERE product_id=:id"), {"id": job.product})
                == 1
            )
            decide(
                c,
                job.scope,
                expected=1,
                allow=False,
                person=d["person"],
                reason=proof(c, d, "permit_reason", job.permit.scope),
                scan=proof(c, d, "suspension_scan", job.permit.scope),
            )
        assert listing(b)["external"] is None
        assert b.get("editor", "operations/current", key).status_code == 404
        b.post("editor", target + "returns", package, code=409)
        with desk.engine.begin() as c:
            local(c)
            decide(
                c,
                job.scope,
                expected=2,
                allow=True,
                person=d["person"],
                reason=proof(c, d, "permit_reason", job.permit.scope),
            )
        assert listing(b)["external"] is None
        assert b.get("editor", "operations/current", key).status_code == 404
        b.post("editor", target + "returns", package, code=409)
    print("AC08 invalid payload redaction, stale draft rollback, edit revoked, obsolete package blocked")

def _next_progress(lines, expected):
    import json

    frame = {}
    for line in lines:
        if line.startswith(":"):
            continue
        if not line and frame:
            break
        if line:
            key, value = line.split(": ", 1)
            frame[key] = value
    assert frame["event"] == expected
    data = json.loads(frame["data"])
    if expected == "access.lost":
        assert not data and "id" not in frame
    else:
        assert set(data) == {"task_id", "revision", "cursor"}
        assert frame["id"] == data["cursor"]
    return data


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_progress_hints_recheck_and_do_not_replay(production):
    desk, tokens, d = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        source = item(b, "V-02")
        task = source["id"]
        uri = f"tasks/{task}/"
        headers = {"cookie": COOKIE + "=" + tokens["editor"]}
        assert b.get("reviewer", uri + "progress").status_code == 404
        assert client.get(BASE + uri + "progress").status_code == 401
        initial = b.get("editor", uri + "progress")
        assert initial.status_code == 200
        assert initial.json()["cursor"] == source["progress"]
        with client.stream("GET", BASE + uri + "events", headers=headers) as stream:
            assert stream.status_code == 200 and "text/event-stream" in stream.headers["content-type"]
            assert "no-store" in stream.headers["cache-control"]
            lines = stream.iter_lines()
            received = _next_progress(lines, "task.ready")
            assert received == initial.json()
            assert desk.engine.pool.checkedout() == 0
            b.post("editor", "studio/" + uri + "retry", {"expected_revision": source["revision"]})
            updated = _next_progress(lines, "task.changed")
            assert updated["revision"] == source["revision"] + 1
            assert updated == b.get("editor", uri + "progress").json()
        latest = item(b, "V-02")
        assert latest["tries"] == 2
        b.post("editor", "studio/" + uri + "checks",
               {"attempt": latest["attempt"], "expected_revision": latest["revision"]})
        # Disconnect across a change. Never replay an old payload based on this header.
        stale = dict(headers, **{"Last-Event-ID": received["cursor"]})
        with client.stream("GET", BASE + uri + "events", headers=stale) as stream:
            lines = stream.iter_lines()
            current = _next_progress(lines, "task.ready")
            assert current["revision"] > updated["revision"]
            assert item(b, "V-02")["tries"] == 2
            with desk.engine.begin() as c:
                job = desk.studio.tracks["V-02"].job.task
                c.execute(text("INSERT INTO p032_v1.grant_revocation VALUES(:grant,:proof,now())"),
                          {"grant": job.grant, "proof": d["permission"]})
            _next_progress(lines, "access.lost")
            assert list(lines) == []
        assert client.get(BASE + uri + "events", headers=stale).status_code == 404
        assert b.get("editor", uri + "progress").status_code == 404
        assert [t["name"] for t in listing(b)["tracks"]] == ["V-01"]


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_work_progress_detects_same_revision_and_stops_on_withdrawal(production):
    desk, tokens, d = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-01")
        brief(b, "DY-B")
        path, work = draft(b, "DY-B")
        url = "tasks/" + work["work"] + "/"
        headers = {"cookie": COOKIE + "=" + tokens["editor"]}
        assert b.get("reviewer", url + "progress").status_code == 404
        with client.stream("GET", BASE + url + "events", headers=headers) as stream:
            assert stream.status_code == 200
            lines = stream.iter_lines()
            earlier = _next_progress(lines, "task.ready")
            assert earlier["cursor"] == work["progress"]
            b.post("editor", path + "suggestions", edit_payload(work))
            later = _next_progress(lines, "task.changed")
            assert later["revision"] == earlier["revision"] and earlier["cursor"] != later["cursor"]
            assert b.read(slot="DY-B")["progress"] == later["cursor"]
            with desk.engine.begin() as c:
                local(c)
                p = desk.slots["DY-B"].packet
                decide(c, p.scope, expected=1, allow=False, person=d["person"],
                       reason=proof(c, d, "permit_reason", p.target.scope),
                       scan=proof(c, d, "suspension_scan", p.target.scope))
            _next_progress(lines, "access.lost")
            assert list(lines) == []
        assert b.get("editor", url + "progress").status_code == 404
        assert "progress" not in b.read(slot="DY-B")

@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_progress_ui(production, channel, tmp_path, monkeypatch):
    import time

    desk, tokens, d = production
    signal = tmp_path / "observer-ready"
    monkeypatch.setenv("LAB_SIGNAL", str(signal))
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-01")
        brief(b, "DY-B")
        draft(b, "DY-B")
        with ThreadPoolExecutor(1) as pool:
            run = pool.submit(scenario, client, tokens, channel, "progress", ["editor"])
            def wait_for(file):
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and not file.exists() and not run.done():
                    time.sleep(0.1)
                if run.done():
                    run.result()
                assert file.is_file()

            wait_for(signal.with_suffix(".work"))
            with desk.engine.begin() as c:
                local(c)
                p = desk.slots["DY-B"].packet
                decide(c, p.scope, expected=1, allow=False, person=d["person"],
                       reason=proof(c, d, "permit_reason", p.target.scope),
                       scan=proof(c, d, "suspension_scan", p.target.scope))
            wait_for(signal)
            with desk.engine.begin() as c:
                job = desk.studio.tracks["V-02"].job.task
                c.execute(text("INSERT INTO p032_v1.grant_revocation VALUES(:grant,:proof,now())"),
                          {"grant": job.grant, "proof": d["permission"]})
            run.result()
        assert [t["name"] for t in listing(b)["tracks"]] == ["V-01"]


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("mode", ["progress", "events"])
def test_lost_grant_between_checks_stops_without_server_error(production, monkeypatch, mode):
    """Even a revoker that fails to serialize on the parent grant cannot trigger a 500."""
    desk, tokens, d = production
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        task = item(b, "V-02")["id"]
        path = f"tasks/{task}/{mode}"
        real = studio.source_allowed
        calls = []

        def interrupt(c, room, actor, source, account):
            authorized = real(c, room, actor, source, account)
            calls.append(authorized)
            if len(calls) == (1 if mode == "progress" else 2):
                # A legacy writer appends between the first gate and the fresh snapshot.
                with desk.engine.begin() as other:
                    other.execute(text("SET LOCAL lock_timeout='1s'"))
                    other.execute(text("INSERT INTO p032_v1.grant_revocation VALUES(:id,:ref,now())"),
                                  {"id": source.job.task.grant, "ref": d["permission"]})
            return authorized

        with monkeypatch.context() as gate:
            gate.setattr(studio, "source_allowed", interrupt)
            if mode == "progress":
                assert b.get("editor", path).status_code == 404
                assert calls == [True]
            else:
                with client.stream("GET", BASE + path, headers={"cookie": COOKIE + "=" + tokens["editor"]}) as stream:
                    assert stream.status_code == 200
                    assert list(stream.iter_lines()) == ["event: access.lost", "data: {}", ""]
                assert calls == [True, True]
        assert b.get("editor", path).status_code == 404
        assert [row["name"] for row in listing(b)["tracks"]] == ["V-01"]
