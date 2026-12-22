"""Two-generation, stopped-write database + media packages for the isolated synthetic lab."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from uuid import UUID

from app import bundle
from . import build
from .reconcile import canonical, fingerprint, snapshot, summary
from .seed import Scene
from .stack import CHECKPOINT, REVISION, ensure

GROUPS = {
    "source": ("p07-source", "d4ff67d2a019b33a24a348a9fd10a82e466ccb759d1a15e9e8e6e14665e05b0e"),
    "works": ("p07-p08-03-full", "77c108da5edb2c544497ca92d6dbf939ecbb93a1bbb1fa3fa5ea45277bd6ec31"),
}


def safe(path):
    ensure(path.resolve(strict=True) == path.absolute() and not path.is_symlink() and not path.is_junction(),
           "unexpected link or redirection")
    return path


def inventory(folder):
    checked = {}
    for p in safe(folder).iterdir():
        ensure(safe(p).is_file() and re.fullmatch("[a-zA-Z0-9._-]+", p.name), "unexpected media entry")
        with p.open("rb") as stream:
            checked[p.name] = [p.stat().st_size, file_digest(stream, "sha256").hexdigest()]
    ensure(checked, "empty media set")
    return checked


def inputs():
    result = {}
    for group, (directory, digest) in GROUPS.items():
        items = inventory(build.LOCAL / directory)
        ensure(fingerprint(items) == digest, "expected the pinned synthetic course package")
        result[group] = items
    return result


def verify_set(folder, expected):
    ensure(inventory(folder) == expected, "missing, extra or modified course file")


def write(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def copy_set(source, output, expected):
    verify_set(source, expected)
    output.mkdir()
    safe(output)
    for name, (size, digest) in expected.items():
        data = safe(source / name).read_bytes()
        write(output / name, build.checked_bytes(data, size, digest))
    verify_set(output, expected)


@contextmanager
def reserve(directory, name):
    ensure(re.fullmatch("pair(?:01|02)", name), "unexpected backup identifier")
    folder = safe(directory) / name
    # Atomic directory creation is the single writer. Keep incomplete sets out of the verified list.
    folder.mkdir()
    yield safe(folder)


def timestamp(stack):
    from sqlalchemy import text
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        return c.scalar(text("SELECT clock_timestamp()")).isoformat()


@dataclass(frozen=True)
class Pair:
    path: Path
    digest: str
    contents: dict

    def verify(self):
        raw = safe(self.path / "pair.json").read_bytes()
        ensure(sha256(raw).hexdigest() == self.digest and canonical(self.contents) == raw, "untrusted pair")
        info = self.contents
        ensure(info["revision"] == REVISION and info["format"] == CHECKPOINT
               and info["database"] == build.PG_IMAGE and info["state"]["rows"] > 0, "wrong backup release")
        ensure(set(p.name for p in self.path.iterdir()) == set(GROUPS) | {"pair.json", "database.dump",
               "desk.json", "roles.json"}, "unexpected backup contents")
        for name, (length, digest) in info["files"].items():
            build.checked_bytes(safe(self.path / name).read_bytes(), length, digest)
        for group, (_, digest) in GROUPS.items():
            ensure(fingerprint(info["media"][group]) == digest, "unregistered media")
            verify_set(self.path / group, info["media"][group])


def backup(stack, scene, root, number, inventories):
    with reserve(root, number) as path:
        point = timestamp(stack)
        before = snapshot(stack)
        ensure(before["work"] and before["operation"] and before["approval"] and before["ledger_entry"]
               and before["model_call"] and before["member_feature"], "empty or incomplete exercise")
        data = stack.exec_db("pg_dump", "--format=custom", "--no-owner", "--no-acl",
                             "--no-password", "--username=postgres", "--dbname=" + stack.name)
        ensure(data.startswith(b"PGDMP") and len(data) > 16384, "missing database")
        files = {"database.dump": data, "desk.json": scene.raw, "roles.json": canonical(
            {role: uid.hex for role, uid in scene.accounts.items()})}
        for filename, contents in files.items():
            write(path / filename, contents)
        for group, (directory, _) in GROUPS.items():
            copy_set(build.LOCAL / directory, path / group, inventories[group])
        ensure(snapshot(stack) == before, "state changed during backup")
        info = dict(id=number, point=point, finished=timestamp(stack), release=stack.release,
                    revision=REVISION, database=build.PG_IMAGE, format=CHECKPOINT,
                    state=summary(before), media=inventories,
                    files={k: [len(v), sha256(v).hexdigest()] for k, v in files.items()})
        write(path / "pair.json", canonical(info))
        pair = Pair(path, fingerprint(info), info)
        pair.verify()
        return pair, before


def restore(stack, pair, destination):
    ensure(stack.purpose == "restore" and stack.release == pair.contents["release"], "wrong destination")
    pair.verify()
    # Restore files into a new root. No reads from the original media path after this point.
    destination.mkdir()
    safe(destination)
    for group in GROUPS:
        copy_set(pair.path / group, destination / group, pair.contents["media"][group])
    for name in ("desk.json", "roles.json", "database.dump"):
        size, digest = pair.contents["files"][name]
        content = build.checked_bytes(safe(pair.path / name).read_bytes(), size, digest)
        if name != "database.dump":
            write(destination / name, content)
        else:
            stack.exec_db("pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl",
                          "--no-password", "--username=postgres", "--dbname=" + stack.name, data=content)
    stack.revision()
    ensure(pair.contents["state"] == summary(snapshot(stack)), "restored records differ")
    raw = (destination / "desk.json").read_bytes()
    accounts = {role: UUID(hex=uid) for role, uid in json.loads((destination / "roles.json").read_bytes()).items()}
    blobs = {}
    for name, (size, digest) in pair.contents["media"]["works"].items():
        if name.endswith((".png", ".mp4")) and size < 4_000_000:
            blobs[digest] = build.checked_bytes((destination / "works" / name).read_bytes(), size, digest)
    room = bundle.decode(raw, blobs, engine=stack.engine)
    required = set()
    ensure(bundle.encode(room, media=required) == raw and set(accounts.values()) == set(room.assignments),
           "restored desk assignment mismatch")
    stack.roles()
    stack.bind(raw, restored=True)
    return Scene(raw, accounts, {}, {k: blobs[k] for k in required}, room)
