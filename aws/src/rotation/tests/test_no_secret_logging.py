"""The rotation code never logs a connection string, a password or the secret JSON."""

import ast
import re
from pathlib import Path

HANDLER = Path(__file__).resolve().parents[1] / "db_rotation" / "handler.py"
LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
SENSITIVE = re.compile(
    r"dsn|conninfo|connection_?string|database_url|secret_?string|secret_?value|password|passwd"
    r"|credential|current|pending|master",
    re.IGNORECASE,
)


def _log_calls() -> list[ast.Call]:
    tree = ast.parse(HANDLER.read_text(encoding="utf-8"))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in LOG_METHODS
        and "log" in ast.unparse(node.func.value).lower()
    ]


def test_scanner_sees_the_logging_calls_of_the_handler() -> None:
    assert len(_log_calls()) > 5


def test_log_arguments_are_never_a_secret_or_a_secret_dictionary() -> None:
    for call in _log_calls():
        for argument in call.args[1:] + [kw.value for kw in call.keywords]:
            # A whole secret dictionary is the risk; a single non-secret key such as the user name
            # (pending["username"]) is allowed.
            if isinstance(argument, ast.Subscript):
                assert ast.unparse(argument.slice) in {"'username'", "'host'", "'dbname'"}, (
                    f"line {call.lineno}"
                )
            elif isinstance(argument, ast.Name):
                assert not SENSITIVE.search(argument.id), f"line {call.lineno}"
        first = call.args[0]
        assert not isinstance(first, ast.JoinedStr), f"line {call.lineno}"
