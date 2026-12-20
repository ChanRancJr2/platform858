"""Single-process CPU runner for synthetic inputs. No shell, RPC, downloads or services."""
from contextlib import nullcontext
import ctypes
from dataclasses import dataclass
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic

from .generation import FLAGS, MANIFEST, PROFILE, response_schema
from .retrieval import Insufficient


class ProcessFault(Exception):
    """Only bounded reason codes may cross into the gateway."""


@dataclass(frozen=True)
class Result:
    raw: str
    first_json_ms: int | None
    elapsed_ms: int
    peak_bytes: int


def available_memory():
    if os.name != "nt":
        raise ProcessFault("platform")
    values = (ctypes.c_ulonglong * 8)()
    values[0] = ctypes.sizeof(values)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(values)):
        raise ProcessFault("memory_unknown")
    return values[2]


def ensure_memory():
    if available_memory() < 4 * 1024**3:
        raise ProcessFault("memory_low")


def _peak(proc):
    if os.name != "nt":
        return 0
    counters = (ctypes.c_size_t * 10)()
    counters[0] = ctypes.sizeof(counters)
    ok = ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(int(proc._handle)), ctypes.byref(counters), ctypes.sizeof(counters))
    return counters[1] if ok else 0


def _verify(path, sha):
    if not path.is_file() or path.is_symlink():
        raise ProcessFault("missing_file")
    with path.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != sha:
            raise ProcessFault("digest")


def _env(bin_dir):
    minimal = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
    if os.name == "nt":
        minimal["PATH"] = str(bin_dir) + ";" + minimal["SystemRoot"] + "\\System32"
    return minimal


def _one_process(command, payload, timeout, gate=nullcontext):
    if not 0 < timeout <= 180 or not 1 <= len(payload) <= 1200:
        raise Insufficient
    with TemporaryDirectory(prefix="gen858-") as folder:
        root = Path(folder)
        reply = root / "response.txt"
        proc = None
        try:
            with gate():
                (root / "input.txt").write_bytes(payload)
                (root / "schema.json").write_text(json.dumps(response_schema(payload)), encoding="utf8")
                start = monotonic()
                proc = subprocess.Popen(command, cwd=root, env=_env(Path(command[0]).parent),
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, shell=False,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except BaseException:
            if proc is not None:
                proc.kill()
                proc.wait()
                proc.stdout.close()
            raise
        overflow = Event()
        first = []

        def drain():
            size = 0
            while buf := os.read(proc.stdout.fileno(), 4096):
                size += len(buf)
                if size > 65536:
                    overflow.set()
                    return
                # A JSON opening byte after the user prompt is flushed to the transcript.
                if not first and b"{" in buf and reply.exists() and reply.stat().st_size:
                    first.append(round(1000*(monotonic()-start)))

        reader = Thread(target=drain, daemon=True)
        reader.start()
        try:
            while proc.poll() is None:
                if overflow.is_set() or (reply.exists() and reply.stat().st_size > 8192):
                    raise ProcessFault("overflow")
                if monotonic()-start >= timeout:
                    raise ProcessFault("timeout")
                try:
                    proc.wait(timeout=.025)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            reader.join()
            proc.stdout.close()
        if overflow.is_set():
            raise ProcessFault("overflow")
        if proc.returncode != 0:
            raise ProcessFault("exit")
        if not reply.is_file() or reply.is_symlink() or reply.stat().st_size > 8192:
            raise ProcessFault("transcript")
        content = reply.read_bytes().replace(b"\r\n", b"\n")
        prefix = b"User:\n" + payload + b"\n\nAssistant:\n"
        if not content.startswith(prefix) or not content.endswith(b"\n\n"):
            raise ProcessFault("transcript")
        try:
            raw = content[len(prefix):-2].decode("utf8")
        except UnicodeDecodeError:
            raise ProcessFault("encoding") from None
        return Result(raw, first[0] if first else None, round(1000*(monotonic()-start)), _peak(proc))


class CpuRunner:
    profile = PROFILE

    def __init__(self, home):
        self.bin = home.resolve() / "bin"
        self.model = self.bin.parent / MANIFEST["model"]
        ensure_memory()
        if self.bin.is_symlink() or {p.name for p in self.bin.iterdir()} != set(MANIFEST["files"]):
            raise ProcessFault("runtime_files")
        for name, expected in MANIFEST["files"].items():
            _verify(self.bin / name, expected)
        if self.model.stat().st_size != MANIFEST["size"]:
            raise ProcessFault("model_size")
        _verify(self.model, MANIFEST["sha256"])
        self.identity = self._identity()

    def _identity(self):
        return {p.name: (p.stat().st_size, p.stat().st_mtime_ns, p.stat().st_ino)
                for p in (self.model, *self.bin.iterdir())}

    def check(self):
        ensure_memory()
        if self.identity != self._identity():
            raise ProcessFault("changed")

    def run(self, payload, gate=nullcontext, timeout=90):
        self.check()
        cmd = [str(self.bin / "llama-cli.exe"), "-m", str(self.model), *FLAGS,
               "-f", "input.txt", "-o", "response.txt", "--json-schema-file", "schema.json"]
        return _one_process(cmd, payload, timeout, gate)
