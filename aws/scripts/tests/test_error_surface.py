"""S1 log hygiene: a static scan that fails when a script or a workflow prints an output variable.

Two scans, both returning a list of problems (empty on the real tree, non-empty on every mutation fixture):

* Python (`aws/scripts/*.py`, tests excluded): a call that prints or logs (`print`, `emit`, `print_line`, a
  logger method, `sys.stdout.write`) whose arguments mention a sensitive name (stack outputs, secrets, tokens,
  passwords, connection strings, account ids, ARNs) outside a sanitizing call (`redact`, `scrub`, `mask_line`,
  `len`, `type`). The masked-output helpers of `mask.py` are the only way a value may reach a print.
* Shell (`run:` blocks of the workflows and composite actions): `echo` or `printf` of a sensitive variable
  to the log, `GITHUB_OUTPUT`, `GITHUB_ENV` or the step summary, a `${{ secrets.* }}` or `${{ *.outputs.* }}`
  expression in such a line, and an AWS read that prints its answer without capturing it. A `::add-mask::` line is the
  masking command itself and is always fine; a variable that ends in `_SET` is a presence flag, never a value.

An allowlist entry needs a written reason and must still be needed (a stale entry fails the test).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
ACTIONS = ROOT / ".github" / "actions"

Problems = list[str]

SENSITIVE_PY = re.compile(
    r"(?i)(^|_)(outputs?|secrets?|tokens?|passwords?|passwd|credentials?|conn(ection)?(_?str(ing)?)?|dsn"
    r"|account(_?id)?|arns?)(_|$)"
)
SENSITIVE_SH = re.compile(
    r"(?i)(^|_)(secrets?|tokens?|passwords?|passwd|arn|account(_id)?|outputs|stack_outputs?|conn(ection)?"
    r"(_?str(ing)?)?|dsn)(_|$)|^outputs?_"
)
SANITIZERS = {"redact", "scrub", "mask_line", "len", "type", "bool"}
PRINTERS = {"print", "emit", "print_line"}
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log", "emit", "write"}
LOG_RECEIVERS = {"log", "logger", "LOGGER", "logging", "stdout", "stderr", "services"}

# (file, variable) -> why the line is not a leak. Every entry must still match a finding.
SHELL_ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "actions/front-checks/action.yml",
        "secret",
    ): "the loop variable holds the NAME of the secret (ROLE_ARN or AWS_ACCOUNT_ID), never its value",
}
PY_ALLOWLIST: dict[tuple[str, str], str] = {}


# --- python scan -----------------------------------------------------------------------------------------------


def _call_name(node: ast.Call) -> tuple[str, str]:
    """Return (method or function name, receiver name or empty)."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id, ""
    if isinstance(func, ast.Attribute):
        receiver = func.value
        if isinstance(receiver, ast.Name):
            return func.attr, receiver.id
        if isinstance(receiver, ast.Attribute):
            return func.attr, receiver.attr
        return func.attr, ""
    return "", ""


def _is_printer(node: ast.Call) -> bool:
    name, receiver = _call_name(node)
    if name in PRINTERS and receiver in ("", "services", "self"):
        return True
    return name in LOG_METHODS and receiver in LOG_RECEIVERS


def _sensitive_names(node: ast.AST) -> Iterator[str]:
    """Sensitive identifiers inside an expression, skipping everything under a sanitizing call."""
    if isinstance(node, ast.Call) and _call_name(node)[0] in SANITIZERS:
        return
    if isinstance(node, ast.Name) and SENSITIVE_PY.search(node.id):
        yield node.id
    elif isinstance(node, ast.Attribute) and SENSITIVE_PY.search(node.attr):
        yield node.attr
    for child in ast.iter_child_nodes(node):
        yield from _sensitive_names(child)


def _printed_arguments(node: ast.Call) -> list[ast.expr]:
    values = list(node.args)
    values += [k.value for k in node.keywords if k.arg not in ("file", "flush", "end", "sep")]
    return values


