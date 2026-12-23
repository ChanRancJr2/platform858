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


def setup() -> Settings:
    if not CONFIG.exists():
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        config = Settings("course858", 18583, 18584, 18580, 18585, 18586,
                          secrets.token_hex(24),secrets.token_hex(32))
        with CONFIG.open("x", encoding="utf-8") as out:
            json.dump(asdict(config), out)
    return Settings.read()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("up", "stop", "status", "pull"))
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    config = setup() if args.command in {"up","pull"} else Settings.read()
    command = ["docker", "compose", "--project-name", config.stack, "-f", str(ROOT / "deploy" / "compose.yaml")]
    if args.search or args.command in {"status", "stop"}:
        command += ["--profile","search"]
    if args.trace or args.command in {"status","stop"}:
        command += ["--profile","trace"]
    action = {"up": ["up", "-d", "--wait", "--wait-timeout", "240"],
              "stop": ["stop"], "status": ["ps"], "pull": ["pull", "search"]}[args.command]
    return subprocess.call(command + action, env=config.compose(), cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
