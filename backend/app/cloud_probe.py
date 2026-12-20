"""Operator-only Beijing smoke test. Never import a key from a project or IDE."""
import argparse
from getpass import GetPassWarning, getpass
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import sys
import warnings
from uuid import uuid4

from .cloud_contracts import CHAT, EMBED, fixture, verify

MODELS = {"chat": CHAT, "embedding": EMBED}
LIMIT = 256 * 1024
STATE = Path(__file__).resolve().parents[2] / ".local" / "p069" / "probes"


def _host(workspace):
    if (not isinstance(workspace, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", workspace)
            or workspace == "token-plan" or workspace.startswith("sk-")):
        raise InputError("invalid_workspace")
    return f"{workspace}.cn-beijing.maas.aliyuncs.com"


HINTS = {
    "dialog_unavailable": "无法打开掩码输入框，请在支持 Tk 的本机终端运行。",
    "dialog_cancelled": "已取消输入。",
    "invalid_workspace": "填写北京业务空间 ID，不要粘贴网址、空间名称或密钥。",
    "subscription_key_blocked": "检测到套餐专用密钥。请到百炼北京业务空间的 API Key 管理创建通用密钥。",
    "key_empty": "未收到密钥。请在隐藏输入处粘贴完整通用密钥，输入时屏幕不显示字符。",
    "key_paste_failed": "检测到控制字符。请在 Windows Terminal 用 Ctrl+Shift+V 粘贴。",
    "key_masked": "疑似脱敏值。请使用创建时保存的完整通用密钥，无完整值时新建专用密钥。",
    "key_wrapped": "只粘贴密钥本身，去掉引号、变量名、Bearer 或其他前缀。",
    "key_whitespace": "检测到空白或隐藏字符，请重新复制完整密钥。",
    "invalid_key_prefix": "请核对是否复制了完整的百炼通用密钥，勿使用密钥 ID 或 AccessKey。",
    "invalid_key_length": "超出工具的本地长度范围，请核对是否完整复制。不要手工增删字符。",
    "invalid_general_key": "存在不支持的字符或空分段。英文句点可保留，请勿发送密钥或截图。",
}


class InputError(ValueError):
    """Only fixed diagnostic codes are safe for terminal output."""


def _guard(key):
    if not isinstance(key, str) or not key:
        raise InputError("key_empty")
    if key.strip().lower().startswith("sk-sp-"):
        raise InputError("subscription_key_blocked")
    if any(c in key for c in ("*", "…", "...", "•")):
        raise InputError("key_masked")
    if key.strip().lower().startswith(("bearer ", "'", '"', "authorization:", "export ", "$env:")) or "=" in key:
        raise InputError("key_wrapped")
    if any(c.isspace() or c in "\ufeff\u200b" for c in key):
        raise InputError("key_whitespace")
    if not key.isprintable():
        raise InputError("key_paste_failed")
    # A workspace key may have dot-separated segments. Keep the token opaque.
    # These are local input safeguards, not provider authentication.
    if not key.startswith("sk-"):
        raise InputError("invalid_key_prefix")
    if not 12 <= len(key[3:]) <= 254:
        raise InputError("invalid_key_length")
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+)*", key):
        raise InputError("invalid_general_key")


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


def _dialog_key(live):
    """Only the operator pastes into the masked field. Never poll the clipboard."""
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root = tk.Tk()
        try:
            root.withdraw()
            purpose = "确认后尝试一次合成请求" if live else "只检查格式，不联网"
            key = simpledialog.askstring(
                "858 · 百炼通用 API Key",
                f"{purpose}\n请勿使用已公开的密钥。按 Ctrl+V 粘贴，看到星号后点确定。",
                parent=root, show="*",
            )
        finally:
            root.destroy()
    except Exception:
        raise InputError("dialog_unavailable") from None
    if key is None:
        raise InputError("dialog_cancelled")
    return key


def main():
    parser = argparse.ArgumentParser(description="858 synthetic cloud probe")
    parser.add_argument("kind", choices=MODELS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="one manual free-tier request")
    mode.add_argument("--check-key", action="store_true", help="local format check, no network or receipt")
    parser.add_argument("--dialog", action="store_true", help="use a local masked key dialog")
    args = parser.parse_args()
    model = MODELS[args.kind]
    if not args.live and not args.check_key:
        print("offline", model, fixture(model)[0], "no request")
        return 0
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("Interactive terminal required")
        return 2
    stage = "input"
    try:
        if args.live:
            if (STATE / f"{args.kind}.jsonl").exists():
                print("check_original 已有记录，请先核对原调用，未发送新请求。")
                return 2
            workspace = input("北京业务空间 ID，禁止输入密钥：").strip()
            _host(workspace)
            print(f"确认 {model} 赠额充足，已开启免费额度用完即停，且允许一次合成请求。")
            if input("核对后输入 FREE，否则直接回车取消：") != "FREE":
                print("cancelled 未确认，未发送。")
                return 2
        else:
            print("仅在本机检查密钥格式，不联网，不写入文件。")
        if args.dialog:
            key = _dialog_key(args.live)
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                key = getpass("百炼通用 API Key（隐藏输入）：")
        _guard(key)
        if args.check_key:
            print("format_ok 仅本地格式通过，未验证云端权限、额度或有效性。")
            return 0
        stage = "receipt"
        result = run_once(args.kind, workspace, key, free_only_confirmed=True)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] == "verified" else 1
    except InputError as exc:
        code = exc.args[0]
        print(code, HINTS[code], "未发送。")
    except (EOFError, KeyboardInterrupt, OSError, ValueError, GetPassWarning):
        if stage == "input":
            print("input_interrupted 输入取消或终端无法安全读取，未发送。请使用交互式 PowerShell。")
        else:
            print("receipt_error 无法确认本地记录，请检查目录权限及原调用用量，勿重复发送。")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