def scan_python(source: str, name: str) -> Problems:
    problems: Problems = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and _is_printer(node)):
            continue
        for argument in _printed_arguments(node):
            for found in _sensitive_names(argument):
                if (name, found) in PY_ALLOWLIST:
                    continue
                problems.append(f"{name}:{node.lineno}: prints or logs {found!r}")
    return problems


def script_files() -> list[Path]:
    return sorted(SCRIPTS.glob("*.py"))


# --- shell scan ------------------------------------------------------------------------------------------------

PRINT_COMMAND = re.compile(r"(?<![\w-])(echo|printf)\b(.*)")
VARIABLE = re.compile(r"\$(?:\{!?([A-Za-z_]\w*)[^}]*\}|([A-Za-z_]\w*))")
EXPRESSION = re.compile(r"\$\{\{\s*([^}]*?)\s*\}\}")
GITHUB_SINK = re.compile(r">>?\s*\"?\$\{?GITHUB_(OUTPUT|ENV|STEP_SUMMARY)\b")
AWS_READ = re.compile(
    r"\baws\s+(\w+\s+)?(describe-stacks|get-secret-value|get-parameters?|list-exports|get-caller-identity)"
)


def _is_sensitive_variable(name: str) -> bool:
    return not name.endswith("_SET") and bool(SENSITIVE_SH.search(name))


def _logical_lines(run: str) -> Iterator[str]:
    """Join continuation lines; drop comment-only lines."""
    pending = ""
    for raw in run.splitlines():
        line = raw.rstrip()
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        full = (pending + line).strip()
        pending = ""
        if full and not full.startswith("#"):
            yield full


def _goes_to_a_log_or_summary(line: str, tail: str) -> bool:
    if GITHUB_SINK.search(line):
        return True
    return not (re.search(r"\|\s*(?!tee\b)\w", tail) or re.search(r">>?\s*\"?[^&\s]", tail))


def scan_run(run: str, where: str) -> Problems:
    """Problems of one run: block; `where` is the file and the step used in messages and allowlist keys."""
    file_name = where.split("::")[0]
    problems: Problems = []
    for line in _logical_lines(run):
        if "::add-mask::" in line:
            continue
        match = PRINT_COMMAND.search(line)
        if match:
            tail = match.group(2)
            if _goes_to_a_log_or_summary(line, tail):
                names = [a or b for a, b in VARIABLE.findall(tail)]
                names += [f"expression {e}" for e in EXPRESSION.findall(tail) if _expression_is_sensitive(e)]
                for name in names:
                    sensitive = name.startswith("expression ") or _is_sensitive_variable(name)
                    if sensitive and (file_name, name) not in SHELL_ALLOWLIST:
                        problems.append(f"{where}: prints {name} -> {line[:80]}")
        elif AWS_READ.search(line) and not re.search(r"\$\(|=\s*\$|>|\|", line):
            problems.append(f"{where}: an AWS read prints its answer -> {line[:80]}")
    return problems


def _expression_is_sensitive(expression: str) -> bool:
    return bool(re.match(r"secrets\.", expression) or ".outputs." in expression or expression.startswith("outputs."))


def _run_blocks(data: dict[Any, Any]) -> Iterator[tuple[str, str]]:
    steps: list[dict[str, Any]] = []
    for job in (data.get("jobs") or {}).values():
        steps.extend(job.get("steps") or [])
    steps.extend(((data.get("runs") or {}).get("steps")) or [])
    for index, step in enumerate(steps):
        if "run" in step:
            yield str(step.get("name", f"step {index}")), str(step["run"])


def scan_workflow(path: Path, label: str | None = None) -> Problems:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    label = label or _label(path)
    problems: Problems = []
    for step_name, run in _run_blocks(data):
        problems.extend(scan_run(run, f"{label}::{step_name}"))
    return problems


def workflow_and_action_files() -> list[Path]:
    return [*sorted(WORKFLOWS.glob("*.yml")), *sorted(ACTIONS.glob("*/action.yml"))]


