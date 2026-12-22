"""Synthetic, local-only workflow checks, performed through the real HTTPS entry point."""

from __future__ import annotations

import ssl
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

import httpx

from . import build, seed
from .stack import ensure, wait_for

import rights_lab as rights
import teaching_lab as school
from desk_lab import Browser as Browser, payload
from sourcing_lab import brief, draft, edit_payload, release

studio = seed.studio_lab
market = seed.reception_lab
READY = "/api/v1/health/ready"
LIVE = "/api/v1/health/live"


def client(stack, certificate):
    return httpx.Client(base_url=stack.origin, verify=ssl.create_default_context(cafile=str(certificate[0])),
                        trust_env=False, timeout=10, follow_redirects=False)


def alive(c):
    try:
        return c.get(LIVE).status_code == 200
    except httpx.TransportError:
        return False


@contextmanager
def start(stack, scene, certificate, phase="active"):
    stack.boot("api", certificate=certificate, raw=scene.raw, blobs=scene.blobs)
    with client(stack, certificate) as c:
        wait_for(lambda: alive(c), timeout=16)
        ensure(c.get(READY).status_code == 503, "locked deployment must not be ready")
        if phase:
            stack.phase("locked", phase)
            check_ready(c)
        yield c


def check_ready(c):
    ready = c.get(READY)
    ensure(ready.status_code == 200 and ready.json().get("revision") == "0012", "API is not ready")


def admit_retry(send, *, space_limit=None):
    current = build.resources(512)
    if space_limit is not None:
        limited = {k: min(v, space_limit.get(k, v)) for k, v in current["free_gib"].items()}
        if not build.capacity(limited, current["available_mib"], 512):
            raise RuntimeError("insufficient staging space")
    return send()


def prepare(b, *, space_limit=None):
    view = studio.listing(b)
    ensure(view["ready"] == ["V-01"] and view["extra"] == 0, "wrong source checkpoint")
    second = studio.item(b, "V-02")
    target = "studio/tasks/" + second["id"] + "/"
    admit_retry(lambda: b.post("editor", target + "retry", {"expected_revision": second["revision"]}),
                space_limit=space_limit)
    for outcome in ("unknown", "succeeded"):
        v = studio.item(b, "V-02")
        result = b.post("editor", target + "checks", dict(attempt=v["attempt"], expected_revision=v["revision"]))
        ensure(result["state"] == outcome, "wrong original job")
        if outcome == "unknown":
            b.post("editor", target + "retry", {"expected_revision": studio.item(b, "V-02")["revision"]}, code=409)
    ensure(studio.listing(b)["extra"] == 45, "unrelated source repeated")
    for aspect, version, state in [("3:4", 1, "approved"), ("9:16", 1, "cropped"),
                                    ("9:16", 2, "approved"), ("16:9", 1, "approved")]:
        ensure(studio.accept(b, aspect, version)["state"] == state, "template trial failed")
    for source in ("讲义", "V-01", "V-02"):
        release(b, source)


def first_enrollment(b):
    row = market.rows(b)["M01"]
    market.register(b, row)
    b.post("admissions", market.url(row, "enroll"), market.reason())
    ensure(market.cash(b, row, "P01", 50000)["state"] == "accept", "first payment missing")


def dy_review(b):
    brief(b, "DY-B")
    path, old = draft(b, "DY-B")
    ensure(old["assessment"]["issues"][0]["code"] == "condition", "missing known counterexample")
    b.post("editor", path + "submissions", edit_payload(old))
    row = b.read("reviewer", "DY-B")
    b.post("reviewer", path + "reviews", dict(payload(row), accepted=True, position="开头", reason="缺条件"), code=409)
    b.post("reviewer", path + "reviews", dict(payload(row), accepted=False, position="开头", reason="补齐等宽条件"))
    b.post("editor", path + "drafts", dict(edit_payload(old), patch={"release": "DY-B"}))
    fixed = b.read(slot="DY-B")
    ensure(fixed["draft"] != old["draft"] and fixed["complete"], "revision not replaced")
    b.post("editor", path + "submissions", edit_payload(fixed))
    current = b.read("reviewer", "DY-B")
    b.post("reviewer", path + "reviews", dict(payload(current), accepted=True, position="开头", reason="条件齐全"))
    signed = b.read("reviewer", "DY-B")
    ensure(signed["state"] == "signed" and not signed["delivery"], "signing must not dispatch")
    return path, signed


def preview(row):
    return "works/" + row["work"] + "/preview/" + row["draft"]


def before_gap(b, room, signed):
    for label in room.slots:
        if label in {"DY-B", "XHS-A"}:
            continue
        rights.send(b, label)
        if label == "BL-B":
            ensure(rights.check(b, label) == "unknown", "unresolved receipt disappeared")
        else:
            ensure(rights.check(b, label) == "confirmed", "expected confirmed publication")
    old = preview(b.read(slot="BL-A"))
    retained = preview(signed)
    for label, link in (("BL-A", old), ("DY-B", retained)):
        result = b.get("editor", link)
        ensure(result.status_code == 200 and sha256(result.content).hexdigest()
               == room.slots[label].releases[label].digest, "signed clip not served")
    guard = school.view(b)
    page = school.material_path(guard, "recording")
    ensure(b.get("alice", page).status_code == 200, "expected authorized teaching clip")
    answer = school.ask(b)["resource_id"]
    school.send(b, answer)
    return dict(old=old, retained=retained, page=page, answer=answer, guard=guard)


def gap_actions(b, gap, path, signed):
    row = market.rows(b)["M01"]
    gap["payment_key"] = str(uuid4())
    second = b.post("cashier", market.url(row, "post"), {"number": "P02", "cents": 148000}, gap["payment_key"])
    gap["payment_op"] = second["operation_id"]
    ensure(second["state"] == "accept", "missing second payment")
    key = str(uuid4())
    data = dict(payload(signed), approval=signed["approval"])
    result = b.post("reviewer", path + "deliveries", data, key, 202)
    ensure(rights.check(b, "DY-B") == "confirmed", "wrong channel receipt")
    gap.update(dispatch=key, body=data, operation=result["operation_id"], path=path)
    school.teach(b, gap["guard"], "takeovers")
    school.send(b, gap["answer"], 1, code=409)
    school.teach(b, school.view(b), "handbacks")
    school.send(b, gap["answer"], 1, code=409)
    school.schedule(b)
    exam = school.view(b)
    gap["receipt_path"] = "exam-attempts/" + exam["paper"]["id"] + "/receipt"
    gap["receipt"] = school.submit(b)["resource_id"]
    school.close_exam(b)
    gap["grade"] = school.grade(b)["resource_id"]
    school.suspend(b, "recording")
    rights.stop(b, "V-02")
    ensure(b.get("editor", gap["old"]).status_code == 404, "old public approval still visible")
    ensure(b.get("alice", gap["page"]).status_code == 404, "old class video still visible")
    return gap
