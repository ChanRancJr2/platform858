"""Separate Redis / Celery comparison, exclusively for the disposable lab. Never part of the API image."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import PurePosixPath
import re
from zipfile import ZipFile

from . import build, docker
from .stack import ensure

LOCK = build.ROOT / "deploy/queue-wheels.json"
FROZEN = "111442bf37c6a44f23258f007da4f15a186898a3ddafebc4f0f7e8308bf1f9a4"
CACHE = build.LOCAL / "delivery-queue-wheels"
NAMES = set("""celery kombu amqp billiard vine click-didyoumean click-plugins click-repl
               packaging prompt-toolkit python-dateutil redis six tzlocal wcwidth""".split())
REDIS = "redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe"


def require_local():
    ensure(not any(k.startswith(("CELERY_", "REDIS_", "KOMBU_")) for k in os.environ),
           "external broker settings are not allowed")
    docker.local_only()


def verify_lock(rows):
    wheels = [build.Wheel(**r) for r in rows]
    ensure(len(wheels) == len(NAMES) and {w.name for w in wheels} == NAMES, "unexpected queue dependencies")
    for w in wheels:
        name = w.name.replace("-", "_")
        ensure(re.fullmatch(r"\d+(\.\d+)+(?:\.post\d+)?", w.version)
               and re.fullmatch("[a-f0-9]{64}", w.digest) and type(w.size) is int and 0 < w.size <= 1024**2
               and re.fullmatch(r"https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/"
                                r"[a-f0-9]{60}/" + re.escape(name + "-" + w.version)
                                + r"-(?:py2\.)?py3-none-any\.whl", w.url), "invalid pure Python package")
    ensure(sum(w.size for w in wheels) <= 10 * build.MIB, "queue dependencies above limit")
    return wheels


def wheels(*, fetch=False):
    raw = LOCK.read_bytes()
    ensure(sha256(raw).hexdigest() == FROZEN and not LOCK.is_symlink(), "queue lock changed")
    entries = verify_lock(json.loads(raw))
    ensure(CACHE.resolve() == CACHE, "unexpected cache location")
    if fetch:
        CACHE.mkdir(exist_ok=True, parents=True)
    expanded = 0
    for w in entries:
        filename = build.ensure_wheel(CACHE, w, fetch=fetch)
        content = build.checked_bytes(filename.read_bytes(), w.size, w.digest)
        with ZipFile(BytesIO(content)) as archive:
            for item in archive.infolist():
                path = PurePosixPath(item.filename)
                expanded += item.file_size
                ensure(not path.is_absolute() and ".." not in path.parts and "\\" not in item.filename
                       and path.suffix.lower() not in {".pyd", ".dll", ".so", ".exe", ".pth"}
                       and (item.external_attr >> 16) & 0o170000 != 0o120000, "invalid queue archive")
    ensure(expanded < 32 * build.MIB, "expanded archive too large")
    return entries, expanded


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    build.resources(128)
    entries, size = wheels(fetch=parser.parse_args().fetch)
    print(json.dumps(dict(wheels=len(entries), compressed=sum(w.size for w in entries),
                          expanded=size, lock=FROZEN)))
