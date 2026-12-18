"""Every diagram builder must reproduce its committed output byte for byte (``--check``).

A workflow, template, scene or builder change without a regenerated output fails here.
Run from the repository root: python -m pytest scripts/tests
The page builders need PyYAML (scripts/requirements-dev.txt): without it a builder exits non-zero
and the test fails, so a missing dependency never hides a stale page.
"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DIAGRAMS = REPO / "scripts" / "diagrams"

BUILDERS = {
    "docs/workflows-flow-animation.html": DIAGRAMS / "workflows" / "build.py",
    "docs/architecture-scenarios.html": DIAGRAMS / "architecture" / "build.py",
    "docs/security-groups-flow.html": DIAGRAMS / "security-groups" / "build.py",
    "docs/http-status-codes-flow-animation.html": DIAGRAMS / "http-status-codes" / "build.py",
    "docs/architect_layers.drawio": DIAGRAMS / "architect_layers.py",
    "docs/architect_components.drawio": DIAGRAMS / "architect_components.py",
}


@pytest.mark.parametrize("builder", BUILDERS.values(), ids=BUILDERS.keys())
def test_committed_output_is_up_to_date(builder: Path) -> None:
    # --check writes nothing and needs no browser (the PNGs are exported and looked at by hand).
    result = subprocess.run(
        [sys.executable, str(builder), "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, (
        f"stale output: run python {builder.relative_to(REPO)} and commit the result "
        "(for the .drawio, also export and look at the PNG).\n"
        f"{result.stdout}{result.stderr}"
    )


def test_every_builder_is_listed() -> None:
    found = set(DIAGRAMS.glob("*/build.py")) | set(DIAGRAMS.glob("architect_*.py"))
    assert found == set(BUILDERS.values())


@pytest.mark.parametrize("name", ["architect_layers", "architect_components"])
def test_detailed_variant_is_written_outside_docs(name: str, tmp_path: Path) -> None:
    # The detailed variant (name patterns, every resource) goes only to the folder given on the
    # command line.
    before = (REPO / "docs" / f"{name}.drawio").read_bytes()
    result = subprocess.run(
        [sys.executable, str(DIAGRAMS / f"{name}.py"), "--detailed", str(tmp_path)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / f"{name}_detailed.drawio").is_file()
    assert (REPO / "docs" / f"{name}.drawio").read_bytes() == before
