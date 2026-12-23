"""One local, current-user DPAPI credential for the 858 Beijing development workspace."""
import ctypes as ct
import json
import os
from pathlib import Path


import re

FILE = Path(__file__).resolve().parents[2] / ".local" / "p069" / "beijing.dpapi"
UI_FORBIDDEN = 1


class _Blob(ct.Structure):
    _fields_ = [("size", ct.c_uint32), ("data", ct.c_void_p)]


def _crypt(data, *, decrypt):
    if os.name != "nt" or not data or len(data) > 16384:
        raise OSError("unavailable")
    api = ct.WinDLL("crypt32", use_last_error=True)
    free = ct.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [ct.c_void_p], ct.c_void_p
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    fn.argtypes = [ct.POINTER(_Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p,
                   ct.c_void_p, ct.c_uint32, ct.POINTER(_Blob)]
    fn.restype = ct.c_int
    buf = ct.create_string_buffer(data)
    src = _Blob(len(data), ct.addressof(buf))
    out = _Blob()
    try:
        if not fn(ct.byref(src), None, None, None, None, UI_FORBIDDEN, ct.byref(out)):
            raise OSError("protection failed")
        return ct.string_at(out.data, out.size)
    finally:
        ct.memset(ct.addressof(buf), 0, len(buf))
        if out.data:
            ct.memset(out.data, 0, out.size)
            free(out.data)


def _unseal(blob):
    record = json.loads(_crypt(blob, decrypt=True))
    if record["profile"] != "858-beijing-v1":
        raise ValueError("profile")
    space, key = record["workspace"], record["key"]
    _host(space)
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+)*", key) or key.startswith("sk-sp-"):
        raise ValueError("workspace key required")
    return space, key


def load():
    return _unseal(FILE.read_bytes())


def _host(space):
    if not isinstance(space,str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}",space) or space.startswith("sk-") or space=="token-plan":
        raise ValueError("invalid workspace")
    return f"{space}.cn-beijing.maas.aliyuncs.com"


def endpoint():
    space,key=load()
    return f"https://{_host(space)}/compatible-mode/v1/chat/completions",key
