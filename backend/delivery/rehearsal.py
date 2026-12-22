"""Offline, one-operation-at-a-time lab. Run from the project root via scripts/local-delivery.ps1."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic
import traceback
from uuid import uuid4

from . import archives as ar, build, desktop, docker, faults, image, playback, reconcile as rec
from . import recovery, rollback, scenarios as flow, seed, tls
from .stack import ensure, installation

RUNS = build.LOCAL / "delivery-runs"


def stamp():
    return datetime.now(timezone.utc)


class Journal:
    """Only aggregate, synthetic outcomes. The control list and the backup files are separate."""

    def __init__(self, directory, mode, release):
        self.path = ar.safe(directory)
        self.start = monotonic()
        self.details = dict(mode=mode, started=stamp().isoformat(), release=release, checks={})
        self.shots = directory / "shots"
        self.shots.mkdir()

    def put(self, label, value):
        checks = self.details["checks"]
        ensure(label not in checks, "repeated stage")
        row = dict(elapsed=round(monotonic() - self.start, 3), at=stamp().isoformat(), data=value)
        checks[label] = row
        with (self.path / "steps.jsonl").open("ab") as f:
            f.write(rec.canonical({label: row}) + b"\n")
        print(label, row["elapsed"], flush=True)

    def finish(self):
        self.put("closed", build.resources(1))
        raw = rec.canonical(self.details)
        ar.write(self.path / "report.json", raw)
        print("complete", self.path.name, sha256(raw).hexdigest(), flush=True)


def competition(parent):
    with TemporaryDirectory(dir=parent) as root:
        barrier = Barrier(2)

        def contend(_):
            barrier.wait(timeout=5)
            try:
                with ar.reserve(Path(root), "pair01") as folder:
                    ar.write(folder / "proof", b"winner")
                    return 1
            except FileExistsError:
                return 0

        with ThreadPoolExecutor(2) as jobs:
            winners = sum(jobs.map(contend, (1, 2)))
        ensure(winners == 1 and (Path(root) / "pair01/proof").read_bytes() == b"winner",
               "inconsistent backup lock")
        return dict(contenders=2, winners=winners)


def trial(pair, root, release, source):
    with TemporaryDirectory(dir=root) as tmp, installation(release, "restore") as target:
        ensure(target.name != source.name and target.engine is not source.engine, "shared environment")
        dest = Path(tmp) / "trial"
        sc = ar.restore(target, pair, dest)
        faults.reject(lambda: target.phase("locked", "active"))
        faults.reject(lambda: target.phase("locked", "core"))
        ensure(not sc.tokens and rec.summary(rec.snapshot(target)) == pair.contents["state"],
               "unverified restore")
        expected = pair.contents["media"]["works"]
        file = dest / "works" / "DY-B.mp4"
        original = file.read_bytes()
        concealed = dest / "removed.mp4"
        file.rename(concealed)
        faults.reject(lambda: ar.verify_set(dest / "works", expected))
        ar.write(file, bytes([original[0] ^ 1]) + original[1:])
        faults.reject(lambda: ar.verify_set(dest / "works", expected))
        pair.verify()
        return dict(state=pair.contents["state"], digest=pair.digest, point=pair.contents["point"],
                    missing_denied=True, changed_denied=True, closed=True, blobs=len(sc.blobs))


def collect(stack, scene, b, gap, path, signed, jobs, prepared, before, pair, record):
    jobs.append(seed.unknown_call(stack, started=True, prepared=prepared))
    request, ticket, indexed = jobs[-1]
    ensure(str(ticket.call) not in {i["id"] for i in before["model_call"].values()},
           "expected a call after the recovery point")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        seed.material_lab.change(c, request.job.brief.sources[0].scope, indexed[2], 1, False)
    flow.gap_actions(b, gap, path, signed)
    stack.phase("active", "locked")
    faults.unavailable(b.client)
    after = rec.snapshot(stack)
    proof = rec.evidence(before, after, pair.digest)
    control = recovery.Control(pair.digest, rec.fingerprint(proof), proof["target"], stamp(),
                               recovery.identifiers(after, "model_call"), recovery.identifiers(after, "operation"))
    folder = record.path / "controls"
    folder.mkdir()
    ar.write(folder / "gap.json", rec.canonical(proof))
    data = Counter(item["table"] for item in proof["items"])
    ensure(data["permit_decision"] == 3 and data["ledger_entry"] == data["delivery"] == data["grade_sign"]
           == data["paper_receipt"] == data["model_call"] == 1 and data["thread_control"] == 2,
           "gap cases missing")
    record.put("cutoff", dict(tables=data, facts=len(proof["items"]), digest=control.gap, target=control.end,
                              calls=len(control.calls), at=control.at.isoformat()))
    return control


def produce(record, cert, version):
    inventories = ar.inputs()
    record.put("inputs", {k: dict(count=len(v), size=sum(n for n, _ in v.values()))
                          for k, v in inventories.items()})
    record.put("competition", competition(record.path))
    pairs = []
    with installation(version, "demo") as source:
        source.migrate()
        scene = seed.seed(source, course=ar.GROUPS["works"][0])
        jobs = [seed.unknown_call(source, started=started) for started in (False, True)]
        prepared = seed.prepare_call(source)
        source.boot("worker")
        with flow.start(source, scene, cert) as c:
            faults.heartbeat(source)
            b = flow.Browser(c, scene.tokens)
            flow.prepare(b)
            for channel, action in (("chrome", "edit"), ("msedge", "approve")):
                record.put(action, desktop.run(source, scene, cert, record.shots, channel, action))
            path, signed = flow.dy_review(b)
            flow.first_enrollment(b)
            for number in ("pair01", "pair02"):
                freeze = monotonic()
                source.phase("active", "locked")
                faults.unavailable(c)
                pair, before = ar.backup(source, scene, record.path, number, inventories)
                proof = trial(pair, record.path, version, source)
                source.phase("locked", "active")
                flow.check_ready(c)
                proof["stopped_seconds"] = round(monotonic() - freeze, 3)
                record.put(number, proof)
                pairs.append(pair)
                if number == "pair01":
                    gap = flow.before_gap(b, scene.desk, signed)
            ensure(pairs[0].digest != pair.digest and pairs[0].contents["state"]["rows"]
                   < pair.contents["state"]["rows"], "second generation unchanged")
            pairs[0].verify()
            control = collect(source, scene, b, gap, path, signed, jobs, prepared, before, pair, record)
            record.put("source_logs", faults.logs(source, scene, c))
            point = datetime.fromisoformat(pair.contents["point"])
            clock = stamp()
            lost = (clock - point).total_seconds()
            ensure(0 <= lost <= 4 * 3600, "recovery point out of range")
            record.put("fault", dict(rpo_seconds=round(lost, 3), local_db_lost=True,
                                     at=clock.isoformat(), isolated_writes=True))
            started = monotonic()
    record.put("isolated", dict(source_removed=True))
    return pair, gap, control, scene.tokens, jobs, started


def negative_checks(target, scene, pair, raw, control):
    faults.reject(lambda: target.phase("locked", "active"))
    faults.reject(lambda: target.phase("locked", "core"))
    faults.reject(lambda: recovery.authorize(target, scene, pair, None))
    faults.reject(lambda: recovery.authorize(target, scene, pair, control))
    faults.reject(lambda: rec.reconcile(target, pair, raw[:-1], control.gap))
    original = rec.snapshot(target)
    # An incomplete synthetic set with an internally valid checksum must still roll back.
    proof = json.loads(raw)
    proof["items"] = [r for r in proof["items"] if r["table"] != "audit_record"]
    incomplete = rec.canonical(proof)
    faults.reject(lambda: rec.reconcile(target, pair, incomplete, sha256(incomplete).hexdigest()))
    ensure(rec.snapshot(target) == original, "partial gap was committed")
    return dict(missing_control=True, unverified_cutoff=True, incomplete_rollback=True, direct_open_denied=True)


def recover(record, cert, version, source):
    pair, gap, control, previous, jobs, start = source
    elapsed = lambda: round(monotonic() - start, 3)
    with TemporaryDirectory(dir=record.path) as tmp, installation(version, "restore") as target:
        destination = Path(tmp) / "recovered"
        scene = ar.restore(target, pair, destination)
        record.put("technical", dict(seconds=elapsed(), digest=pair.digest, server=target.server,
                                     restored=rec.summary(rec.snapshot(target)), blobs=len(scene.blobs)))
        raw = ar.safe(record.path / "controls/gap.json").read_bytes()
        record.put("negative", negative_checks(target, scene, pair, raw, control))
        passes = [rec.reconcile(target, pair, raw, control.gap) for _ in range(2)]
        ensure(passes == ["reconciled", "already_reconciled"], "gap replay is not idempotent")
        record.put("reconcile", dict(passes=passes, state=rec.summary(rec.snapshot(target))))
        result = recovery.authorize(target, scene, pair, control)
        ensure(result["new_batch"] and result["attempts_frozen"] >= len(jobs), "unsafe recovery batch")
        result.update(held=recovery.verify_holds(target, jobs), seconds=elapsed())
        record.put("permission", result)
        target.boot("worker")
        with flow.start(target, scene, cert, "core") as c:
            b = flow.Browser(c, scene.tokens)
            faults.reject(lambda: target.phase("core", "active"))
            manual = recovery.core(target, b, gap, previous, scene.desk)
            manual["seconds"] = elapsed()
            ensure(manual["seconds"] <= 3600, "manual recovery late")
            record.put("core", manual)
            record.put("cash", desktop.run(target, scene, cert, record.shots, "msedge", "cash"))
            target.phase("core", "active")
            flow.check_ready(c)
            faults.heartbeat(target)
            task = seed.enqueue(target)
            faults.wait_for(lambda: faults.probe(target, task) == ("succeeded", 3, 1), timeout=18)
            record.put("active", recovery.check_active(target, b, gap, previous, jobs, scene.desk))
            record.put("refresh", faults.sse_reconnect(b))
            record.put("decode", playback.inspect(destination))
            for channel in ("chrome", "msedge"):
                record.put(channel, desktop.run(target, scene, cert, record.shots, channel, "recovery"))
            record.put("class", desktop.run(target, scene, cert, record.shots, "chrome", "class"))
            record.put("logs", faults.logs(target, scene, c))
            target.phase("active", "locked")
            faults.unavailable(c)
            pair.verify()
            record.put("media", dict(seconds=elapsed(), file_count=sum(map(len, pair.contents["media"].values())),
                                     held=recovery.verify_holds(target, jobs)))
            ensure(elapsed() <= 7200, "media recovery late")


def smoke(record, cert, version):
    with installation(version, "test") as stack:
        stack.migrate(inject=True)
        scene = seed.seed(stack)
        faults.reject(lambda: seed.seed(stack))
        record.put("migration", dict(server=stack.server, fk=314, revision="0012", rollback=True, reseed_denied=True))
        for name, details in faults.metadata_check(stack, scene, cert):
            record.put(name, details)
        record.put("rollback", rollback.roundtrip(stack, scene, cert))
        before = rollback.business(stack)
        reset(record, cert, version, scene.tokens, independent=stack)
        ensure(before == rollback.business(stack), "reset touched the test installation")
        record.put("separation", dict(cross_connections_denied=2, test_unchanged=True))


def reset(record, cert, version, previous, independent=None):
    # A clean start in another isolated project, not a rollback of the restored environment.
    with installation(version, "demo") as stack:
        if independent:
            with independent.engine.begin() as test_db, stack.engine.begin() as demo_db:
                faults.reject(lambda: independent.verify_owner(demo_db))
                faults.reject(lambda: stack.verify_owner(test_db))
        stack.migrate()
        sc = seed.seed(stack)
        with flow.start(stack, sc, cert) as c:
            ensure(flow.Browser(c, previous).get("editor").status_code in (401, 404), "old cookie accepted")
            b = flow.Browser(c, sc.tokens)
            ensure(b.read()["state"] == "blocked" and not flow.market.item(b, "M01")["enrolled"],
                   "reset must require fresh authorization")
            flow.release(b, "讲义")
            ensure(b.read()["state"] == "new", "fresh approval did not restore access")
            for table in ("ledger_entry", "delivery", "paper_receipt", "grade_sign", "model_call"):
                ensure(not faults.statement(stack, "SELECT count(*) FROM p032_v1." + table), "reset left rows")
            stack.phase("active", "locked")
        record.put("reset", dict(new_installation=True, previous_cookie_denied=True, approval_required=True,
                                 ledger=0, papers=0,
                                 signed=0, deliveries=0, calls=0))


def exercise(mode, record, cert, version):
    record.put("start", dict(resources=build.resources(640), server=docker.call("version", "--format",
                           "{{.Server.Version}}"), compose=docker.call("compose", "version", "--short"),
                           image=image.verify(image.reference(version), version, image.inspect_base())))
    if mode == "smoke":
        smoke(record, cert, version)
    else:
        playback.executable()
        source = produce(record, cert, version)
        recover(record, cert, version, source)
        reset(record, cert, version, source[3])


def main(mode):
    ensure(__debug__, "run without Python optimization")
    os.environ["APP858_ENV"] = "test"
    docker.local_only()
    ar.safe(build.LOCAL)
    RUNS.mkdir(exist_ok=True)
    ar.safe(RUNS)
    version = image.release_id()
    target = RUNS / (mode + "-" + stamp().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8])
    target.mkdir()
    record = Journal(target, mode, version)
    print("run", target.name, flush=True)
    with tls.loopback_certificate(target) as cert:
        exercise(mode, record, cert, version)
    record.finish()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["smoke", "rehearse"])
    try:
        main(parser.parse_args().mode)
    except Exception as error:
        # Do not let SQL, driver output, cookies, private paths or browser traces escape to the terminal.
        print("stopped", type(error).__name__, getattr(getattr(error, "orig", error), "sqlstate", None))
        for frame in traceback.extract_tb(error.__traceback__):
            if Path(frame.filename).resolve().is_relative_to(build.ROOT / "backend") and ".venv" not in frame.filename:
                print(Path(frame.filename).name, frame.lineno, frame.name)
        if type(error) in {ValueError, RuntimeError, TimeoutError} and re.fullmatch("[a-zA-Z -]{3,96}", str(error)):
            print(str(error))
        sys.exit(1)
