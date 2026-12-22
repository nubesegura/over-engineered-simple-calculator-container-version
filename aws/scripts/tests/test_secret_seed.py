from __future__ import annotations

import json
from typing import Any

import pytest

import secret_seed
from fakes import client_error

ARGS = ["--secret-id", "sm-test", "--db-host", "db.example.internal", "--db-port", "5432", "--db-name", "calculator"]
PASSWORD = "A1" * 16


class FakeSecrets:
    """`stages` is consumed by each describe_secret; the last entry repeats."""

    def __init__(
        self,
        *stages: dict[str, list[str]],
        error: str | None = None,
        put_error: str | None = None,
        deleted: bool = False,
        arn: str = "arn-one",
    ) -> None:
        self.stages = list(stages) or [{}]
        self.error = error
        self.put_error = put_error
        self.extra: dict[str, Any] = {"ARN": arn, **({"DeletedDate": "2026-12-22"} if deleted else {})}
        self.writes: list[dict[str, Any]] = []

    def describe_secret(self, **_: Any) -> dict[str, Any]:
        if self.error:
            raise client_error(self.error, message="secret detail", operation="DescribeSecret")
        stages = self.stages.pop(0) if len(self.stages) > 1 else self.stages[0]
        return {**self.extra, "VersionIdsToStages": stages}

    def get_random_password(self, **kwargs: Any) -> dict[str, str]:
        assert kwargs == {"PasswordLength": 32, "ExcludePunctuation": True}
        return {"RandomPassword": PASSWORD}

    def put_secret_value(self, **kwargs: Any) -> None:
        if self.put_error:
            raise client_error(self.put_error, message="secret detail", operation="PutSecretValue")
        self.writes.append(kwargs)


def run(client: FakeSecrets) -> tuple[int, str]:
    lines: list[str] = []
    code = secret_seed.main(ARGS, factory=lambda *_: client, emit=lines.append)
    return code, "\n".join(lines)


def test_writes_the_cloudformation_keys_once_and_prints_no_password() -> None:
    client = FakeSecrets({"v0": ["AWSPENDING"]})
    code, output = run(client)
    assert code == 0 and PASSWORD not in output
    assert len(client.writes) == 1
    assert json.loads(client.writes[0]["SecretString"]) == {
        "dbname": "calculator",
        "engine": "postgres",
        "host": "db.example.internal",
        "port": 5432,
        "username": "calc_app",
        "password": PASSWORD,
    }


@pytest.mark.parametrize("stages", [[{"v1": ["AWSCURRENT"]}], [{}, {"v1": ["AWSCURRENT"]}]])
def test_never_overwrites_a_current_value(stages: list[dict[str, list[str]]]) -> None:
    client = FakeSecrets(*stages)
    assert run(client)[0] == 0
    assert client.writes == []


def test_an_aws_error_exits_1_with_the_code_only() -> None:
    code, output = run(FakeSecrets(error="AccessDeniedException"))
    assert code == 1
    assert "AccessDeniedException in DescribeSecret" in output and "secret detail" not in output


def test_the_idempotency_token_follows_the_arn_not_the_name() -> None:
    clients = [FakeSecrets(), FakeSecrets(), FakeSecrets(arn="arn-two")]
    for client in clients:
        run(client)
    first, again, recreated = (client.writes[0]["ClientRequestToken"] for client in clients)
    assert first == again != recreated


@pytest.mark.parametrize(
    ("stages", "code"),
    [([{}, {}, {"v1": ["AWSCURRENT"]}], 0), ([{}], 1)],
)
def test_a_rejected_write(stages: list[dict[str, list[str]]], code: int) -> None:
    result, output = run(FakeSecrets(*stages, put_error="ResourceExistsException"))
    assert result == code and PASSWORD not in output


def test_a_secret_pending_deletion_fails() -> None:
    client = FakeSecrets({"v1": ["AWSCURRENT"]}, deleted=True)
    code, output = run(client)
    assert code == 1 and "scheduled for deletion" in output
    assert client.writes == []


def test_an_empty_argument_exits_2() -> None:
    with pytest.raises(SystemExit) as exit_info:
        secret_seed.main([*ARGS, "--db-host", " "], factory=lambda *_: FakeSecrets())
    assert exit_info.value.code == 2
