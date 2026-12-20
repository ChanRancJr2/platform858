"""Verify an offline Windows CPU distribution, then publish only the pinned runtime files."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def verify(path, digest):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing file")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("wrong digest")


def main():
    root = Path(__file__).resolve().parents[1]
    spec = json.loads((root / "backend/app/qwen_manifest.json").read_text("utf8"))
    home = root / ".local/p066"
    archive = home / spec["archive"]
    verify(archive, spec["archive_sha256"])
    verify(home / spec["model"], spec["sha256"])
    runtime = home / "bin"
    if not runtime.exists():
        with TemporaryDirectory(dir=home) as folder:
            stage = Path(folder) / "bin"
            stage.mkdir()
            with ZipFile(archive) as z:
                for name, expected in spec["files"].items():
                    if Path(name).name != name:
                        raise ValueError("invalid name")
                    data = z.read(name)
                    if sha256(data).hexdigest() != expected:
                        raise ValueError("runtime mismatch")
                    (stage / name).write_bytes(data)
            stage.rename(runtime)
    if runtime.is_symlink() or {f.name for f in runtime.iterdir()} != set(spec["files"]):
        raise ValueError("unexpected runtime files")
    for name, expected in spec["files"].items():
        verify(runtime / name, expected)
    print("Verified offline model, archive and runtime", spec["release"], spec["revision"])


if __name__ == "__main__":
    main()
