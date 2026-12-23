"""Manage only the loopback 858 Docker Compose project. No volume deletion."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from academy.settings import CONFIG, Settings


def setup(*,trial=False) -> Settings:
    if not CONFIG.exists():
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        base=19580 if trial else 18580
        config = Settings("course858test" if trial else "course858", base+3, base+4, base, base+5, base+6,
                          secrets.token_hex(24),secrets.token_hex(32))
        with CONFIG.open("x", encoding="utf-8") as out:
            json.dump(asdict(config), out)
    result=Settings.read()
    if trial and result.stack!="course858test":raise RuntimeError("验证部署须使用单独的项目副本")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("up", "stop", "status", "pull"))
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--trial",action="store_true")
    args = parser.parse_args()
    config = setup(trial=args.trial) if args.command in {"up","pull"} else Settings.read()
    command = ["docker", "compose", "--project-name", config.stack, "-f", str(ROOT / "deploy" / "compose.yaml")]
    if args.search or args.command in {"status", "stop"}:
        command += ["--profile","search"]
    if args.trace or args.command in {"status","stop"}:
        command += ["--profile","trace"]
    action = {"up": ["up", "-d", "--wait", "--wait-timeout", "240"],
              # The pinned Langfuse image waits 110 s for in-flight requests on SIGTERM.
              "stop": ["stop", "--timeout", "145"], "status": ["ps"], "pull": ["pull", "search"]}[args.command]
    return subprocess.call(command + action, env=config.compose(), cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
