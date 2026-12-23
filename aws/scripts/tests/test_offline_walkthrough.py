"""Dry walk-through of deploy and destroy through their command line entry points: nothing may reach AWS.

Every route to the outside is replaced by a trap: boto3 clients and sessions, botocore API calls, sockets, DNS and
every way to start a process. The scripts run with the fakes of the other test modules; any attempt is recorded
and the test fails on it.
"""

from __future__ import annotations

import os
import socket
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import botocore.client
import botocore.session
import pytest
from test_cfn_deploy import environ
from test_cfn_destroy import DestroyWorld

import cfn_deploy
import cfn_destroy
from deploy_world import World
from iac_common import make_client_factory
from support import REAL_AWS

DEPLOY_ARGS = [
    pytest.param("dev", [], id="dev-deploy"),
    pytest.param("dev", ["--review-only"], id="dev-review-only"),
    pytest.param("dev", ["--evidence"], id="dev-evidence"),
    pytest.param("prod", [], id="prod-deploy"),
]


@pytest.fixture
def attempts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace every route to the outside with a recorder that raises; the list holds what was tried."""
    tried: list[str] = []

    def trap(name: str) -> Any:
        def blocked(*args: Any, **kwargs: Any) -> Any:
            tried.append(name)
            raise AssertionError(f"offline walk-through reached the outside: {name}")

        return blocked

    for module, names in {
        boto3: ("client", "resource", "Session"),
        botocore.session.Session: ("create_client",),
        botocore.client.BaseClient: ("_make_api_call",),
        socket: ("create_connection", "getaddrinfo", "gethostbyname"),
        socket.socket: ("connect", "connect_ex"),
        subprocess: ("run", "Popen", "call", "check_call", "check_output"),
        os: ("system", "popen", "execv", "execvp", "posix_spawn", "spawnv"),
    }.items():
        for name in names:
            if hasattr(module, name):
                monkeypatch.setattr(module, name, trap(f"{getattr(module, '__name__', type(module).__name__)}.{name}"))
    for variable in ("AWS_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(variable, raising=False)
    return tried


def test_the_traps_catch_every_way_out(attempts: list[str]) -> None:
    """Prove the traps work, so an empty record in the walk-throughs means something."""
    with pytest.raises(AssertionError):
        boto3.client("sts")
    with pytest.raises(AssertionError):
        make_client_factory()
    with pytest.raises(AssertionError):
        subprocess.run(["aws", "sts", "get-caller-identity"])  # noqa: S607
    with pytest.raises(AssertionError):
        socket.create_connection(("sts.us-east-2.amazonaws.com", 443))
    assert sorted(attempts) == sorted(["boto3.Session", "boto3.client", "subprocess.run", "socket.create_connection"])


@pytest.mark.parametrize(("env", "flags"), DEPLOY_ARGS)
def test_deploy_walk_through_uses_only_the_injected_fakes(
    attempts: list[str], tmp_path: Path, aws_tree: Path, env: str, flags: list[str]
) -> None:
    world = World(tmp_path, env)
    code = cfn_deploy.main(
        ["deploy", "--env", env, *flags],
        environ=environ(),
        runner=world.runner,
        factory=world.factory,
        guard=world.guard,
        packager=world.packager,
        verifier=world.verifier,
        sleep=world.sleep,
        aws_root=aws_tree,
    )
    assert code == 0
    assert attempts == []
    assert world.events, "the fakes saw no call: the walk-through did not run"
    # The only commands the deploy hands to its (injected) runner are the ECR login and docker; none was started.
    for command in world.commands:
        assert command[:3] == ["aws", "ecr", "get-login-password"] or command[0] == "docker"


@pytest.mark.parametrize("mode", ["plan", "destroy"])
def test_destroy_walk_through_uses_only_the_injected_fakes(attempts: list[str], mode: str) -> None:
    world = DestroyWorld()
    lines: list[str] = []
    code = cfn_destroy.main(
        ["--env", "dev", "--mode", mode],
        environ={"AWS_REGION": "us-east-2"},
        factory=world.factory,
        sleep=world.sleep,
        aws_root=REAL_AWS,
        emit=lines.append,
        clock=lambda: datetime(2026, 12, 23, 17, tzinfo=UTC),  # noon in Panama: outside the refused window
    )
    assert code == 0
    assert attempts == []
    assert bool(world.events) is (mode == "destroy")
    assert lines, "the destroy printed nothing: the walk-through did not run"


def test_without_injected_fakes_the_scripts_would_have_tried_to_reach_aws(attempts: list[str]) -> None:
    """Negative proof: the real client factory is what the traps stop; destroy plan refuses before any call."""
    code = cfn_destroy.main(
        ["--env", "dev"], environ={"AWS_REGION": "us-east-2"}, aws_root=REAL_AWS, emit=lambda _: None
    )
    assert code == 1
    assert "boto3.Session" in attempts
