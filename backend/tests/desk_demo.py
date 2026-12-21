"""Explicit, short-lived, loopback-only rehearsal. Excluded from default pytest discovery."""

import os
import subprocess

import pytest
from desk_lab import (
    ROOT,
    database,
    deployed,
    desk_db,
    engine,
    file,
    materials,
    migrated,
    reporting,
    sample,
    search,
    serve,
    setup,
    vectors,
)
from teaching_lab import assessment_db, room, source_db, teaching, teaching_db


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_demo(setup, request):
    seconds = int(os.environ["APP858_DEMO_SECONDS"])
    if not 1 <= seconds <= 900 or os.environ.get("APP858_LAB") != "disposable":
        raise RuntimeError("expected a timed, disposable rehearsal")
    scene = os.environ.get("APP858_DEMO_SCENE", "marketing")
    roles = {
        "marketing": ("editor", "reviewer", "admissions", "cashier"),
        "tutoring": ("instructor", "manager", "coach", "alice"),
        "exam": ("moderator", "registrar", "instructor", "alice"),
    }[scene]
    # Only the classroom scenes need the extra fixtures and migrations.
    lab = setup if scene == "marketing" else request.getfixturevalue("teaching")
    desk, tokens, _ = lab
    with serve(desk=desk) as client:
        env = dict(os.environ, LAB_ORIGIN=str(client.base_url).rstrip("/"))
        for role in roles:
            env["LAB_" + role.upper()] = tokens[role]
        subprocess.run(
            ["node", "tests/workflow-demo.mjs"],
            cwd=ROOT / "web",
            env=env,
            timeout=seconds + 75,
            check=True,
        )
