"""Load only audited files from two pinned local distributions in a dedicated lab process."""
from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
from io import BytesIO
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .retrieval import Insufficient

JIEBA = ("jieba-0.42.1.tar.gz", "055ca12f62674fafed09427f176506079bc135638a14e23e25be909131928db2")
OKAPI = ("rank_bm25-0.2.2-py3-none-any.whl", "7bd4a95571adadfc271746fa146a4bcfd89c0cf731e49c3d1ad863290adbe8ae")
JIEBA_FILES = ("__init__.py", "_compat.py", "dict.txt", "finalseg/__init__.py",
               "finalseg/prob_emit.py", "finalseg/prob_start.py", "finalseg/prob_trans.py")


def _verified(home, spec):
    name, expected = spec
    path = home / name
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 20_000_000:
        raise Insufficient
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise Insufficient
    return BytesIO(data)


def unpack(home: Path, dest: Path):
    source = _verified(home, JIEBA)
    wheel = _verified(home, OKAPI)
    (dest / "jieba/finalseg").mkdir(parents=True)
    with tarfile.open(fileobj=source, mode="r:gz") as archive:
        for name in (*("jieba/"+n for n in JIEBA_FILES), "PKG-INFO"):
            item = archive.getmember("jieba-0.42.1/"+name)
            if not item.isfile():
                raise Insufficient
            with archive.extractfile(item) as f:
                (dest / name).write_bytes(f.read())
    with ZipFile(wheel) as archive:
        (dest / "rank_bm25.py").write_bytes(archive.read("rank_bm25.py"))
        (dest / "LICENSE").write_bytes(archive.read("rank_bm25-0.2.2.dist-info/LICENSE"))


def _owned(name):
    return name in ("rank_bm25", "jieba") or name.startswith("jieba.")


@contextmanager
def runtime(home: Path, words):
    """Use once before spawning workers. No shared cache, Paddle, HMM, or setup scripts."""
    if any(_owned(name) for name in sys.modules):
        raise Insufficient
    with TemporaryDirectory(prefix="lex858-") as tmp:
        root = Path(tmp).resolve()
        unpack(home, root)
        try:
            sys.path.insert(0, str(root))
            try:
                jieba = import_module("jieba")
                okapi = import_module("rank_bm25")
            finally:
                sys.path.remove(str(root))
            if any(not Path(module.__file__).resolve().is_relative_to(root)
                   for name, module in list(sys.modules.items()) if _owned(name)):
                raise Insufficient
            tokenizer = jieba.Tokenizer()
            with (root / "jieba/dict.txt").open("rb") as source:
                tokenizer.FREQ, tokenizer.total = tokenizer.gen_pfdict(source)
            tokenizer.initialized = True
            for word in words:
                tokenizer.add_word(word, freq=100000)
            yield lambda s: tokenizer.lcut(s, HMM=False, use_paddle=False), okapi.BM25Okapi
        finally:
            for name in list(sys.modules):
                if _owned(name):
                    del sys.modules[name]
