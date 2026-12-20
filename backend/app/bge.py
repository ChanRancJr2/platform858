"""Opt-in, process-local CPU encoder. No Hub resolution or automatic class selection."""
from hashlib import file_digest, sha256
from importlib.metadata import version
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
    def __init__(self, root: Path):
        verify(root)
        if any(version(name) != v for name, v in RUNTIME.items()):
            raise Insufficient
        import torch
        from safetensors.torch import load_file
        from transformers import BertConfig, BertModel, BertTokenizerFast

        torch.set_num_threads(4)
        self.torch = torch
        self.tokenizer = BertTokenizerFast.from_pretrained(str(root), local_files_only=True)
        config = BertConfig.from_json_file(str(root / "config.json"))
        self.model = BertModel(config).cpu().float()
        state = load_file(str(root / "model.safetensors"), device="cpu")
        # Old BERT checkpoints persist this buffer. Current BERT derives it from the config.
        positions = state.pop("embeddings.position_ids")
        if not torch.equal(positions, self.model.embeddings.position_ids):
            raise Insufficient
        self.model.load_state_dict(state, strict=True)
        self.model.eval()

    def passages(self, texts):
        return self._encode(texts, "")

    def query(self, text):
        return self._encode((text,), PREFIX)[0]

    def _encode(self, texts, prefix):
        if not 1 <= len(texts) <= BATCH or any(
                not isinstance(s, str) or not s.strip() or len(s) > 8192 for s in texts):
            raise Insufficient
        tokens = self.tokenizer([prefix+s for s in texts], padding=True, truncation=False,
                                return_tensors="pt", verbose=False)
        if tokens.input_ids.shape[1] > self.model.config.max_position_embeddings:
            raise Insufficient
        with self.torch.inference_mode():
            cls = self.model(**tokens).last_hidden_state[:, 0]
            normalized = self.torch.nn.functional.normalize(cls, dim=1)
            return tuple(checked(row) for row in normalized.tolist())
