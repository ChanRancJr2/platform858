"""Opt-in only, never included in check.ps1. See DEVELOPMENT.md."""
import json
import os

import pytest

from app.beijing_batch import Batch, ROOT
from app.platform_run import CASES
from platform_lab import (vectors, database, migrated, sample, roles, materials, file,
                          deployed, reporting, search, service, run_case)


@pytest.fixture(scope="module")
def batch():
    if os.getenv("APP858_P0610_ONCE") != "confirmed-beijing-free-only":
        pytest.skip("not authorized")
    return Batch(free_only_confirmed=True)


@pytest.mark.parametrize("case", CASES)
def test_live(vectors, service, file, sample, roles, batch, case):
    row = run_case(vectors, service, file, sample, roles, case, batch)
    with (ROOT / f"{case}.json").open("x", encoding="utf8") as stream:
        json.dump(row, stream, ensure_ascii=False)
