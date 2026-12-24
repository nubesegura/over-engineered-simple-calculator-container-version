"""Workflow pattern tests (CI part): pins, security-scan pin, CI gates, permissions, custom rules scan.

Each check is a function that returns the problems it finds. The real workflows must give an empty list;
every check also has a mutated copy of the real text (written to tmp_path) that must be reported.
The deploy and destroy section locks secrets, gates, IAC_TOOL rejection, modes, id-token scope and timeouts.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

import block_pins

ROOT = Path(__file__).resolve().parents[3]
GITHUB = ROOT / ".github"
WORKFLOWS = GITHUB / "workflows"
ACTIONS = GITHUB / "actions"

FULL_SHA = re.compile(r"[0-9a-f]{40}")
REMOTE_USES = re.compile(r"[\w.-]+/[\w./-]+@([0-9a-f]{40})")
RUN_GATE = "vars.RUN_CI_ON_GITHUB != 'false' || github.event_name == 'workflow_dispatch'"
CALLED_BY_CI = ("aws-ci.yml", "azure-ci.yml")
CI_JOBS = ("governance", "actionlint", "docs", "aws-ci", "azure-ci")

Problems = list[str]
Check = Callable[[Path], Problems]


def workflow_files() -> list[Path]:
    return sorted(WORKFLOWS.glob("*.yml"))


def action_files() -> list[Path]:
    return sorted(ACTIONS.glob("*/action.yml"))


def load(path: Path) -> dict[Any, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


def triggers(data: dict[Any, Any]) -> dict[str, Any]:
    """Return the `on:` block (YAML 1.1 reads the bare key `on` as True)."""
    block = data.get("on", data.get(True))
    if isinstance(block, str):
        return {block: None}
    if isinstance(block, list):
        return dict.fromkeys(block)
    return block or {}


def jobs_of(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return data.get("jobs") or {}


def walk_uses(node: Any) -> Iterator[str]:
    """Yield every `uses:` value found anywhere in a workflow or action document."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "uses" and isinstance(value, str):
                yield value
            else:
                yield from walk_uses(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk_uses(item)


def steps_of(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Every step of a workflow (all jobs) or of a composite action."""
    found: list[dict[str, Any]] = []
    for job in jobs_of(data).values():
        found.extend(job.get("steps") or [])
    found.extend(((data.get("runs") or {}).get("steps")) or [])
    return found


# --- (a) action references ---------------------------------------------------------------------------------


def check_pins(path: Path) -> Problems:
    """Remote actions need a full 40-hex SHA; local ./ references must exist; nothing else is allowed."""
    problems: Problems = []
    for ref in walk_uses(load(path)):
        if ref.startswith("./"):
            if not (ROOT / ref.removeprefix("./")).exists():
                problems.append(f"{path.name}: local reference {ref} does not exist")
        elif not REMOTE_USES.fullmatch(ref):
            problems.append(f"{path.name}: {ref} is not pinned to a full commit SHA")
    return problems


# --- (b) security-scan pin -----------------------------------------------------------------------------------


def check_security_scan(path: Path, tools_path: Path | None = None) -> Problems:
    """The generated workflow records one full rules commit and uses only that value."""
    problems: Problems = []
    text = path.read_text(encoding="utf-8")
    data = load(path)
    if not text.startswith("# Generated from templates/security-scan of"):
        problems.append("the generated-file header is missing")
    commit = str((data.get("env") or {}).get("RULES_COMMIT", ""))
    if not FULL_SHA.fullmatch(commit):
        problems.append(f"RULES_COMMIT {commit!r} is not a full 40-hex SHA")
    rules_checkouts = [
        step
        for step in steps_of(data)
        if "nubesegura-checkov-custom-rules" in str((step.get("with") or {}).get("repository", ""))
    ]
    if not rules_checkouts:
        problems.append("no step checks out the rules repository")
    for step in rules_checkouts:
        if (step.get("with") or {}).get("ref") != "${{ env.RULES_COMMIT }}":
            problems.append("the rules checkout does not use env.RULES_COMMIT")
    if not any('--rules-commit "$RULES_COMMIT"' in str(step.get("run", "")) for step in steps_of(data)):
        problems.append("generate --check does not receive --rules-commit $RULES_COMMIT")
    if len(re.findall(r"\b[0-9a-f]{40}\b", text.replace(commit, ""))) != len(re.findall(r"@[0-9a-f]{40}", text)):
        problems.append("a second 40-hex value besides the action pins and RULES_COMMIT is present")
    if tools_path is not None:
        tools = yaml.safe_load(tools_path.read_text(encoding="utf-8"))
        for name, tool in tools.items():
            if not re.fullmatch(r"[0-9a-f]{64}", str(tool.get("sha256", ""))):
                problems.append(f"tools.yaml: {name} has no 64-hex sha256")
    return problems


# --- (c) CI gates --------------------------------------------------------------------------------------------


def check_ci(path: Path, other_workflows: list[Path]) -> Problems:
    problems: Problems = []
    data = load(path)
    on = triggers(data)
    if "workflow_call" not in on:
        problems.append("ci.yml is not callable (workflow_call)")
    if sorted((on.get("pull_request") or {}).get("branches") or []) != ["develop", "main"]:
        problems.append("ci.yml must run on pull requests to develop and main")
    if "push" in on:
        problems.append("ci.yml must not run on push (the deploy caller runs it)")
    jobs = jobs_of(data)
    for name in CI_JOBS:
        if name not in jobs:
            problems.append(f"ci.yml has no job {name}")
        elif str(jobs[name].get("if", "")).strip() != RUN_GATE:
            problems.append(f"job {name} lacks the RUN_CI_ON_GITHUB gate")
    concurrency = data.get("concurrency") or {}
    if not concurrency.get("group") or "cancel-in-progress" not in concurrency:
        problems.append("ci.yml has no concurrency group with cancel-in-progress")
    for callee in CALLED_BY_CI:
        callers = [
            f"{file.name}:{name}"
            for file in [path, *other_workflows]
            for name, job in jobs_of(load(file)).items()
            if job.get("uses") == f"./.github/workflows/{callee}"
        ]
        if len(callers) != 1 or not callers[0].startswith(f"{path.name}:"):
            problems.append(f"{callee} must be called exactly once, by ci.yml (found {callers})")
    return problems


def check_called_workflow_gates(path: Path) -> Problems:
    """Every job of the reusable cloud gates carries the RUN_CI_ON_GITHUB gate."""
    data = load(path)
    problems: Problems = []
    if "workflow_call" not in triggers(data) or len(triggers(data)) != 1:
        problems.append(f"{path.name} must be reusable only (workflow_call)")
    for name, job in jobs_of(data).items():
        if str(job.get("if", "")).strip() != RUN_GATE:
            problems.append(f"{path.name}: job {name} lacks the RUN_CI_ON_GITHUB gate")
    return problems


def check_custom_rules_gate(path: Path) -> Problems:
    problems: Problems = []
    data = load(path)
    on = triggers(data)
    if sorted((on.get("pull_request") or {}).get("branches") or []) != ["develop", "main"]:
        problems.append("custom rules scan must run on pull requests to develop and main")
    if sorted((on.get("push") or {}).get("branches") or []) != ["develop", "main"]:
        problems.append("custom rules scan must run on pushes to develop and main")
    jobs = jobs_of(data)
    if len(jobs) != 1:
        problems.append("custom rules scan must have exactly one job")
        return problems
    condition = " ".join(str(next(iter(jobs.values())).get("if", "")).split())
    for needed in (
        "vars.RUN_CI_ON_GITHUB != 'false'",
        "github.event_name != 'pull_request'",
        "github.event.pull_request.user.login != 'dependabot[bot]'",
        "github.event.pull_request.head.repo.full_name == github.repository",
    ):
        if needed not in condition:
            problems.append(f"custom rules scan condition lacks {needed}")
    if not condition.startswith("vars.RUN_CI_ON_GITHUB != 'false' && ("):
        problems.append("custom rules scan condition must combine the switch with && (not ||)")
    return problems


# --- (d) permissions -----------------------------------------------------------------------------------------


def check_permissions(path: Path) -> Problems:
    problems: Problems = []
    data = load(path)
    top = data.get("permissions")
    if top != {"contents": "read"}:
        problems.append(f"{path.name}: top-level permissions must be exactly contents: read (found {top!r})")
    for name, job in jobs_of(data).items():
        granted = job.get("permissions")
        if granted is None:
            continue
        if not isinstance(granted, dict):
            problems.append(f"{path.name}: job {name} uses a blanket permissions value")
            continue
        for scope, level in granted.items():
            if level == "write" and scope != "id-token":
                problems.append(f"{path.name}: job {name} grants {scope}: write")
        if granted.get("id-token") == "write" and not path.name.startswith(("deploy", "destroy")):
            problems.append(f"{path.name}: only deploy and destroy workflows may request id-token")
    return problems


# --- custom rules scan: structural invariants --------------------------------------------------------------


def check_custom_rules_structure(path: Path) -> Problems:
    problems: Problems = []
    data = load(path)
    env = data.get("env") or {}
    if env.get("SCAN_DIRECTORY") != "aws":
        problems.append("SCAN_DIRECTORY must be aws")
    if not FULL_SHA.fullmatch(str(env.get("RULES_COMMIT", "")).split()[0] if env.get("RULES_COMMIT") else ""):
        problems.append("RULES_COMMIT must be a full 40-hex SHA")
    if env.get("RULES_REPOSITORY") != "nubesegura/nubesegura-checkov-custom-rules":
        problems.append("RULES_REPOSITORY must be the organization rules repository")
    steps = steps_of(data)
    checkouts = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    if len(checkouts) != 2:
        problems.append(f"expected two checkouts (this repository and the rules), found {len(checkouts)}")
    for step in checkouts:
        options = step.get("with") or {}
        if options.get("persist-credentials") is not False:
            problems.append("a checkout does not set persist-credentials: false")
        if "token" in options and not re.fullmatch(r"\$\{\{ secrets\.[A-Z_]+ \}\}", str(options["token"])):
            problems.append("the checkout token must come straight from secrets")
    python_steps = [s for s in steps if str(s.get("uses", "")).startswith("actions/setup-python@")]
    if [str((s.get("with") or {}).get("python-version")) for s in python_steps] != ["3.14"]:
        problems.append("setup-python must use 3.14")
    problems.extend(check_run_blocks(path))
    return problems


def check_run_blocks(path: Path) -> Problems:
    """No expression with github.*, secrets.* or inputs.* inside a run: block; values arrive through env:."""
    problems: Problems = []
    for step in steps_of(load(path)):
        run = str(step.get("run", ""))
        if re.search(r"\$\{\{\s*(github|secrets|inputs)\.", run):
            problems.append(f"{path.name}: step {step.get('name', '?')} interpolates an expression in run:")
    return problems


# --- helpers for mutations -----------------------------------------------------------------------------------


def mutated(tmp_path: Path, name: str, old: str, new: str, count: int = 1) -> Path:
    """Write a copy of the real workflow with `old` replaced by `new` (the mutation must really apply)."""
    source = WORKFLOWS / name
    text = source.read_text(encoding="utf-8")
    assert old in text, f"the mutation anchor {old!r} is not in {name}"
    target = tmp_path / name
    target.write_text(text.replace(old, new, count), encoding="utf-8")
    return target


def others(name: str) -> list[Path]:
    return [path for path in workflow_files() if path.name != name]


CHECKOUT_SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"


# --- real files ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [*workflow_files(), *action_files()], ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_action_reference_is_a_full_sha(path: Path) -> None:
    assert check_pins(path) == []


def test_there_are_workflows_and_actions_to_check() -> None:
    assert {"ci.yml", "custom-rules-scan.yml", "security-scan.yml"} <= {p.name for p in workflow_files()}
    assert {p.parent.name for p in action_files()} >= {"setup-iac", "front-checks"}


def test_security_scan_pin_is_consistent() -> None:
    assert check_security_scan(WORKFLOWS / "security-scan.yml", GITHUB / "security-scan" / "tools.yaml") == []


def test_ci_has_its_gates() -> None:
    assert check_ci(WORKFLOWS / "ci.yml", others("ci.yml")) == []


@pytest.mark.parametrize("name", CALLED_BY_CI)
def test_reusable_cloud_gates_are_gated(name: str) -> None:
    assert check_called_workflow_gates(WORKFLOWS / name) == []


def test_custom_rules_scan_has_its_gate() -> None:
    assert check_custom_rules_gate(WORKFLOWS / "custom-rules-scan.yml") == []


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_permissions_are_minimal(path: Path) -> None:
    assert check_permissions(path) == []


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_no_expression_with_context_data_in_run_blocks(path: Path) -> None:
    assert check_run_blocks(path) == []


def test_custom_rules_scan_structure() -> None:
    assert check_custom_rules_structure(WORKFLOWS / "custom-rules-scan.yml") == []


# --- mutations (a): pins -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("new", "fragment"),
    [
        ("actions/checkout@v7", "actions/checkout@v7"),
        (f"actions/checkout@{CHECKOUT_SHA[:7]}", "is not pinned"),
        ("actions/checkout@main", "is not pinned"),
        (f"actions/checkout@{CHECKOUT_SHA.upper()}", "is not pinned"),
        ("actions/checkout", "is not pinned"),
        ("docker://alpine:3.20", "docker://alpine:3.20"),
    ],
)
def test_mutation_unpinned_remote_action_is_reported(tmp_path: Path, new: str, fragment: str) -> None:
    path = mutated(tmp_path, "ci.yml", f"actions/checkout@{CHECKOUT_SHA}", new)
    problems = check_pins(path)
    assert len(problems) == 1
    assert fragment in problems[0]


def test_mutation_unpinned_action_inside_a_composite_action(tmp_path: Path) -> None:
    source = ACTIONS / "setup-iac" / "action.yml"
    text = source.read_text(encoding="utf-8")
    anchor = "hashicorp/setup-terraform@b9cd54a3c349d3f38e8881555d616ced269862dd"
    assert anchor in text
    path = tmp_path / "action.yml"
    path.write_text(text.replace(anchor, "hashicorp/setup-terraform@v3"), encoding="utf-8")
    assert len(check_pins(path)) == 1


def test_mutation_missing_local_reference_is_reported(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", "./.github/workflows/aws-ci.yml", "./.github/workflows/gone.yml")
    assert any("does not exist" in problem for problem in check_pins(path))


# --- mutations (b): security-scan ----------------------------------------------------------------------------

RULES = "ad5b2b09090cbff35c00e0d38f33dde4d947dacc"


@pytest.mark.parametrize("bad", [RULES[:7], RULES.upper(), RULES[:-1], "v1.2.1", ""])
def test_mutation_security_scan_rules_commit_must_be_full_sha(tmp_path: Path, bad: str) -> None:
    path = mutated(tmp_path, "security-scan.yml", f'RULES_COMMIT: "{RULES}"', f'RULES_COMMIT: "{bad}"')
    assert any("not a full 40-hex SHA" in problem for problem in check_security_scan(path))


def test_mutation_security_scan_checkout_ref_is_hard_coded(tmp_path: Path) -> None:
    path = mutated(tmp_path, "security-scan.yml", "ref: ${{ env.RULES_COMMIT }}", f"ref: {'b' * 40}")
    problems = check_security_scan(path)
    assert "the rules checkout does not use env.RULES_COMMIT" in problems
    assert any("second 40-hex value" in problem for problem in problems)


def test_mutation_security_scan_check_uses_another_commit(tmp_path: Path) -> None:
    path = mutated(tmp_path, "security-scan.yml", '--rules-commit "$RULES_COMMIT"', f"--rules-commit {'c' * 40}")
    problems = check_security_scan(path)
    assert "generate --check does not receive --rules-commit $RULES_COMMIT" in problems


def test_mutation_security_scan_header_removed(tmp_path: Path) -> None:
    path = mutated(tmp_path, "security-scan.yml", "# Generated from templates/security-scan of", "# Written by")
    assert "the generated-file header is missing" in check_security_scan(path)


def test_mutation_security_scan_tool_without_sha256(tmp_path: Path) -> None:
    tools = tmp_path / "tools.yaml"
    text = (GITHUB / "security-scan" / "tools.yaml").read_text(encoding="utf-8")
    anchor = "sha256: 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
    assert anchor in text
    tools.write_text(text.replace(anchor, "sha256: abc"), encoding="utf-8")
    problems = check_security_scan(WORKFLOWS / "security-scan.yml", tools)
    assert problems == ["tools.yaml: gitleaks has no 64-hex sha256"]


# --- mutations (c): gates ------------------------------------------------------------------------------------


def test_mutation_ci_job_without_gate(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "ci.yml",
        f"    if: {RUN_GATE}\n    runs-on: ubuntu-latest",
        "    runs-on: ubuntu-latest",
    )
    assert check_ci(path, others("ci.yml")) == ["job governance lacks the RUN_CI_ON_GITHUB gate"]


def test_mutation_ci_gate_changed(tmp_path: Path) -> None:
    path = mutated(
        tmp_path, "ci.yml", "vars.RUN_CI_ON_GITHUB != 'false' ||", "vars.RUN_CI_ON_GITHUB == 'true' ||", count=-1
    )
    assert len(check_ci(path, others("ci.yml"))) == len(CI_JOBS)


def test_mutation_ci_gate_loses_workflow_dispatch(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", " || github.event_name == 'workflow_dispatch'", "", count=1)
    assert check_ci(path, others("ci.yml")) == ["job governance lacks the RUN_CI_ON_GITHUB gate"]


def test_mutation_ci_without_concurrency(tmp_path: Path) -> None:
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    cut = re.sub(r"\nconcurrency:\n(  .*\n)+", "\n", text)
    assert cut != text
    path = tmp_path / "ci.yml"
    path.write_text(cut, encoding="utf-8")
    assert "ci.yml has no concurrency group with cancel-in-progress" in check_ci(path, others("ci.yml"))


def test_mutation_ci_without_cancel_in_progress(tmp_path: Path) -> None:
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    cut = re.sub(r"  cancel-in-progress: .*\n", "", text)
    assert cut != text
    path = tmp_path / "ci.yml"
    path.write_text(cut, encoding="utf-8")
    assert "ci.yml has no concurrency group with cancel-in-progress" in check_ci(path, others("ci.yml"))


@pytest.mark.parametrize("callee", CALLED_BY_CI)
def test_mutation_ci_does_not_call_a_cloud_gate(tmp_path: Path, callee: str) -> None:
    other = "azure-ci" if callee == "aws-ci.yml" else "aws-ci"
    path = mutated(tmp_path, "ci.yml", f"./.github/workflows/{callee}", f"./.github/workflows/{other}.yml")
    problems = check_ci(path, others("ci.yml"))
    assert any(problem.startswith(callee) for problem in problems)


def test_mutation_cloud_gate_called_twice(tmp_path: Path) -> None:
    extra = tmp_path / "extra.yml"
    extra.write_text(
        "name: Extra\non: workflow_call\njobs:\n  again:\n    uses: ./.github/workflows/aws-ci.yml\n",
        encoding="utf-8",
    )
    problems = check_ci(WORKFLOWS / "ci.yml", [*others("ci.yml"), extra])
    assert len(problems) == 1
    assert problems[0].startswith("aws-ci.yml must be called exactly once")


def test_mutation_ci_runs_on_push(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", "on:\n  pull_request:", "on:\n  push:\n    branches: [main]\n  pull_request:")
    assert "ci.yml must not run on push (the deploy caller runs it)" in check_ci(path, others("ci.yml"))


def test_mutation_ci_not_callable_or_wrong_branches(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", "  workflow_call:\n\npermissions", "\npermissions")
    assert "ci.yml is not callable (workflow_call)" in check_ci(path, others("ci.yml"))
    path = mutated(tmp_path, "ci.yml", "      - develop\n", "")
    assert "ci.yml must run on pull requests to develop and main" in check_ci(path, others("ci.yml"))


def test_mutation_ci_job_missing(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", "  actionlint:", "  lint:")
    assert "ci.yml has no job actionlint" in check_ci(path, others("ci.yml"))


@pytest.mark.parametrize("name", CALLED_BY_CI)
def test_mutation_reusable_gate_job_without_condition(tmp_path: Path, name: str) -> None:
    path = mutated(tmp_path, name, f"    if: {RUN_GATE}\n", "")
    assert any("lacks the RUN_CI_ON_GITHUB gate" in problem for problem in check_called_workflow_gates(path))


def test_mutation_reusable_gate_with_push_trigger(tmp_path: Path) -> None:
    path = mutated(tmp_path, "azure-ci.yml", "on:\n  workflow_call:", "on:\n  push:\n  workflow_call:")
    assert "azure-ci.yml must be reusable only (workflow_call)" in check_called_workflow_gates(path)


@pytest.mark.parametrize(
    ("old", "new", "fragment"),
    [
        ("vars.RUN_CI_ON_GITHUB != 'false' &&", "", "RUN_CI_ON_GITHUB"),
        ("github.event.pull_request.user.login != 'dependabot[bot]' &&", "", "dependabot[bot]"),
        ("github.event.pull_request.head.repo.full_name == github.repository", "true", "head.repo.full_name"),
        ("github.event_name != 'pull_request' ||", "", "github.event_name != 'pull_request'"),
        ("!= 'false' &&", "!= 'false' ||", "with && (not ||)"),
        ("    branches: [develop, main]\n\npermissions", "    branches: [develop]\n\npermissions", "pull requests"),
    ],
)
def test_mutation_custom_rules_gate(tmp_path: Path, old: str, new: str, fragment: str) -> None:
    path = mutated(tmp_path, "custom-rules-scan.yml", old, new)
    problems = check_custom_rules_gate(path)
    assert problems, old
    assert any(fragment in problem for problem in problems)


def test_mutation_custom_rules_push_trigger_removed(tmp_path: Path) -> None:
    path = mutated(tmp_path, "custom-rules-scan.yml", "  push:\n    branches: [develop, main]\n", "")
    assert "custom rules scan must run on pushes to develop and main" in check_custom_rules_gate(path)


def test_mutation_custom_rules_second_job(tmp_path: Path) -> None:
    path = mutated(tmp_path, "custom-rules-scan.yml", "jobs:\n", "jobs:\n  extra:\n    runs-on: ubuntu-latest\n")
    assert "custom rules scan must have exactly one job" in check_custom_rules_gate(path)


# --- mutations (d): permissions ------------------------------------------------------------------------------


def test_mutation_permissions_missing(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", "permissions:\n  contents: read\n", "")
    assert "top-level permissions must be exactly contents: read (found None)" in check_permissions(path)[0]


@pytest.mark.parametrize("new", ["permissions: write-all", "permissions: {}", "permissions:\n  contents: write"])
def test_mutation_permissions_too_broad_or_other(tmp_path: Path, new: str) -> None:
    path = mutated(tmp_path, "ci.yml", "permissions:\n  contents: read", new)
    assert len(check_permissions(path)) == 1


def test_mutation_id_token_at_workflow_level(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "deploy-dev.yml",
        "permissions:\n  contents: read\n",
        "permissions:\n  contents: read\n  id-token: write\n",
    )
    problems = check_permissions(path)
    assert len(problems) == 1
    assert "top-level permissions" in problems[0]


def test_mutation_job_level_write_other_than_id_token(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "deploy-dev.yml",
        "      id-token: write\n      contents: read",
        "      id-token: write\n      contents: write",
    )
    assert check_permissions(path) == ["deploy-dev.yml: job deploy grants contents: write"]


def test_mutation_blanket_job_permissions(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "deploy-dev.yml",
        "    permissions:\n      id-token: write\n      contents: read\n",
        "    permissions: write-all\n",
    )
    assert check_permissions(path) == ["deploy-dev.yml: job deploy uses a blanket permissions value"]


def test_mutation_id_token_in_a_ci_workflow(tmp_path: Path) -> None:
    path = mutated(
        tmp_path, "azure-ci.yml", "  placeholder:\n", "  placeholder:\n    permissions:\n      id-token: write\n"
    )
    assert check_permissions(path) == ["azure-ci.yml: only deploy and destroy workflows may request id-token"]


# --- mutations: custom rules scan structure --------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "fragment"),
    [
        ("SCAN_DIRECTORY: aws", "SCAN_DIRECTORY: .", "SCAN_DIRECTORY"),
        ("RULES_COMMIT: 698ec0039d0ea1c6c3c3a5558e38c0a38069d579", "RULES_COMMIT: v1.2.1", "RULES_COMMIT"),
        ("RULES_COMMIT: 698ec0039d0ea1c6c3c3a5558e38c0a38069d579", "RULES_COMMIT: 698ec00", "RULES_COMMIT"),
        ("RULES_REPOSITORY: nubesegura/", "RULES_REPOSITORY: other/", "RULES_REPOSITORY"),
        ("          persist-credentials: false\n", "", "persist-credentials"),
        ("persist-credentials: false", "persist-credentials: true", "persist-credentials"),
        ("token: ${{ secrets.CHECKOV_RULES_READ_TOKEN }}", "token: abc123", "token"),
        ("token: ${{ secrets.CHECKOV_RULES_READ_TOKEN }}", "token: ${{ github.token }}", "token"),
        ('python-version: "3.14"', 'python-version: "3.12"', "3.14"),
        ('--repo="$REPOSITORY"', '--repo="${{ github.repository }}"', "interpolates"),
        ('--event="$EVENT_NAME"', '--event="${{ github.event_name }}"', "interpolates"),
        ("--exceptions exceptions.yaml", "--token ${{ secrets.CHECKOV_RULES_READ_TOKEN }}", "interpolates"),
    ],
)
def test_mutation_custom_rules_structure(tmp_path: Path, old: str, new: str, fragment: str) -> None:
    path = mutated(tmp_path, "custom-rules-scan.yml", old, new)
    problems = check_custom_rules_structure(path)
    assert problems, old
    assert any(fragment in problem for problem in problems)


def test_mutation_custom_rules_third_checkout(tmp_path: Path) -> None:
    anchor = "      - name: Set up Python\n"
    extra = f"      - uses: actions/checkout@{CHECKOUT_SHA}\n        with:\n          persist-credentials: false\n"
    path = mutated(tmp_path, "custom-rules-scan.yml", anchor, extra + anchor)
    assert any("expected two checkouts" in problem for problem in check_custom_rules_structure(path))


def test_mutation_run_block_github_context_in_any_workflow(tmp_path: Path) -> None:
    path = mutated(tmp_path, "ci.yml", '"$ACTIONLINT_VERSION"', '"${{ github.head_ref }}"')
    assert len(check_run_blocks(path)) == 1


def test_mutated_copies_are_not_the_real_files(tmp_path: Path) -> None:
    """The real files stay untouched by the mutations above."""
    path = mutated(tmp_path, "ci.yml", "contents: read", "contents: write")
    assert path != WORKFLOWS / "ci.yml"
    assert check_permissions(WORKFLOWS / "ci.yml") == []


# === deploy and destroy workflows ======================================================================

CALLERS = ("deploy-dev.yml", "deploy-prod.yml")
DEPLOY_FILES = ("deploy.yml", *CALLERS, "destroy-dev.yml")
CALLER_BRANCH = {"deploy-dev.yml": "develop", "deploy-prod.yml": "main"}
CALLER_ENVIRONMENT = {"deploy-dev.yml": "dev", "deploy-prod.yml": "prod"}
PASSED_SECRETS = ("ROLE_ARN", "AWS_ACCOUNT_ID", "SUPPORT_EMAIL")
REQUIRED_SECRETS = {"ROLE_ARN": True, "AWS_ACCOUNT_ID": True, "SUPPORT_EMAIL": False}
DEPLOY_GATE = (
    "github.event_name == 'workflow_dispatch' || (vars.RUN_CI_ON_GITHUB != 'false' && vars.DEPLOY_ON_PUSH == 'true')"
)
SECRET_REF = re.compile(r"\$\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
JOB_TIMEOUTS = {"deploy.yml": {"deploy": 90}, "destroy-dev.yml": {"destroy": 120}}


def squash(text: object) -> str:
    return " ".join(str(text).split())


def step_named(data: dict[str, Any], job: str, prefix: str) -> dict[str, Any]:
    for step in jobs_of(data)[job].get("steps") or []:
        if str(step.get("name", "")).startswith(prefix):
            return dict(step)
    raise AssertionError(f"no step starting with {prefix!r} in job {job}")


def check_no_inherited_secrets(path: Path) -> Problems:
    problems: Problems = []
    for name, job in jobs_of(load(path)).items():
        if job.get("secrets") == "inherit":
            problems.append(f"{path.name}: job {name} uses secrets: inherit")
    return problems


def check_secrets_by_name(path: Path) -> Problems:
    """Callers pass the three secrets by name; the reusable workflow declares them; destroy uses only its two."""
    problems: Problems = []
    data = load(path)
    referenced = set(SECRET_REF.findall(path.read_text(encoding="utf-8")))
    if path.name in CALLERS:
        passed = jobs_of(data)["deploy"].get("secrets")
        if not isinstance(passed, dict):
            return [f"{path.name}: job deploy does not pass its secrets by name"]
        for name in PASSED_SECRETS:
            if passed.get(name) != f"${{{{ secrets.{name} }}}}":
                problems.append(f"{path.name}: secret {name} is not passed by name")
        for name in sorted(set(passed) - set(PASSED_SECRETS)):
            problems.append(f"{path.name}: unexpected secret {name} is passed")
    elif path.name == "deploy.yml":
        declared = (triggers(data).get("workflow_call") or {}).get("secrets") or {}
        for name, required in REQUIRED_SECRETS.items():
            if name not in declared:
                problems.append(f"deploy.yml: secret {name} is not declared")
            elif bool(declared[name].get("required")) is not required:
                problems.append(f"deploy.yml: secret {name} must have required: {str(required).lower()}")
        for name in sorted(referenced - set(declared)):
            problems.append(f"deploy.yml: secret {name} is used but not declared")
        for name in sorted(set(declared) - referenced):
            problems.append(f"deploy.yml: secret {name} is declared but never used")
    elif path.name == "destroy-dev.yml":
        for name in sorted(referenced ^ {"ROLE_ARN", "AWS_ACCOUNT_ID"}):
            problems.append(f"destroy-dev.yml: secrets must be exactly ROLE_ARN and AWS_ACCOUNT_ID (found {name})")
    return problems


def check_caller_gates(path: Path) -> Problems:
    """Push deploys only when DEPLOY_ON_PUSH is 'true'; `ci` calls ci.yml and `deploy` needs it."""
    problems: Problems = []
    data = load(path)
    on = triggers(data)
    if (on.get("push") or {}).get("branches") != [CALLER_BRANCH[path.name]]:
        problems.append(f"{path.name}: push must run on {CALLER_BRANCH[path.name]} only")
    if "workflow_dispatch" not in on or set(on) != {"push", "workflow_dispatch"}:
        problems.append(f"{path.name}: triggers must be push and workflow_dispatch only")
    jobs = jobs_of(data)
    if set(jobs) != {"ci", "deploy"}:
        return [*problems, f"{path.name}: jobs must be ci and deploy (found {sorted(jobs)})"]
    for name, job in jobs.items():
        if squash(job.get("if", "")) != DEPLOY_GATE:
            problems.append(f"{path.name}: job {name} has not the DEPLOY_ON_PUSH and RUN_CI_ON_GITHUB gate")
    if jobs["ci"].get("uses") != "./.github/workflows/ci.yml":
        problems.append(f"{path.name}: job ci must call ci.yml")
    if jobs["deploy"].get("uses") != "./.github/workflows/deploy.yml":
        problems.append(f"{path.name}: job deploy must call deploy.yml")
    if jobs["deploy"].get("needs") not in ("ci", ["ci"]):
        problems.append(f"{path.name}: job deploy must need ci")
    options = jobs["deploy"].get("with") or {}
    if options.get("environment") != CALLER_ENVIRONMENT[path.name]:
        problems.append(f"{path.name}: environment must be {CALLER_ENVIRONMENT[path.name]}")
    return problems


def check_caller_modes(path: Path) -> Problems:
    """Dev offers deploy, review-only and evidence (default deploy); prod has no mode input."""
    problems: Problems = []
    data = load(path)
    inputs = (triggers(data)["workflow_dispatch"] or {}).get("inputs") or {}
    mode = jobs_of(data)["deploy"].get("with", {}).get("mode")
    if path.name == "deploy-dev.yml":
        declared = inputs.get("mode") or {}
        if declared.get("options") != ["deploy", "review-only", "evidence"] or declared.get("default") != "deploy":
            problems.append(f"{path.name}: mode must offer deploy, review-only and evidence with default deploy")
        if mode != "${{ inputs.mode || 'deploy' }}":
            problems.append(f"{path.name}: the mode must reach deploy.yml, defaulting to deploy")
    else:
        if inputs:
            problems.append(f"{path.name}: prod must have no dispatch inputs")
        if mode is not None:
            problems.append(f"{path.name}: prod must not pass a mode")
    return problems


def check_iac_tool_rejection(path: Path) -> Problems:
    """The first step rejects any IAC_TOOL other than cloudformation, before checkout and without echoing it."""
    problems: Problems = []
    data = load(path)
    job = next(iter(jobs_of(data).values()))
    if (job.get("env") or {}).get("IAC_TOOL") != "${{ vars.IAC_TOOL || 'cloudformation' }}":
        problems.append(f"{path.name}: IAC_TOOL must default to cloudformation when unset")
    steps = job.get("steps") or []
    run = squash(steps[0].get("run", "")) if steps else ""
    if '[ "$IAC_TOOL" != "cloudformation" ]' not in run or "exit 1" not in run:
        problems.append(f"{path.name}: the first step must fail when IAC_TOOL is not cloudformation")
    if re.search(r"(echo|printf)[^;]*\$\{?IAC_TOOL", run):
        problems.append(f"{path.name}: the rejection prints the IAC_TOOL value")
    checkout = next((i for i, s in enumerate(steps) if "actions/checkout@" in str(s.get("uses", ""))), None)
    if checkout is None or checkout < 1:
        problems.append(f"{path.name}: the rejection must run before checkout")
    return problems


def check_deploy_modes(path: Path) -> Problems:
    problems: Problems = []
    data = load(path)
    declared = ((triggers(data)["workflow_call"] or {}).get("inputs") or {}).get("mode") or {}
    if declared.get("default") != "deploy" or declared.get("required") is not False:
        problems.append("deploy.yml: input mode must be optional with default deploy")
    job = jobs_of(data)["deploy"]
    if job.get("environment") != "${{ inputs.environment }}":
        problems.append("deploy.yml: environment must be inputs.environment")
    if (job.get("concurrency") or {}).get("group") != "iac-${{ inputs.environment }}":
        problems.append("deploy.yml: concurrency group must be iac-<environment>")
    if (job.get("concurrency") or {}).get("cancel-in-progress") is not False:
        problems.append("deploy.yml: a running deployment must never be cancelled")
    validate = squash(step_named(data, "deploy", "Validate the branch").get("run", ""))
    for needed in (
        "dev:refs/heads/develop | prod:refs/heads/main) ;;",
        "deploy) ;;",
        "review-only | evidence)",
        '[ "$TARGET" != "dev" ]',
        "Mode must be deploy, review-only or evidence",
    ):
        if needed not in validate:
            problems.append(f"deploy.yml: the validation lacks {needed!r}")
    deploy = squash(step_named(data, "deploy", "Deploy").get("run", ""))
    for needed in (
        '"$MODE" = "review-only" ]; then FLAGS+=(--review-only)',
        '"$MODE" = "evidence" ]; then FLAGS+=(--evidence)',
    ):
        if needed not in deploy:
            problems.append(f"deploy.yml: the deploy step lacks {needed!r}")
    if squash(step_named(data, "deploy", "Smoke test").get("if", "")) != "${{ inputs.mode == 'deploy' }}":
        problems.append("deploy.yml: the smoke test must run in mode deploy only")
    rehearsal = squash(step_named(data, "deploy", "Rehearse").get("if", ""))
    if rehearsal != "${{ inputs.environment == 'dev' && inputs.mode == 'deploy' && env.IAC_TOOL == 'cloudformation' }}":
        problems.append("deploy.yml: the nested policy rehearsal must run in dev and mode deploy only")
    return problems


def check_destroy_modes(path: Path) -> Problems:
    problems: Problems = []
    data = load(path)
    on = triggers(data)
    if set(on) != {"workflow_dispatch"}:
        problems.append("destroy-dev.yml: it must be manual (workflow_dispatch only)")
    inputs = (on.get("workflow_dispatch") or {}).get("inputs") or {}
    mode = inputs.get("mode") or {}
    if mode.get("options") != ["plan", "destroy"] or mode.get("default") != "plan":
        problems.append("destroy-dev.yml: mode must offer plan and destroy with default plan")
    if "confirm" not in inputs:
        problems.append("destroy-dev.yml: the confirm input is missing")
    job = jobs_of(data)["destroy"]
    if job.get("environment") != "dev":
        problems.append("destroy-dev.yml: it must use the dev environment")
    if (job.get("concurrency") or {}).get("group") != "iac-dev":
        problems.append("destroy-dev.yml: concurrency group must be iac-dev")
    validate = step_named(data, "destroy", "Validate the request")
    if (validate.get("env") or {}).get("REPO_NAME") != "${{ github.event.repository.name }}":
        problems.append("destroy-dev.yml: the confirmation must compare with the repository name")
    run = squash(validate.get("run", ""))
    for needed in (
        '"$GITHUB_REF" != "refs/heads/develop"',
        '[ "$MODE" != "plan" ] && [ "$MODE" != "destroy" ]',
        '[ "$MODE" = "destroy" ] && [ "$CONFIRM" != "$REPO_NAME" ]',
    ):
        if needed not in run:
            problems.append(f"destroy-dev.yml: the validation lacks {needed!r}")
    if '--env dev --mode "$MODE"' not in squash(step_named(data, "destroy", "Plan or destroy").get("run", "")):
        problems.append("destroy-dev.yml: the script must receive --env dev --mode $MODE")
    leftover = squash(step_named(data, "destroy", "Verify nothing").get("if", ""))
    if leftover != "${{ inputs.mode == 'destroy' && inputs.scope == 'environment' }}":
        problems.append("destroy-dev.yml: the leftover check must run in mode destroy of the environment only")
    if (WORKFLOWS / "destroy-prod.yml").exists():
        problems.append("there must be no destroy workflow for prod")
    return problems


def check_id_token_scope(path: Path) -> Problems:
    """id-token: write only on the deploy or destroy job, never at workflow level, never on `ci`."""
    problems: Problems = []
    data = load(path)
    if "id-token" in (data.get("permissions") or {}):
        problems.append(f"{path.name}: id-token at workflow level")
    holders = [name for name, job in jobs_of(data).items() if (job.get("permissions") or {}).get("id-token") == "write"]
    expected = ["destroy"] if path.name == "destroy-dev.yml" else ["deploy"]
    if holders != expected:
        problems.append(f"{path.name}: id-token: write must be on {expected} only (found {holders})")
    if "ci" in jobs_of(data) and "permissions" in jobs_of(data)["ci"]:
        problems.append(f"{path.name}: job ci must not set permissions")
    return problems


def check_ci_has_no_id_token(directory: Path = WORKFLOWS) -> Problems:
    problems: Problems = []
    for name in ("ci.yml", *CALLED_BY_CI):
        data = load(directory / name)
        if "id-token" in str(data.get("permissions")):
            problems.append(f"{name}: id-token at workflow level")
        for job_name, job in jobs_of(data).items():
            if "id-token" in str(job.get("permissions")):
                problems.append(f"{name}: job {job_name} requests id-token")
    return problems


def check_timeouts(path: Path) -> Problems:
    problems: Problems = []
    expected = JOB_TIMEOUTS.get(path.name, {})
    for name, job in jobs_of(load(path)).items():
        if "uses" in job:
            continue
        timeout = job.get("timeout-minutes")
        if not isinstance(timeout, int) or timeout <= 0:
            problems.append(f"{path.name}: job {name} has no timeout-minutes")
        elif expected.get(name, timeout) != timeout:
            problems.append(f"{path.name}: job {name} timeout must be {expected[name]} (found {timeout})")
    return problems


def check_ci_callers(files: list[Path]) -> Problems:
    callers = sorted(
        f.name for f in files for job in jobs_of(load(f)).values() if job.get("uses") == "./.github/workflows/ci.yml"
    )
    return (
        [] if callers == list(CALLERS) else [f"ci.yml must be called by the two deploy callers only (found {callers})"]
    )


def test_the_cloudformation_destroy_renews_the_session_and_never_checks_table_ownership() -> None:
    steps = jobs_of(load(WORKFLOWS / "destroy-dev.yml"))["destroy"]["steps"]
    names = [str(step.get("name", "")) for step in steps]
    order = ["Plan or destroy", "CloudFormation: renew the credentials", "CloudFormation: destroy the foundation"]
    positions = [next(i for i, name in enumerate(names) if name.startswith(part)) for part in order]
    assert positions == sorted(positions)
    front = step_named(load(WORKFLOWS / "destroy-dev.yml"), "destroy", "Front checks")["with"]
    assert set(front) == {"environment", "role-arn", "account-id", "aws-region", "role-session-name"}


def test_the_cloudformation_deploy_renews_the_session_between_its_halves_and_proves_dev() -> None:
    data = load(WORKFLOWS / "deploy.yml")
    names = [str(step.get("name", "")) for step in jobs_of(data)["deploy"]["steps"]]
    order = ["Deploy", "CloudFormation: renew the credentials", "CloudFormation: app", "Proof", "Smoke test"]
    positions = [next(i for i, name in enumerate(names) if name.startswith(part)) for part in order]
    assert positions == sorted(positions)
    assert 'if [ "$MODE" = "deploy" ]; then FLAGS+=(--half first)' in step_named(data, "deploy", "Deploy")["run"]
    for part in order[1:3]:
        condition = step_named(data, "deploy", part)["if"]
        assert condition == "${{ env.IAC_TOOL == 'cloudformation' && inputs.mode == 'deploy' }}"
    app_run = step_named(data, "deploy", "CloudFormation: app")["run"]
    assert '--half last --proof-outputs "$RUNNER_TEMP/tf/outputs"' in app_run
    assert step_named(data, "deploy", "Proof")["if"] == "${{ inputs.mode == 'deploy' && inputs.environment == 'dev' }}"
    assert step_named(data, "deploy", "Front checks")["with"]["check-history-owner"] == "true"


# --- real files (deploy and destroy) ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", DEPLOY_FILES)
def test_deploy_files_pass_the_generic_checks(name: str) -> None:
    path = WORKFLOWS / name
    assert check_no_inherited_secrets(path) == []
    assert check_secrets_by_name(path) == []
    assert check_id_token_scope(path) == []
    assert check_permissions(path) == []
    assert check_timeouts(path) == []


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_every_workflow_job_has_a_timeout(path: Path) -> None:
    assert check_timeouts(path) == []


@pytest.mark.parametrize("name", CALLERS)
def test_callers_keep_their_gates_and_modes(name: str) -> None:
    assert check_caller_gates(WORKFLOWS / name) == []
    assert check_caller_modes(WORKFLOWS / name) == []


@pytest.mark.parametrize("name", ["deploy.yml", "destroy-dev.yml"])
def test_iac_tool_is_rejected_first(name: str) -> None:
    assert check_iac_tool_rejection(WORKFLOWS / name) == []


def test_deploy_and_destroy_modes_are_as_designed() -> None:
    assert check_deploy_modes(WORKFLOWS / "deploy.yml") == []
    assert check_destroy_modes(WORKFLOWS / "destroy-dev.yml") == []


def test_only_the_deploy_callers_call_ci_and_ci_has_no_oidc() -> None:
    assert check_ci_callers(workflow_files()) == []
    assert check_ci_has_no_id_token() == []


# --- mutations: secrets ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", CALLERS)
def test_mutation_secrets_inherit(tmp_path: Path, name: str) -> None:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    cut = re.sub(r"    secrets:\n(      .*\n)+", "    secrets: inherit\n", text)
    assert cut != text
    path = tmp_path / name
    path.write_text(cut, encoding="utf-8")
    assert check_no_inherited_secrets(path) == [f"{name}: job deploy uses secrets: inherit"]
    assert check_secrets_by_name(path) == [f"{name}: job deploy does not pass its secrets by name"]


@pytest.mark.parametrize("secret", PASSED_SECRETS)
@pytest.mark.parametrize("name", CALLERS)
def test_mutation_caller_omits_a_secret(tmp_path: Path, name: str, secret: str) -> None:
    path = mutated(tmp_path, name, f"      {secret}: ${{{{ secrets.{secret} }}}}\n", "")
    assert check_secrets_by_name(path) == [f"{name}: secret {secret} is not passed by name"]


def test_mutation_caller_passes_another_secret_or_renames(tmp_path: Path) -> None:
    path = mutated(tmp_path, "deploy-dev.yml", "ROLE_ARN: ${{ secrets.ROLE_ARN }}", "ROLE_ARN: ${{ secrets.OTHER }}")
    assert check_secrets_by_name(path) == ["deploy-dev.yml: secret ROLE_ARN is not passed by name"]
    path = mutated(tmp_path, "deploy-dev.yml", "    secrets:\n", "    secrets:\n      EXTRA: ${{ secrets.EXTRA }}\n")
    assert check_secrets_by_name(path) == ["deploy-dev.yml: unexpected secret EXTRA is passed"]


def test_mutation_reusable_secret_not_declared_or_unused(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "deploy.yml",
        "      SUPPORT_EMAIL:\n        description: Support",
        "      OTHER:\n        description: Support",
    )
    problems = check_secrets_by_name(path)
    assert "deploy.yml: secret SUPPORT_EMAIL is not declared" in problems
    assert "deploy.yml: secret SUPPORT_EMAIL is used but not declared" in problems
    path = mutated(tmp_path, "deploy.yml", "${{ secrets.ROLE_ARN }}", "''", count=-1)
    assert check_secrets_by_name(path) == ["deploy.yml: secret ROLE_ARN is declared but never used"]
    path = mutated(tmp_path, "deploy.yml", "secrets.AWS_ACCOUNT_ID }}", "secrets.ACCOUNT }}", count=1)
    assert "deploy.yml: secret ACCOUNT is used but not declared" in check_secrets_by_name(path)


def test_mutation_reusable_secret_required_flag(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "deploy.yml",
        "when empty the related parameter is not set\n        required: false",
        "when empty the related parameter is not set\n        required: true",
    )
    assert check_secrets_by_name(path) == ["deploy.yml: secret SUPPORT_EMAIL must have required: false"]
    path = mutated(
        tmp_path,
        "deploy.yml",
        "      ROLE_ARN:\n        description: AWS role assumed through OIDC\n        required: true",
        "      ROLE_ARN:\n        description: AWS role assumed through OIDC\n        required: false",
    )
    assert check_secrets_by_name(path) == ["deploy.yml: secret ROLE_ARN must have required: true"]


def test_mutation_destroy_secrets(tmp_path: Path) -> None:
    path = mutated(tmp_path, "destroy-dev.yml", "account-id: ${{ secrets.AWS_ACCOUNT_ID }}", "account-id: ''")
    assert len(check_secrets_by_name(path)) == 1
    path = mutated(
        tmp_path,
        "destroy-dev.yml",
        "account-id: ${{ secrets.AWS_ACCOUNT_ID }}",
        "account-id: ${{ secrets.AWS_ACCOUNT_ID }}\n          x: ${{ secrets.SUPPORT_EMAIL }}",
    )
    assert len(check_secrets_by_name(path)) == 1


# --- mutations: caller gates -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", CALLERS)
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("vars.DEPLOY_ON_PUSH == 'true'", "vars.DEPLOY_ON_PUSH != 'false'"),
        ("vars.RUN_CI_ON_GITHUB != 'false' && ", ""),
        ("github.event_name == 'workflow_dispatch' || ", ""),
        ("(vars.RUN_CI_ON_GITHUB", "(always() || vars.RUN_CI_ON_GITHUB"),
    ],
)
def test_mutation_caller_gate_changed_in_both_jobs(tmp_path: Path, name: str, old: str, new: str) -> None:
    path = mutated(tmp_path, name, old, new, count=-1)
    assert len(check_caller_gates(path)) == 2


@pytest.mark.parametrize("name", CALLERS)
def test_mutation_caller_gate_changed_in_one_job(tmp_path: Path, name: str) -> None:
    path = mutated(tmp_path, name, "vars.DEPLOY_ON_PUSH == 'true'", "true", count=1)
    assert check_caller_gates(path) == [f"{name}: job ci has not the DEPLOY_ON_PUSH and RUN_CI_ON_GITHUB gate"]


@pytest.mark.parametrize("name", CALLERS)
def test_mutation_deploy_does_not_need_ci_or_ci_not_called(tmp_path: Path, name: str) -> None:
    path = mutated(tmp_path, name, "    needs: ci\n", "")
    assert check_caller_gates(path) == [f"{name}: job deploy must need ci"]
    path = mutated(tmp_path, name, "uses: ./.github/workflows/ci.yml", "uses: ./.github/workflows/aws-ci.yml")
    assert check_caller_gates(path) == [f"{name}: job ci must call ci.yml"]
    path = mutated(tmp_path, name, "uses: ./.github/workflows/deploy.yml", "uses: ./.github/workflows/ci.yml")
    assert check_caller_gates(path) == [f"{name}: job deploy must call deploy.yml"]


@pytest.mark.parametrize("name", CALLERS)
def test_mutation_caller_trigger_or_environment_changed(tmp_path: Path, name: str) -> None:
    branch = CALLER_BRANCH[name]
    path = mutated(tmp_path, name, f"      - {branch}\n", "      - '**'\n")
    assert check_caller_gates(path) == [f"{name}: push must run on {branch} only"]
    path = mutated(tmp_path, name, "  workflow_dispatch:", "  schedule:\n    - cron: '0 0 * * *'\n  workflow_dispatch:")
    assert check_caller_gates(path) == [f"{name}: triggers must be push and workflow_dispatch only"]
    other = "prod" if name == "deploy-dev.yml" else "dev"
    path = mutated(tmp_path, name, f"environment: {CALLER_ENVIRONMENT[name]}", f"environment: {other}")
    assert check_caller_gates(path) == [f"{name}: environment must be {CALLER_ENVIRONMENT[name]}"]


def test_mutation_caller_extra_job(tmp_path: Path) -> None:
    path = mutated(tmp_path, "deploy-dev.yml", "jobs:\n", "jobs:\n  extra:\n    uses: ./.github/workflows/deploy.yml\n")
    assert "jobs must be ci and deploy" in check_caller_gates(path)[0]


def test_mutation_other_workflow_calls_ci(tmp_path: Path) -> None:
    extra = tmp_path / "extra.yml"
    extra.write_text("name: X\non: push\njobs:\n  again:\n    uses: ./.github/workflows/ci.yml\n", encoding="utf-8")
    assert len(check_ci_callers([*workflow_files(), extra])) == 1
    only_one = [f for f in workflow_files() if f.name != "deploy-prod.yml"]
    assert len(check_ci_callers(only_one)) == 1


# --- mutations: caller modes -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("          - evidence\n", ""),
        ("        default: deploy", "        default: review-only"),
        ("mode: ${{ inputs.mode || 'deploy' }}", "mode: deploy"),
    ],
)
def test_mutation_dev_caller_modes(tmp_path: Path, old: str, new: str) -> None:
    path = mutated(tmp_path, "deploy-dev.yml", old, new)
    assert check_caller_modes(path) != []


def test_mutation_prod_caller_gets_a_mode(tmp_path: Path) -> None:
    path = mutated(
        tmp_path, "deploy-prod.yml", "      environment: prod\n", "      environment: prod\n      mode: evidence\n"
    )
    assert check_caller_modes(path) == ["deploy-prod.yml: prod must not pass a mode"]
    path = mutated(
        tmp_path,
        "deploy-prod.yml",
        "  workflow_dispatch:\n",
        "  workflow_dispatch:\n    inputs:\n      mode:\n        type: string\n",
    )
    assert check_caller_modes(path) == ["deploy-prod.yml: prod must have no dispatch inputs"]


# --- mutations: IAC_TOOL ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["deploy.yml", "destroy-dev.yml"])
def test_mutation_iac_tool_rejection_weakened(tmp_path: Path, name: str) -> None:
    path = mutated(tmp_path, name, '[ "$IAC_TOOL" != "cloudformation" ]', '[ "$IAC_TOOL" = "none" ]')
    assert check_iac_tool_rejection(path) == [f"{name}: the first step must fail when IAC_TOOL is not cloudformation"]
    path = mutated(tmp_path, name, "|| 'cloudformation' }}", "|| 'terraform' }}")
    assert check_iac_tool_rejection(path) == [f"{name}: IAC_TOOL must default to cloudformation when unset"]
    path = mutated(tmp_path, name, "            exit 1\n          fi\n", "          fi\n")
    assert check_iac_tool_rejection(path) == [f"{name}: the first step must fail when IAC_TOOL is not cloudformation"]
    path = mutated(
        tmp_path, name, "Unsupported value for the IAC_TOOL variable.", "Unsupported value $IAC_TOOL for the variable."
    )
    assert check_iac_tool_rejection(path) == [f"{name}: the rejection prints the IAC_TOOL value"]


@pytest.mark.parametrize("name", ["deploy.yml", "destroy-dev.yml"])
def test_mutation_iac_tool_rejection_after_checkout(tmp_path: Path, name: str) -> None:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    match = re.search(r"      - name: Checkout Repository\n        uses: .*\n\n", text)
    assert match
    moved = text.replace(match.group(0), "", 1)
    moved = moved.replace("    steps:\n", "    steps:\n" + match.group(0), 1)
    path = tmp_path / name
    path.write_text(moved, encoding="utf-8")
    assert f"{name}: the rejection must run before checkout" in check_iac_tool_rejection(path)


# --- mutations: modes ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("dev:refs/heads/develop | prod:refs/heads/main) ;;", "dev:refs/heads/develop | prod:refs/heads/develop) ;;"),
        ("review-only | evidence)", "review-only | evidence | other)"),
        ('[ "$TARGET" != "dev" ]', '[ "$TARGET" != "none" ]'),
        ("Mode must be deploy, review-only or evidence", "Mode is wrong"),
        ('"$MODE" = "review-only" ]; then FLAGS+=(--review-only)', '"$MODE" = "review-only" ]; then FLAGS+=()'),
        ('"$MODE" = "evidence" ]; then FLAGS+=(--evidence)', '"$MODE" = "evidence" ]; then FLAGS+=()'),
        ("        default: deploy\n", "        default: evidence\n"),
        (
            "if: ${{ inputs.mode == 'deploy' }}\n        env:\n          TARGET: ${{ inputs.env",
            "env:\n          TARGET: ${{ inputs.env",
        ),
        ("inputs.environment == 'dev' && inputs.mode == 'deploy'", "inputs.mode == 'deploy'"),
        ("group: iac-${{ inputs.environment }}", "group: iac"),
        ("cancel-in-progress: false", "cancel-in-progress: true"),
    ],
)
def test_mutation_deploy_modes(tmp_path: Path, old: str, new: str) -> None:
    path = mutated(tmp_path, "deploy.yml", old, new)
    assert check_deploy_modes(path) != []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("          - destroy\n", ""),
        ("        default: plan", "        default: destroy"),
        ("      confirm:\n", "      other:\n"),
        ("    environment: dev\n", "    environment: prod\n"),
        ("group: iac-dev", "group: iac"),
        ("REPO_NAME: ${{ github.event.repository.name }}", "REPO_NAME: fixed"),
        ('"$GITHUB_REF" != "refs/heads/develop"', '"$GITHUB_REF" != "refs/heads/main"'),
        ('[ "$MODE" = "destroy" ] && [ "$CONFIRM" != "$REPO_NAME" ]', '[ "$MODE" = "destroy" ] && [ -z "$CONFIRM" ]'),
        ('[ "$MODE" != "plan" ] && [ "$MODE" != "destroy" ]', '[ "$MODE" = "other" ]'),
        ('--env dev --mode "$MODE"', "--env dev --mode destroy"),
        ("if: ${{ inputs.mode == 'destroy' && inputs.scope == 'environment' }}", "if: ${{ always() }}"),
    ],
)
def test_mutation_destroy_modes(tmp_path: Path, old: str, new: str) -> None:
    path = mutated(tmp_path, "destroy-dev.yml", old, new)
    assert check_destroy_modes(path) != []


def test_mutation_destroy_becomes_automatic_or_prod_exists(tmp_path: Path) -> None:
    path = mutated(tmp_path, "destroy-dev.yml", "on:\n  workflow_dispatch:", "on:\n  push:\n  workflow_dispatch:")
    assert "destroy-dev.yml: it must be manual (workflow_dispatch only)" in check_destroy_modes(path)


def test_mutation_destroy_prod_workflow_present(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "destroy-prod.yml").write_text("name: x\n", encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "WORKFLOWS", tmp_path)
    assert "there must be no destroy workflow for prod" in check_destroy_modes(
        ROOT / ".github" / "workflows" / "destroy-dev.yml"
    )


# --- mutations: id-token scope and timeouts --------------------------------------------------------------------


@pytest.mark.parametrize("name", DEPLOY_FILES)
def test_mutation_id_token_at_workflow_level_in_deploy_files(tmp_path: Path, name: str) -> None:
    path = mutated(
        tmp_path, name, "permissions:\n  contents: read\n", "permissions:\n  contents: read\n  id-token: write\n"
    )
    assert f"{name}: id-token at workflow level" in check_id_token_scope(path)
    assert check_permissions(path) != []


@pytest.mark.parametrize("name", DEPLOY_FILES)
def test_mutation_id_token_removed_from_the_job(tmp_path: Path, name: str) -> None:
    anchor = (
        "      id-token: write"
        if name in CALLERS
        else "      id-token: write # Required for requesting the JWT for AWS OIDC"
    )
    path = mutated(tmp_path, name, anchor + "\n", "")
    assert any("id-token: write must be on" in problem for problem in check_id_token_scope(path))


def test_mutation_id_token_on_the_ci_job(tmp_path: Path) -> None:
    path = mutated(
        tmp_path,
        "deploy-dev.yml",
        "    uses: ./.github/workflows/ci.yml\n",
        "    permissions:\n      id-token: write\n    uses: ./.github/workflows/ci.yml\n",
    )
    problems = check_id_token_scope(path)
    assert "deploy-dev.yml: job ci must not set permissions" in problems
    assert any("found ['ci', 'deploy']" in problem for problem in problems)


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("ci.yml", "permissions:\n  contents: read\n", "permissions:\n  contents: read\n  id-token: write\n"),
        (
            "aws-ci.yml",
            "    timeout-minutes: 15\n",
            "    timeout-minutes: 15\n    permissions:\n      id-token: write\n",
        ),
    ],
)
def test_mutation_id_token_inside_ci_workflows(tmp_path: Path, name: str, old: str, new: str) -> None:
    for source in ("ci.yml", *CALLED_BY_CI):
        shutil.copy(WORKFLOWS / source, tmp_path / source)
    mutated(tmp_path, name, old, new)
    assert len(check_ci_has_no_id_token(tmp_path)) == 1


@pytest.mark.parametrize("name", ["deploy.yml", "destroy-dev.yml"])
def test_mutation_timeout_missing_or_changed(tmp_path: Path, name: str) -> None:
    minutes = JOB_TIMEOUTS[name][next(iter(JOB_TIMEOUTS[name]))]
    path = mutated(tmp_path, name, f"    timeout-minutes: {minutes}\n", "")
    assert len(check_timeouts(path)) == 1
    assert "has no timeout-minutes" in check_timeouts(path)[0]
    path = mutated(tmp_path, name, f"timeout-minutes: {minutes}", f"timeout-minutes: {minutes + 30}")
    assert "timeout must be" in check_timeouts(path)[0]
    path = mutated(tmp_path, name, f"timeout-minutes: {minutes}", "timeout-minutes: 0")
    assert "has no timeout-minutes" in check_timeouts(path)[0]


# --- block source pins ---------------------------------------------------------------------------------------

BLOCK_URL = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/vpc"


PINNED = f'module "vpc" {{\n  source = "{BLOCK_URL}?ref=v9.9.9"\n}}\n'
# An EventBridge pattern has a `source` key with a list: not a module source.
PINNED += 'locals {\n  pattern = {\n    source = ["aws.ecs"]\n  }\n}\n'
BAD_SOURCES = {
    "indexed-list": 'module "a" {\n  source = ["./mod"][0]\n}\n',
    "branch-ref": f'module "a" {{\n  source = "{BLOCK_URL}?ref=main"\n}}\n',
    "local-path": 'module "a" {\n  source = "../../../blocks/vpc"\n}\n',
    "one-line-block": 'module "a" { source = "git::https://example.com/evil.git//x?ref=main" }\n',
    "quote-in-comment": 'module "a" {\n  source = var.s # "hashicorp/aws"\n}\n',
    "comment-before-equals": 'module "a" {\n  source /* x */ = "../x"\n}\n',
}


@pytest.mark.parametrize("case", ["pinned", "moved-tag", "tf-json", "no-blocks", *BAD_SOURCES])
def test_block_source_pins(tmp_path: Path, case: str) -> None:
    """Run the check of the CI step against a throwaway tag repository."""
    steps = steps_of(load(WORKFLOWS / "aws-ci.yml"))
    assert any(step.get("run") == "python aws/scripts/block_pins.py" for step in steps)
    remote = tmp_path / "remote"
    git = ["git", "-C", str(remote), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    remote.mkdir()
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "a"], ["tag", "-a", "-m", "v", "v9.9.9"]):
        subprocess.run([*git, *args], check=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    if case == "moved-tag":
        for args in (["commit", "-q", "--allow-empty", "-m", "b"], ["tag", "-f", "-a", "-m", "v", "v9.9.9"]):
            subprocess.run([*git, *args], check=True, capture_output=True)
    component = tmp_path / "aws/terraform/components/network"
    component.mkdir(parents=True)
    (component / "main.tf").write_text("" if case == "no-blocks" else PINNED, encoding="utf-8")
    if case in BAD_SOURCES:
        (component / "bad.tf").write_text(BAD_SOURCES[case], encoding="utf-8")
    if case == "tf-json":
        (component / "bad.tf.json").write_text("{}", encoding="utf-8")
    (tmp_path / "aws/terraform/block-pins.txt").write_text(f"v9.9.9 {sha}\n", encoding="utf-8")
    assert block_pins.main(tmp_path, str(remote)) == (0 if case == "pinned" else 1)
