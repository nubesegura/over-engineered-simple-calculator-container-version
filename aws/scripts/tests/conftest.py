"""Fixtures shared by the script tests: a writable copy of the real aws tree and fake foundation outputs."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from support import REAL_AWS


@pytest.fixture
def aws_tree(tmp_path: Path) -> Path:
    """A writable copy of aws/cloudformation, the image inputs of aws/src/backend and the code of the SAM functions."""
    root = tmp_path / "aws"
    shutil.copytree(REAL_AWS / "cloudformation", root / "cloudformation")
    backend = REAL_AWS / "src" / "backend"
    target = root / "src" / "backend"
    target.mkdir(parents=True)
    shutil.copy(backend / "Dockerfile", target / "Dockerfile")
    shutil.copytree(backend / "migrations", target / "migrations")
    shutil.copytree(backend / "services" / "migrate", target / "services" / "migrate")
    for function in ("scheduler/nat_scheduler", "rotation/db_rotation"):
        shutil.copytree(REAL_AWS / "src" / function, root / "src" / function)
    return root
