"""Operator-only Beijing smoke test. Never import a key from a project or IDE."""
import argparse
from getpass import getpass
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from .cloud_contracts import CHAT, EMBED, fixture, verify

MODELS = {"chat": CHAT, "embedding": EMBED}
LIMIT = 256 * 1024
STATE = Path(__file__).resolve().parents[2] / ".local" / "p069" / "probes"


def _host(workspace):
    if (not isinstance(workspace, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", workspace)
            or workspace == "token-plan"):
        raise ValueError("invalid_workspace")
    return f"{workspace}.cn-beijing.maas.aliyuncs.com"


def _guard(key):
    if not isinstance(key, str) or key.lower().startswith("sk-sp-"):
        raise ValueError("subscription_key_blocked")
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{12,254}", key):
        raise ValueError("invalid_general_key")


def _record(stream, result):
    stream.write(json.dumps(result, sort_keys=True) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


def run_once(kind, workspace, key, *, free_only_confirmed=False):
    """Exactly one local attempt per model. No implicit retries, proxies or redirects."""
    if free_only_confirmed is not True or kind not in MODELS:
        raise ValueError("not_confirmed")
    host = _host(workspace)
    _guard(key)
    model = MODELS[kind]
    path, body = fixture(model)
    payload = json.dumps(body, ensure_ascii=False).encode()
    action = str(uuid4())
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        stream = (STATE / f"{kind}.jsonl").open("x", encoding="utf-8")
    except FileExistsError:
        return {"status": "check_original"}
    with stream:
        result = {"action": action, "model": model, "status": "unknown"}
        _record(stream, result)
        try:
            conn = HTTPSConnection(host, timeout=30)
            try:
                conn.request("POST", path, body=payload, headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                    "Accept-Encoding": "identity",
                })
                response = conn.getresponse()
                result["http"] = response.status
                if response.status == 200:
                    raw = response.read(LIMIT + 1)
                    if len(raw) <= LIMIT:
                        receipt = verify(model, json.loads(raw))
                        if (not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", receipt.request_id)
                                or key in receipt.request_id or receipt.request_id.startswith("sk-")):
                            raise ValueError("unexpected_id")
                        result.update(request_id=receipt.request_id, tokens=receipt.tokens,
                                      status="verified" if receipt.tokens else "usage_unknown")
                elif response.status in (400, 401, 403, 404, 429):
                    result["status"] = "blocked"
            finally:
                conn.close()
        except Exception:
            # Never print exceptions or raw payloads. Keep the action pending for reconciliation.
            result["status"] = "unknown"
        _record(stream, result)
        return result


def main():
    parser = argparse.ArgumentParser(description="858 synthetic cloud probe")
    parser.add_argument("kind", choices=MODELS)
    parser.add_argument("--live", action="store_true", help="one manual free-tier request")
    args = parser.parse_args()
    model = MODELS[args.kind]
    if not args.live:
        print("offline", model, fixture(model)[0], "no request")
        return 0
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("Interactive terminal required")
        return 2
    try:
        workspace = input("北京业务空间 ID，禁止输入密钥：").strip()
        _host(workspace)
        print(f"确认 {model} 赠额充足，已开启免费额度用完即停，且允许一次合成请求。")
        if input("核对后输入 FREE，否则直接回车取消：") != "FREE":
            return 2
        key = getpass("百炼通用 API Key（拒绝 Token Plan）：")
        result = run_once(args.kind, workspace, key, free_only_confirmed=True)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] == "verified" else 1
    except (EOFError, KeyboardInterrupt, OSError, ValueError):
        print("Stopped. Check workspace, general key type and original local receipt.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
