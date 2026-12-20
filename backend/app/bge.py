"""Legacy release identities only. Local model execution retired."""
from hashlib import file_digest, sha256
import json
from math import hypot, isclose
from pathlib import Path

from .retrieval import Insufficient

DIM = 512
BATCH = 8
PREFIX = "为这个句子生成表示以用于检索相关文章："
MANIFEST = json.loads(Path(__file__).with_name("bge_manifest.json").read_text("utf-8-sig"))
RUNTIME = {"torch": "2.10.0+cpu", "transformers": "4.57.6", "tokenizers": "0.22.2",
           "safetensors": "0.7.0", "numpy": "2.3.5"}
_SPEC = json.dumps([MANIFEST, RUNTIME, PREFIX, DIM, BATCH, "raw-passage.cls.l2.cpu.fp32.char.math-signatures.v1"],
                   sort_keys=True, separators=(",", ":"))
ENCODER = "bge-small-zh-v1.5:" + sha256(_SPEC.encode()).hexdigest()


def verify(root):
    try:
        if {f.name for f in root.iterdir()} != set(MANIFEST["files"]):
            raise Insufficient
        for name, expected in MANIFEST["files"].items():
            path = root / name
            if path.is_symlink() or not path.is_file():
                raise Insufficient
            with path.open("rb") as f:
                if file_digest(f, "sha256").hexdigest() != expected:
                    raise Insufficient
    except OSError:
        raise Insufficient from None


def checked(vector):
    if len(vector) != DIM or not isclose(hypot(*vector), 1., abs_tol=1e-5):
        raise Insufficient
    return tuple(vector)


class Bge:
    """Reject historical callers before accessing the model directory."""
    def __init__(self, root: Path):
        raise Insufficient("local_inference_disabled")