def _label(path: Path) -> str:
    return path.relative_to(ROOT / ".github").as_posix()


def real_shell_problems() -> Problems:
    found: Problems = []
    for path in workflow_and_action_files():
        found.extend(scan_workflow(path, _label(path)))
    return found


# --- real tree -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", script_files(), ids=lambda p: p.name)
def test_scripts_do_not_print_output_variables(path: Path) -> None:
    assert scan_python(path.read_text(encoding="utf-8"), path.name) == []


@pytest.mark.parametrize("path", workflow_and_action_files(), ids=_label)
def test_workflow_run_blocks_do_not_print_output_variables(path: Path) -> None:
    assert scan_workflow(path, _label(path)) == []


def test_there_are_scripts_and_workflows_to_scan() -> None:
    assert {"cfn_deploy.py", "cfn_destroy.py", "mask.py", "front_checks.py"} <= {p.name for p in script_files()}
    assert {"deploy.yml", "destroy-dev.yml"} <= {p.name for p in workflow_and_action_files()}
    assert not any(p.name.startswith("test_") for p in script_files())


def test_every_allowlist_entry_has_a_reason_and_is_still_needed() -> None:
    for key, reason in {**SHELL_ALLOWLIST, **PY_ALLOWLIST}.items():
        assert len(reason) > 20, key
    used: set[tuple[str, str]] = set()
    for path in workflow_and_action_files():
        for step_name, run in _run_blocks(yaml.safe_load(path.read_text(encoding="utf-8"))):
            saved = dict(SHELL_ALLOWLIST)
            SHELL_ALLOWLIST.clear()
            try:
                for problem in scan_run(run, f"{_label(path)}::{step_name}"):
                    match = re.search(r": prints (\S+) ->", problem)
                    if match:
                        used.add((_label(path), match.group(1)))
            finally:
                SHELL_ALLOWLIST.update(saved)
    assert set(SHELL_ALLOWLIST) <= used, "a shell allowlist entry no longer matches any line"


# --- mutation fixtures: python ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "print(outputs)",
        "print(f'bucket {outputs[\"Bucket\"]}')",
        "print(f'role {role_arn}')",
        "emit(f'secret is {secret_value}')",
        "services.emit(stack.outputs)",
        "print_line(token)",
        "LOGGER.info('connection %s', connection_string)",
        "logging.error(password)",
        "logger.exception(f'account {account_id}')",
        "sys.stdout.write(db_secret)",
        "print('x', ecr.account)",
        "print(foo.stack_outputs)",
    ],
)
def test_mutation_python_print_of_a_sensitive_value_is_reported(line: str) -> None:
    problems = scan_python(f"def f():\n    {line}\n", "mutant.py")
    assert len(problems) == 1, line
    assert "mutant.py:2" in problems[0]


@pytest.mark.parametrize(
    "line",
    [
        "print(redact(str(outputs)))",
        "emit(masker.scrub(f'{secret_value}'))",
        "print(f'{len(outputs)} outputs read')",
        "print(f'failed: {type(exc).__name__}', file=sys.stderr)",
        "emit('Migration task finished with exit code 0')",
        "value = outputs['Bucket']",
        "other(outputs)",
        "print('the account check passed')",
    ],
)
def test_python_scan_accepts_sanitized_or_unrelated_calls(line: str) -> None:
    assert scan_python(f"def f():\n    {line}\n", "ok.py") == []


def test_python_scan_checks_stderr_prints_too() -> None:
    assert len(scan_python("print(token, file=sys.stderr)\n", "m.py")) == 1


