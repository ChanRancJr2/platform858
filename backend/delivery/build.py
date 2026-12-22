"""Linux amd64 / CPython 3.12 delivery from the existing lock. Fetching is an explicit, separate step."""

from __future__ import annotations

import ctypes
import hashlib
import json
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.request import HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
CACHE = LOCAL / "delivery-wheels-py312"
LOCK = ROOT / "backend/uv.lock"
BASE_TAG = "python:3.12-slim-bookworm"
BASE_ID = "sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2"
PG_IMAGE = "pgvector/pgvector@sha256:0a878d7e36210c23fc5a08d526a399a0c27726ac33e739e3dbfc78f5dea106ba"
MIB = 1024**2


@dataclass(frozen=True)
class Wheel:
    name: str
    version: str
    url: str
    digest: str
    size: int

    @property
    def filename(self):
        return self.url.rsplit("/", 1)[-1]

    @property
    def requirement(self):
        return f"{self.name}=={self.version} --hash=sha256:{self.digest}"


def linux_wheels(lock):
    packages = {p["name"]: p for p in lock["package"]}
    if len(packages) != len(lock["package"]) or lock["requires-python"] != "==3.12.*":
        raise ValueError("unexpected Python lock")
    todo = [d["name"] for d in packages["platform858"]["dependencies"]] + ["psycopg", "psycopg-binary"]
    selected = {}
    while todo:
        name = todo.pop()
        if name in selected:
            continue
        p = packages[name]
        version = p["version"]
        if (p["source"] != {"registry": "https://pypi.org/simple"}
                or not re.fullmatch("[a-z0-9-]+", name) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version)):
            raise ValueError("unexpected package source or release")
        for dep in p.get("dependencies", []):
            marker = dep.get("marker")
            if marker == "sys_platform == 'win32'":
                continue
            if marker and not (dep["name"] == "greenlet" and "platform_machine == 'x86_64'" in marker):
                raise ValueError("review new lock marker")
            todo.append(dep["name"])
        base = name.replace("-", "_") + "-" + version + "-"
        native, common = [], []
        for rec in p["wheels"]:
            filename = rec["url"].split("/")[-1]
            if not filename.startswith(base):
                continue
            suffix = filename[len(base):]
            if re.fullmatch(r"cp312-cp312-manylinux[0-9_]+x86_64(?:\.manylinux[0-9_]+x86_64)*\.whl", suffix):
                native.append(rec)
            elif suffix in ("py3-none-any.whl", "py2.py3-none-any.whl"):
                common.append(rec)
        matches = native or common
        if len(matches) != 1:
            raise ValueError(f"expected one Linux wheel for {name}")
        row = matches[0]
        if not (re.fullmatch(r"https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/"
                             r"[a-f0-9]{60}/[a-zA-Z0-9._-]+\.whl", row["url"])
                and re.fullmatch("sha256:[a-f0-9]{64}", row["hash"]) and 0 < row["size"] < 16 * MIB):
            raise ValueError("invalid locked wheel")
        selected[name] = Wheel(name, version, row["url"], row["hash"][7:], row["size"])
    if sum(w.size for w in selected.values()) > 30 * MIB:
        raise ValueError("dependency set grew beyond reviewed size")
    return tuple(selected[n] for n in sorted(selected))


class DirectFile(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("wheel redirects are disabled")


def checked_bytes(data: bytes, size: int, digest: str):
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("file size or SHA-256 mismatch")
    return data


def ensure_wheel(directory, wheel, *, fetch=False):
    path = directory / wheel.filename
    if path.is_symlink() or path.is_junction():
        raise ValueError("unexpected link")
    if path.exists() or not fetch:
        if path.stat().st_size != wheel.size:
            raise ValueError("unexpected size")
        checked_bytes(path.read_bytes(), wheel.size, wheel.digest)
    else:
        with build_opener(DirectFile).open(wheel.url, timeout=30) as response:
            if response.status != 200 or response.geturl() != wheel.url:
                raise ValueError("unexpected download")
            data = checked_bytes(response.read(wheel.size + 1), wheel.size, wheel.digest)
        with path.open("xb") as handle:
            handle.write(data)
    return path


def capacity(free_gib, memory_mib, projected_mib):
    # The lab host keeps Docker Desktop on a separate drive. Count that drive independently.
    return (memory_mib >= 2048 and 0 < projected_mib <= 2048
            and all(free_gib.get(letter, 0) >= reserve + projected_mib / 1024
                    for letter, reserve in {"C": 15, "D": 20, "E": 20}.items()))


def resources(projected_mib):
    # MEMORYSTATUSEX. Keep both the Windows figure and the Docker figure in the run report.
    buf = (ctypes.c_ulonglong * 8)()
    buf[0] = ctypes.sizeof(buf)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(buf)):
        raise OSError("could not measure available memory")
    free = {d: round(shutil.disk_usage(d + ":/").free / 1024**3, 3) for d in "CDE"}
    state = {"free_gib": free, "available_mib": buf[2] // MIB, "projected_mib": projected_mib}
    if not capacity(free, state["available_mib"], projected_mib):
        raise RuntimeError("storage or memory reserve reached")
    return state


def wheelhouse(*, fetch=False):
    wheels = linux_wheels(tomllib.loads(LOCK.read_text("utf8")))
    if LOCAL.resolve() != LOCAL or CACHE.resolve() != CACHE:
        raise ValueError("unexpected cache location")
    if fetch:
        CACHE.mkdir(parents=True, exist_ok=True)
    for wheel in wheels:
        ensure_wheel(CACHE, wheel, fetch=fetch)
    return wheels


def prepare(*, fetch=False):
    usage = resources(1152)
    wheels = wheelhouse(fetch=fetch)
    return dict(usage, lock=hashlib.sha256(LOCK.read_bytes()).hexdigest(),
                wheel_count=len(wheels), wheel_bytes=sum(w.size for w in wheels),
                hashes={w.filename: w.digest for w in wheels})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", help="get only missing, pinned PyPI wheels")
    args = parser.parse_args()
    print(json.dumps(prepare(fetch=args.fetch), indent=2))
