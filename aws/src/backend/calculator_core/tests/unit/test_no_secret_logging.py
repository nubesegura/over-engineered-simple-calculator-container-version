"""Application, migration and service code never logs a connection string or secret JSON."""

import ast
import logging
import re
from pathlib import Path

import pytest

from calculator_core.config import migrate_job

LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
SENSITIVE = re.compile(
    r"dsn|conninfo|connection_?string|conn_?str|database_url|secret|password|passwd|credential",
    re.IGNORECASE,
)
# tests/unit -> tests -> calculator_core -> backend
BACKEND = Path(__file__).resolve().parents[3]
SCANNED = [BACKEND / "calculator_core" / "src", BACKEND / "services"]


def _log_calls(tree: ast.AST) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in LOG_METHODS
        and "log" in ast.unparse(node.func.value).lower()
    ]


def _offences() -> list[str]:
    found: list[str] = []
    for root in SCANNED:
        for path in sorted(root.rglob("*.py")):
            for call in _log_calls(ast.parse(path.read_text(encoding="utf-8"))):
                for argument in call.args[1:] + [kw.value for kw in call.keywords]:
                    names = {
                        node.id if isinstance(node, ast.Name) else node.attr
                        for node in ast.walk(argument)
                        if isinstance(node, ast.Name | ast.Attribute)
                    }
                    if any(SENSITIVE.search(name) for name in names):
                        found.append(f"{path.relative_to(BACKEND)}:{call.lineno}")
                first = call.args[0] if call.args else None
                if isinstance(first, ast.JoinedStr) and SENSITIVE.search(ast.unparse(first)):
                    found.append(f"{path.relative_to(BACKEND)}:{call.lineno}")
    return found


def test_scanner_sees_the_logging_calls_of_the_code_base() -> None:
    calls = sum(
        len(_log_calls(ast.parse(path.read_text(encoding="utf-8"))))
        for root in SCANNED
        for path in root.rglob("*.py")
    )

    assert calls > 10


def test_no_log_call_passes_a_connection_string_password_or_secret() -> None:
    assert _offences() == []


def test_failed_migration_job_logs_the_error_type_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    password = "p4ss-w0rd-canary"  # noqa: S105

    def failing_settings(_env: object) -> migrate_job.MigrateSettings:
        raise RuntimeError(f"postgresql://master:{password}@db:5432/calc")

    monkeypatch.setattr(migrate_job, "load_migrate_settings", failing_settings)
    monkeypatch.setattr(migrate_job, "configure_logging", lambda *_args: None)

    with caplog.at_level(logging.DEBUG):
        assert migrate_job.main() == 1

    assert password not in caplog.text
    assert "postgresql://" not in caplog.text
    assert "RuntimeError" in caplog.text
