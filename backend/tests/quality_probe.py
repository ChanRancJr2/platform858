"""Bounded, opt-in Windows test measurements. Never opens a network connection."""

import ctypes
import json
import math
import platform
import shutil
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import event

ROOT = Path(__file__).resolve().parents[2]
STOP = ROOT / ".local" / "STOP-QUALITY"


def distribution(samples):
    if not samples:
        raise ValueError("empty observations")
    values = sorted(samples)
    return {"n": len(samples), **{
        label: values[math.ceil(len(values) * q / 100) - 1]
        for label, q in (("p50", 50), ("p95", 95), ("p99", 99), ("max", 100))
    }}


def guard(*, memory, system, workspace, time, stop):
    for reason, unsafe in (("stop", stop), ("time", time <= 0), ("memory", memory < 2048),
                           ("system", system < 15), ("workspace", workspace < 20)):
        if unsafe:
            raise RuntimeError("stopped before next wave: " + reason)


def memory_mib():
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
            (field, ctypes.c_uint64) for field in ("size", "available", "p", "q", "v", "w", "extended")
        ]

    if platform.system() != "Windows":
        raise RuntimeError("these measurements require the Windows lab host")
    state = Status()
    state.length = ctypes.sizeof(state)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        raise RuntimeError("cannot measure memory")
    return state.available // (2**20)


def resources():
    return dict(memory=memory_mib(), system=shutil.disk_usage("C:/").free / 2**30,
                workspace=shutil.disk_usage(ROOT).free / 2**30)


def record(name, **fields):
    print("P08_SAMPLE", json.dumps(dict(name=name, **fields), sort_keys=True), flush=True)


class Probe:
    """Each bounded wave finishes in-flight work. A failed operation is never replayed here."""

    def __init__(self, engine):
        self.engine = engine
        self.until = time.monotonic() + 300
        self.high = 0
        self.low = memory_mib()

    def check(self):
        free = resources()
        self.low = min(self.low, free["memory"])
        guard(**free, time=self.until-time.monotonic(), stop=STOP.exists())

    def checkout(self, *args):
        self.high = max(self.high, self.engine.pool.checkedout())

    def __enter__(self):
        self.check()
        event.listen(self.engine, "checkout", self.checkout)
        record("start", python=platform.python_version(), **resources())
        return self

    def __exit__(self, exc_type, exc, tb):
        event.remove(self.engine, "checkout", self.checkout)
        record("end", sampled_min_free_mib=self.low, pool_max=self.high,
               elapsed_s=round(time.monotonic()+300-self.until, 3), complete=exc is None, **resources())

    def measure(self, name, concurrency, count, action):
        if not 1 <= concurrency <= 8 or not 1 <= count <= 128:
            raise ValueError("bounded local load only")
        results, samples, errors = [], [], Counter()

        def measured(index):
            start = time.perf_counter_ns()
            try:
                result = action(index)
                return result, (time.perf_counter_ns()-start)/1e6, None
            except Exception as exc:
                return None, (time.perf_counter_ns()-start)/1e6, type(exc).__name__

        begin = time.perf_counter()
        failures = []
        completed = False
        try:
            with ThreadPoolExecutor(concurrency) as pool:
                for i in range(0, count, concurrency):
                    self.check()
                    wave = pool.map(measured, range(i, min(i+concurrency, count)))
                    for value, elapsed, error in wave:
                        if error:
                            errors[error] += 1
                            failures.append(round(elapsed, 3))
                        else:
                            results.append(value)
                            samples.append(round(elapsed, 3))
                    if errors:
                        break
            completed = not errors
        finally:
            # Preserve partial counts on operator stops, reserve limits and interrupts.
            wall = time.perf_counter() - begin
            record(name, concurrency=concurrency, planned=count, wall_s=round(wall, 3),
                   ms=distribution(samples) if samples else None, samples_ms=samples,
                   errors=dict(errors), failed_ms=failures, stopped=not completed,
                   automatic_retries=0, success_per_s=round(len(samples)/wall, 2))
        if errors:
            raise RuntimeError("failed requests; inspect local summary and reconcile before retrying")
        return results
