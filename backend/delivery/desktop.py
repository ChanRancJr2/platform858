"""Fresh headless Chromium profiles for the installed, same-origin HTTPS site."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import build, tls
from .archives import safe
from .stack import ensure


def run(stack, scene, certificate, shots, channel, action):
    role = dict(edit="editor", approve="reviewer", recovery="reviewer", cash="cashier", **{"class": "instructor"})
    ensure(channel in {"chrome", "msedge"} and action in role, "unknown desktop operation")
    safe(shots)
    with TemporaryDirectory(dir=shots, prefix="browser-") as parent:
        profile = Path(parent) / "new"
        tls.fresh_profile(profile, certificate[2])
        spec = dict(channel=channel, action=action, origin=stack.origin, profile=str(profile),
                    shots=str(shots), token=scene.tokens[role[action]])
        result = subprocess.run(["node", "tests/delivery-lab.mjs"], cwd=build.ROOT / "web",
                                input=json.dumps(spec).encode(), capture_output=True, timeout=95)
        if result.returncode:
            report = json.loads(result.stdout or b"{}")
            print(channel, action, report.get("stage"), report.get("error"), report.get("bad"), flush=True)
            raise ValueError("headless desktop scenario failed")
        payload = json.loads(result.stdout)
        ensure(payload.get("action") == action and payload.get("channel") == channel, "wrong desktop role")
        return payload
