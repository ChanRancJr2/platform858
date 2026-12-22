"""Stage a small, audited application tree. No repository, secrets, course files or host mount."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from app.local_runtime import CHECKPOINT, REVISION, check_release
from . import build, docker

MODULES = """
__init__ academy admissions admissions_api bge bundle campaign campaign_api claims class_material
course course_jobs delivery_review desk desk_api editorial enrollment evaluation evaluation_api
evidence_checks exam group_access impact impact_api learning learning_api local_runtime main market
market_api materials math_ties media_review practice preview progress reports results results_api
retrieval retrospective rights rights_api sessions snapshots sourcing studio studio_api teaching_api
tutoring vector_search w11_rules windows workbench
""".split()
RECIPE = build.ROOT / "deploy/Dockerfile"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def application(dst: Path, web: Path):
    base = build.ROOT / "backend"
    files = {}

    def include(src, name, allowed):
        if not src.resolve(strict=True).is_relative_to(allowed) or src.is_symlink():
            raise ValueError("invalid application source")
        target = dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        data = src.read_bytes()
        # Match the repository's LF checkout in the staged backend text only.
        # Generated assets and the verifier still use their exact on-disk bytes.
        if allowed == base and src.suffix in {".py", ".sql", ".ini", ".json"}:
            data = data.replace(b"\r\n", b"\n")
        with target.open("xb") as f:
            f.write(data)
        files[name] = digest(target)

    for filename in [n + ".py" for n in MODULES] + ["bge_manifest.json"]:
        include(base / "app" / filename, "backend/app/" + filename, base)
    for name in ("alembic.ini", "migrations/env.py"):
        include(base / name, "backend/" + name, base)
    migrations = sorted(p for p in (base / "migrations/versions").iterdir()
                        if re.fullmatch(r"\d{4}_[a-z_]+\.(py|sql)", p.name))
    if len(migrations) != 25:
        raise ValueError("unexpected migration set")
    for p in migrations:
        include(p, "backend/migrations/versions/" + p.name, base)
    include(web / "index.html", "web/dist/index.html", web)
    assets = sorted((web / "assets").iterdir())
    if len(assets) != 2 or {p.suffix for p in assets} != {".css", ".js"}:
        raise ValueError("review updated web build")
    for p in assets:
        if not re.fullmatch(r"index-[a-zA-Z0-9_-]+\.(css|js)", p.name):
            raise ValueError("unexpected static asset")
        include(p, "web/dist/assets/" + p.name, web)
    deployment = {name: digest(RECIPE.parent / name)
                  for name in ("runtime.sql", "runtime-grants.sql", "compose.local.yaml")}
    manifest = dict(files=files, base=build.BASE_ID, lock=digest(build.LOCK), deployment=deployment,
                    recipe=digest(RECIPE), database=build.PG_IMAGE,
                    packages=digest(build.ROOT / "web/package-lock.json"),
                    revision=REVISION, checkpoint=CHECKPOINT, executable="isolated-desks-v1")
    with (dst / "release.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(manifest, f, separators=(",", ":"), sort_keys=True)
    return check_release(dst)


def release_id():
    with TemporaryDirectory(dir=build.LOCAL) as td:
        return application(Path(td), build.ROOT / "web/dist")


def inspect_base():
    base = docker.image(build.BASE_TAG)
    if base["Id"] != build.BASE_ID or "python@" + build.BASE_ID not in base["RepoDigests"]:
        raise ValueError("unexpected Python image")
    if build.PG_IMAGE not in docker.image(build.PG_IMAGE)["RepoDigests"]:
        raise ValueError("unexpected database image")
    return base["RootFS"]["Layers"]


def reference(release):
    if not re.fullmatch("[a-f0-9]{64}", release):
        raise ValueError("invalid release")
    return "platform858:offline-" + release[:16]


def verify(reference, release, layers):
    image = docker.image(reference)
    config = image["Config"]
    if (config["User"] != "10001:10001" or config["Labels"].get("local.platform858.release") != release
            or image["RootFS"]["Layers"][:len(layers)] != layers):
        raise ValueError("image does not match release or its verified base")
    return image["Id"]


def build_offline():
    docker.local_only()
    stats = build.resources(1152)
    layers = inspect_base()
    wheels = build.wheelhouse()
    with TemporaryDirectory(dir=build.LOCAL, prefix="delivery-build-") as td:
        root = Path(td)
        release = application(root / "application", build.ROOT / "web/dist")
        tag = reference(release)
        pkg = root / "wheels"
        pkg.mkdir()
        for wheel in wheels:
            shutil.copyfile(build.CACHE / wheel.filename, pkg / wheel.filename)
            build.ensure_wheel(pkg, wheel)
        (pkg / "requirements.txt").write_text("".join(w.requirement + "\n" for w in wheels),
                                              "ascii", newline="\n")
        shutil.copyfile(RECIPE, root / "Dockerfile")
        if not docker.call("image", "ls", "-q", tag):
            docker.call("build", "--builder", "desktop-linux", "--pull=false", "--network=none",
                        "--progress=plain", "--label", "local.platform858.release=" + release,
                        "--tag", tag, str(root), timeout=240, debug_build=True)
        image_id = verify(tag, release, layers)
        if layers != inspect_base():
            raise ValueError("base changed during build")
        return dict(stats, release=release, tag=tag, image=image_id, base=build.BASE_ID, db=build.PG_IMAGE,
                    context_bytes=sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
                    lock=digest(build.LOCK), steps=len(wheels))


if __name__ == "__main__":
    print(json.dumps(build_offline(), indent=2))
