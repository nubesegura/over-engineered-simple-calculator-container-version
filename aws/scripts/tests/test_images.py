"""Images: seven arm64 builds, the migration tag as a content hash, push with a stdin login and skip-if-present."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

import images
from fakes import FakeFactory, FakeRunner, Output, client_error, completed
from iac_common import ScriptError
from mask import Masker
from support import FAKE_ACCOUNT, fake_outputs

SHA = "0123456789abcdef0123456789abcdef01234567"
PASSWORD = "fake-ecr-password-token"
OUTPUTS = fake_outputs()
REPOSITORIES = {
    "add": "ecr-fake-add",
    "sub": "ecr-fake-sub",
    "mul": "ecr-fake-mul",
    "div": "ecr-fake-div",
    "history": "ecr-fake-history",
    "ingest": "ecr-fake-ingest",
    "migrate": "ecr-fake-migrate",
}


def test_the_migration_tag_is_a_stable_content_hash(aws_tree: Path) -> None:
    first = images.migration_tag(aws_tree)
    assert first == images.migration_tag(aws_tree)
    assert first.startswith("migrate-")
    assert len(first) == len("migrate-") + images.MIGRATION_HASH_LENGTH


@pytest.mark.parametrize(
    "relative", ["migrations/0001_create_calculations.sql", "services/migrate/main.py", "Dockerfile"]
)
def test_the_migration_tag_changes_with_each_input(aws_tree: Path, relative: str) -> None:
    before = images.migration_tag(aws_tree)
    path = aws_tree / "src" / "backend" / relative
    path.write_bytes(path.read_bytes() + b"\n-- changed\n")
    assert images.migration_tag(aws_tree) != before


def test_the_migration_tag_ignores_other_files_and_the_commit(aws_tree: Path) -> None:
    before = images.migration_tag(aws_tree)
    (aws_tree / "src" / "backend" / "services" / "history").mkdir(parents=True)
    (aws_tree / "src" / "backend" / "services" / "history" / "main.py").write_text("x = 1\n", encoding="utf-8")
    assert images.migration_tag(aws_tree) == before


def test_a_missing_migration_input_is_a_named_error(aws_tree: Path) -> None:
    (aws_tree / "src" / "backend" / "Dockerfile").unlink()
    with pytest.raises(ScriptError, match="cannot read a migration input"):
        images.migration_tag(aws_tree)


def test_seven_arm64_images_are_built_with_the_right_tags(aws_tree: Path) -> None:
    runner = FakeRunner()
    out = Output()
    references = images.build("dev", environ={"IMAGE_TAG": SHA}, runner=runner, emit=out, aws_root=aws_tree)
    assert len(runner.commands) == 7
    services = [c[c.index("--build-arg") + 1] for c in runner.commands]
    assert services == [
        f"SERVICE={s}" for s in ("calc-add", "calc-sub", "calc-mul", "calc-div", "history", "ingest", "migrate")
    ]
    for command in runner.commands:
        assert command[:3] == ["docker", "buildx", "build"]
        assert command[command.index("--platform") + 1] == "linux/arm64"
        assert "--load" in command
        assert command[-1].endswith("src/backend")
    assert references[:6] == [
        f"oecalc-ecs-{s}:{SHA}" for s in ("calc-add", "calc-sub", "calc-mul", "calc-div", "history", "ingest")
    ]
    assert references[6] == f"oecalc-ecs-migrate:{images.migration_tag(aws_tree)}"
    assert out.lines[0] == "Built image add"


@pytest.mark.parametrize("tag", ["", "  ", "bad tag", "a/b"])
def test_a_bad_image_tag_stops_before_any_build(aws_tree: Path, tag: str) -> None:
    runner = FakeRunner()
    with pytest.raises(ScriptError, match="IMAGE_TAG"):
        images.build("dev", environ={"IMAGE_TAG": tag}, runner=runner, emit=Output(), aws_root=aws_tree)
    assert runner.commands == []


def test_a_failed_build_names_the_image_and_redacts_the_log(aws_tree: Path) -> None:
    runner = FakeRunner()
    runner.results = [
        completed(0),
        completed(1, stderr=f"pull {FAKE_ACCOUNT}.dkr.ecr failed arn:aws:iam::{FAKE_ACCOUNT}:role/x"),
    ]
    out = Output()
    with pytest.raises(ScriptError, match=r"image sub failed to build \(exit 1\)"):
        images.build("dev", environ={"IMAGE_TAG": SHA}, runner=runner, emit=out, aws_root=aws_tree)
    assert len(runner.commands) == 2
    assert FAKE_ACCOUNT not in out.text


def test_main_build_returns_zero_and_one(aws_tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        images.main(["build", "--env", "dev"], environ={"IMAGE_TAG": SHA}, runner=FakeRunner(), aws_root=aws_tree) == 0
    )
    assert images.main(["build", "--env", "dev"], environ={}, runner=FakeRunner(), aws_root=aws_tree) == 1
    assert "images refused" in capsys.readouterr().err


def test_main_hides_an_unexpected_error(aws_tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def broken(command: list[str], *, stdin: str | None = None) -> None:
        raise RuntimeError(f"detail {FAKE_ACCOUNT}")

    code = images.main(["build", "--env", "dev"], environ={"IMAGE_TAG": SHA}, runner=broken, aws_root=aws_tree)  # type: ignore[arg-type]
    assert code == 1
    assert FAKE_ACCOUNT not in capsys.readouterr().err


# -- push -------------------------------------------------------------------------------------


@pytest.fixture
def ecr(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    with mock_aws():
        client = boto3.client("ecr", region_name="us-east-2")
        for name in REPOSITORIES.values():
            client.create_repository(repositoryName=name)
        yield client


def put_tag(client: object, repository: str, tag: str) -> None:
    manifest = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
            "config": {"digest": f"sha256:{tag}"},
            "layers": [],
        }
    )
    client.put_image(repositoryName=repository, imageManifest=manifest, imageTag=tag)  # type: ignore[attr-defined]


def push(aws_tree: Path, runner: FakeRunner, out: Output | None = None) -> list[str]:
    sink = out or Output()
    return images.push(
        "dev",
        OUTPUTS,
        environ={"IMAGE_TAG": SHA},
        factory=FakeFactory(ecr=boto3.client("ecr", region_name="us-east-2")),
        runner=runner,
        masker=Masker(sink),
        emit=sink,
        aws_root=aws_tree,
    )


def login_runner() -> FakeRunner:
    runner = FakeRunner()
    runner.results = [completed(0, stdout=f"{PASSWORD}\n")]
    return runner


def test_the_login_pipes_the_password_through_stdin_and_never_through_arguments(aws_tree: Path, ecr: object) -> None:
    runner = login_runner()
    out = Output()
    pushed = push(aws_tree, runner, out)
    assert runner.commands[0] == ["aws", "ecr", "get-login-password", "--region", "us-east-2"]
    assert runner.commands[1][:5] == ["docker", "login", "--username", "AWS", "--password-stdin"]
    assert runner.stdins[1] == PASSWORD
    assert not any(PASSWORD in " ".join(command) for command in runner.commands)
    assert f"::add-mask::{PASSWORD}" in out.lines
    assert pushed == ["add", "sub", "mul", "div", "history", "ingest", "migrate"]


def test_each_image_is_tagged_then_pushed_and_the_migration_goes_to_the_migration_repository(
    aws_tree: Path, ecr: object
) -> None:
    runner = login_runner()
    push(aws_tree, runner)
    docker = [c for c in runner.commands[2:]]
    assert [c[1] for c in docker] == ["tag", "push"] * 7
    remotes = [c[-1] for c in docker if c[1] == "push"]
    assert remotes[0].endswith(f"/ecr-fake-add:{SHA}")
    assert remotes[6].endswith(f"/ecr-fake-migrate:{images.migration_tag(aws_tree)}")
    assert remotes[4].endswith(f"/ecr-fake-history:{SHA}")


def test_an_existing_tag_is_not_pushed_again(aws_tree: Path, ecr: object) -> None:
    put_tag(ecr, "ecr-fake-add", SHA)
    put_tag(ecr, "ecr-fake-migrate", images.migration_tag(aws_tree))
    runner = login_runner()
    out = Output()
    pushed = push(aws_tree, runner, out)
    assert pushed == ["sub", "mul", "div", "history", "ingest"]
    assert "Image add: tag exists, push skipped" in out.lines
    assert "Image migrate: tag exists, push skipped" in out.lines
    assert not any(c[1] == "push" and c[-1].endswith(f"ecr-fake-add:{SHA}") for c in runner.commands[2:])


def test_a_rerun_with_every_tag_present_pushes_nothing(aws_tree: Path, ecr: object) -> None:
    for name in ("add", "sub", "mul", "div", "history", "ingest"):
        put_tag(ecr, REPOSITORIES[name], SHA)
    put_tag(ecr, "ecr-fake-migrate", images.migration_tag(aws_tree))
    runner = login_runner()
    assert push(aws_tree, runner) == []
    assert len(runner.commands) == 2


def test_no_registry_or_repository_uri_is_printed(aws_tree: Path, ecr: object) -> None:
    out = Output()
    push(aws_tree, login_runner(), out)
    printed = "\n".join(line for line in out.lines if not line.startswith("::add-mask::"))
    assert FAKE_ACCOUNT not in printed
    assert "amazonaws.com" not in printed
    assert f"::add-mask::{OUTPUTS['RepositoryUriAdd']}" in out.lines


def test_a_failed_push_names_the_image_and_drops_the_docker_output(aws_tree: Path, ecr: object) -> None:
    runner = login_runner()
    runner.results += [
        completed(0),
        completed(0),
        completed(1, stderr=f"denied {FAKE_ACCOUNT}.dkr.ecr.us-east-2.amazonaws.com"),
    ]
    with pytest.raises(ScriptError, match=r"image add: push failed \(exit 1\)") as raised:
        push(aws_tree, runner)
    assert FAKE_ACCOUNT not in str(raised.value)


def test_a_failed_login_stops_before_any_push(aws_tree: Path, ecr: object) -> None:
    runner = FakeRunner()
    runner.results = [completed(0, stdout=f"{PASSWORD}\n"), completed(1)]
    with pytest.raises(ScriptError, match="docker login failed"):
        push(aws_tree, runner)
    assert len(runner.commands) == 2


def test_an_empty_password_or_failed_token_stops_the_push(aws_tree: Path, ecr: object) -> None:
    runner = FakeRunner()
    runner.results = [completed(0, stdout="")]
    with pytest.raises(ScriptError, match="login password"):
        push(aws_tree, runner)
    runner = FakeRunner()
    runner.results = [completed(255, stdout="x")]
    with pytest.raises(ScriptError, match="login password"):
        push(aws_tree, runner)


def test_an_ecr_error_other_than_not_found_stops_the_push_with_the_code(aws_tree: Path, ecr: object) -> None:
    class Denied:
        def describe_images(self, **kwargs: object) -> None:
            raise client_error("AccessDeniedException", operation="DescribeImages")

    with pytest.raises(ScriptError, match="AccessDeniedException"):
        images.push(
            "dev",
            OUTPUTS,
            environ={"IMAGE_TAG": SHA},
            factory=FakeFactory(ecr=Denied()),
            runner=login_runner(),
            masker=Masker(Output()),
            emit=Output(),
            aws_root=aws_tree,
        )


def test_missing_or_malformed_repository_outputs_are_refused(aws_tree: Path, ecr: object) -> None:
    broken = {k: v for k, v in OUTPUTS.items() if k != "RepositoryUriDiv"}
    kwargs = dict(
        environ={"IMAGE_TAG": SHA},
        factory=FakeFactory(ecr=ecr),
        runner=FakeRunner(),
        masker=Masker(Output()),
        emit=Output(),
        aws_root=aws_tree,
    )
    with pytest.raises(ScriptError, match="RepositoryUriDiv"):
        images.push("dev", broken, **kwargs)  # type: ignore[arg-type]
    malformed = {**OUTPUTS, "RepositoryUriHistory": "no-slash"}
    with pytest.raises(ScriptError, match="malformed"):
        images.push("dev", malformed, **kwargs)  # type: ignore[arg-type]