# --- mutation fixtures: shell ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        'echo "bucket $BUCKET_OUTPUTS"',
        'echo "role $ROLE_ARN"',
        'echo "account ${AWS_ACCOUNT_ID}"',
        'echo "secret $DB_SECRET"',
        'printf "%s\\n" "$API_TOKEN"',
        'echo "::notice::password is $PASSWORD"',
        'echo "conn $CONNECTION_STRING"',
        'echo "arn=$TOPIC_ARN" >> "$GITHUB_OUTPUT"',
        'echo "arn=$TOPIC_ARN" >> $GITHUB_STEP_SUMMARY',
        'echo "x=${STACK_OUTPUTS}" >> "$GITHUB_ENV"',
        'echo "${{ secrets.ROLE_ARN }}"',
        'echo "${{ steps.deploy.outputs.bucket }}"',
        'echo "$ROLE_ARN" >&2',
        'ACTUAL=1; echo "$ACTUAL_ACCOUNT"',
        "aws cloudformation describe-stacks --stack-name x",
        "aws secretsmanager get-secret-value --secret-id x",
        "aws ssm get-parameter --name /x",
        "aws sts get-caller-identity",
    ],
)
def test_mutation_shell_print_of_a_sensitive_value_is_reported(line: str) -> None:
    problems = scan_run(f"set -e\n{line}\n", "mutant.yml::step")
    assert len(problems) >= 1, line
    assert all(problem.startswith("mutant.yml::step:") for problem in problems)


@pytest.mark.parametrize(
    "line",
    [
        'echo "::add-mask::$ACTUAL_ACCOUNT"',
        'echo "present=$ROLE_ARN_SET"',
        'echo "mode=$MODE"',
        'echo "$RUNNER_TEMP/bin" >> "$GITHUB_PATH"',
        'echo "$TOKEN" | sha256sum',
        'echo "$ROLE_ARN" > "$RUNNER_TEMP/file"',
        "printf '%s\\n' \"$output\" | tail -n 1",
        "ACTUAL_ACCOUNT=$(aws sts get-caller-identity --query Account --output text)",
        "aws cloudformation describe-stacks --stack-name x > out.json",
        "echo \"::error::Secret 'ROLE_ARN' is not set\"",
        "# echo $ROLE_ARN",
    ],
)
def test_shell_scan_accepts_masking_flags_pipes_files_and_comments(line: str) -> None:
    assert scan_run(f"{line}\n", "ok.yml::step") == []


def test_mutation_shell_continuation_line_is_joined() -> None:
    problems = scan_run('echo "value" \\\n  "$ROLE_ARN"\n', "mutant.yml::step")
    assert len(problems) == 1


def test_mutation_workflow_file_with_a_leaking_step(tmp_path: Path) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    path = workflows / "leak.yml"
    path.write_text(
        "name: x\non: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n"
        '      - name: Show\n        run: echo "role $ROLE_ARN"\n',
        encoding="utf-8",
    )
    assert scan_workflow(path, "workflows/leak.yml") == [
        'workflows/leak.yml::Show: prints ROLE_ARN -> echo "role $ROLE_ARN"'
    ]


def test_mutation_a_real_workflow_with_an_added_echo_fails(tmp_path: Path) -> None:
    source = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
    anchor = 'python aws/scripts/smoke_test.py --env "$TARGET"'
    assert anchor in source
    path = tmp_path / "deploy.yml"
    path.write_text(source.replace(anchor, anchor + '\n          echo "role $ROLE_ARN"'), encoding="utf-8")
    problems = scan_workflow(path, "workflows/deploy.yml")
    assert len(problems) == 1
    assert "Smoke test" in problems[0]


def test_mutation_a_real_script_with_an_added_print_fails() -> None:
    source = (SCRIPTS / "cfn_deploy.py").read_text(encoding="utf-8")
    assert scan_python(source + "\n\ndef leak(outputs: dict[str, str]) -> None:\n    print(outputs)\n", "cfn_deploy.py")


def test_mutation_allowlist_entry_that_no_longer_matches_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        SHELL_ALLOWLIST, ("workflows/ci.yml", "ROLE_ARN"), "a stale entry that matches no line any more"
    )
    with pytest.raises(AssertionError, match="no longer matches"):
        test_every_allowlist_entry_has_a_reason_and_is_still_needed()
