#!/usr/bin/env python3
"""Container images: build the six service images and the migration image, and push them to ECR.

    IMAGE_TAG=<commit sha> python aws/scripts/images.py build --env dev|prod

`build` needs no AWS credential: it builds seven linux/arm64 images from `aws/src/backend` (build argument
`SERVICE`) into the local Docker store, tagged `oecalc-ecs-<service>:<tag>`. The six service images carry the
commit SHA (`IMAGE_TAG`). The migration image (`SERVICE=migrate`) is tagged `migrate-<content hash>` (hash of the
migration files, the runner and the Dockerfile) and goes to the migration repository, so an application-only change
leaves the foundation change set empty (requirement 7.5).

`push` is called by `cfn_deploy` once the foundation outputs are known and masked: it logs in to ECR with
`aws ecr get-login-password` piped to `docker login --password-stdin` (the password never appears in an
argument list or a log), and pushes each image unless its tag already exists (repositories are immutable).
No repository URI or registry name is printed; lines name the image (`add`, `migrate`, ...) only.

Exit codes: 0 done; 1 refused or failed (the message names the cause, never a value).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from cfn_params import IMAGE_TAG
from iac_common import (
    AWS_ROOT,
    ClientFactory,
    Emit,
    Runner,
    ScriptError,
    aws_error,
    default_runner,
    environment_entry,
    error_code,
    print_line,
    read_registry,
    redact,
    require_environment,
)
from mask import Masker

BACKEND = Path("src") / "backend"
STDERR_TAIL_LINES = 30
MIGRATION_HASH_LENGTH = 16
# Hashed for the migration tag: the migration files, the runner and the Dockerfile (design annex A2).
MIGRATION_INPUTS = (Path("migrations"), Path("services") / "migrate", Path("Dockerfile"))


@dataclass(frozen=True)
class Image:
    """One image: its short name, the SERVICE build argument and the foundation output with its repository URI."""

    name: str
    service: str
    repository_output: str
    migration: bool = False


IMAGES = (
    Image("add", "calc-add", "RepositoryUriAdd"),
    Image("sub", "calc-sub", "RepositoryUriSub"),
    Image("mul", "calc-mul", "RepositoryUriMul"),
    Image("div", "calc-div", "RepositoryUriDiv"),
    Image("history", "history", "RepositoryUriHistory"),
    Image("ingest", "ingest", "RepositoryUriIngest"),
    Image("migrate", "migrate", "RepositoryUriMigrate", migration=True),
)


def migration_tag(aws_root: Path = AWS_ROOT) -> str:
    """`migrate-<hash>`: a hash of the content (names and bytes, sorted) of the migration inputs."""
    context = aws_root / BACKEND
    digest = hashlib.sha256()
    files: list[Path] = []
    for item in MIGRATION_INPUTS:
        target = context / item
        files += sorted(path for path in target.rglob("*") if path.is_file()) if target.is_dir() else [target]
    for path in sorted(files):
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ScriptError(f"cannot read a migration input: {type(exc).__name__}") from exc
        digest.update(path.relative_to(context).as_posix().encode("utf-8") + b"\0" + data + b"\0")
    return f"migrate-{digest.hexdigest()[:MIGRATION_HASH_LENGTH]}"


def image_tag(image: Image, environ: Mapping[str, str], aws_root: Path = AWS_ROOT) -> str:
    """The tag of an image: the migration hash, or IMAGE_TAG for a service."""
    if image.migration:
        return migration_tag(aws_root)
    tag = environ.get("IMAGE_TAG", "").strip()
    if not IMAGE_TAG.match(tag):
        raise ScriptError("IMAGE_TAG is empty or malformed")
    return tag


def local_reference(image: Image, tag: str) -> str:
    return f"oecalc-ecs-{image.service}:{tag}"


def _fail(result_stderr: str, emit: Emit, message: str) -> ScriptError:
    tail = redact("\n".join(result_stderr.splitlines()[-STDERR_TAIL_LINES:]))
    if tail.strip():
        emit(tail)
    return ScriptError(message)


def build(env: str, *, environ: Mapping[str, str], runner: Runner, emit: Emit, aws_root: Path = AWS_ROOT) -> list[str]:
    """Build the seven arm64 images into the local Docker store; returns their local references."""
    require_environment(env)
    context = aws_root / BACKEND
    references: list[str] = []
    for image in IMAGES:
        reference = local_reference(image, image_tag(image, environ, aws_root))
        result = runner(
            [
                "docker",
                "buildx",
                "build",
                "--platform",
                "linux/arm64",
                "--build-arg",
                f"SERVICE={image.service}",
                "--provenance=false",
                "--sbom=false",
                "--load",
                "--tag",
                reference,
                str(context),
            ]
        )
        if result.returncode != 0:
            raise _fail(result.stderr or "", emit, f"image {image.name} failed to build (exit {result.returncode})")
        emit(f"Built image {image.name}")
        references.append(reference)
    return references


def _registry(uri: str) -> str:
    registry, _, repository = uri.partition("/")
    if not registry or not repository:
        raise ScriptError("a repository URI of the foundation outputs is malformed")
    return registry


def _login(region: str, registry: str, runner: Runner, masker: Masker) -> None:
    token = runner(["aws", "ecr", "get-login-password", "--region", region])
    password = (token.stdout or "").strip()
    if token.returncode != 0 or not password:
        raise ScriptError(f"cannot get the ECR login password (exit {token.returncode})")
    masker.mask(password, always=True)
    login = runner(["docker", "login", "--username", "AWS", "--password-stdin", registry], stdin=password)
    if login.returncode != 0:
        raise ScriptError(f"docker login failed (exit {login.returncode})")


def _tag_exists(ecr: Any, repository: str, tag: str) -> bool:
    try:
        ecr.describe_images(repositoryName=repository, imageIds=[{"imageTag": tag}])
    except ClientError as exc:
        if error_code(exc) == "ImageNotFoundException":
            return False
        raise ScriptError(f"cannot check the image tag: {error_code(exc)}") from exc
    except BotoCoreError as exc:
        raise ScriptError(f"cannot check the image tag: {aws_error(exc)}") from exc
    return True


def push(
    env: str,
    outputs: Mapping[str, str],
    *,
    environ: Mapping[str, str],
    factory: ClientFactory,
    runner: Runner,
    masker: Masker,
    emit: Emit,
    aws_root: Path = AWS_ROOT,
) -> list[str]:
    """Log in to ECR and push every image whose tag is not there yet; returns the names pushed."""
    entry = environment_entry(read_registry(aws_root), env)
    region = str(entry["region"])
    masker.mask_outputs({key: value for key, value in outputs.items() if key.startswith("RepositoryUri")})
    try:
        uris = {image.name: str(outputs[image.repository_output]) for image in IMAGES}
    except KeyError as exc:
        raise ScriptError(f"the foundation outputs lack {exc}") from exc
    _login(region, _registry(uris["history"]), runner, masker)
    ecr = factory("ecr", region)
    pushed: list[str] = []
    for image in IMAGES:
        tag = image_tag(image, environ, aws_root)
        uri = uris[image.name]
        if _tag_exists(ecr, uri.partition("/")[2], tag):
            emit(f"Image {image.name}: tag exists, push skipped")
            continue
        remote = f"{uri}:{tag}"
        for command in (
            ["docker", "tag", local_reference(image, tag), remote],
            ["docker", "push", remote],
        ):
            result = runner(command)
            if result.returncode != 0:
                # Docker output can name the registry: it is dropped.
                raise ScriptError(f"image {image.name}: {command[1]} failed (exit {result.returncode})")
        emit(f"Image {image.name}: pushed")
        pushed.append(image.name)
    return pushed


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    runner: Runner = default_runner,
    aws_root: Path = AWS_ROOT,
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="build the seven arm64 images (no AWS)").add_argument("--env", required=True)
    args = parser.parse_args(argv)
    try:
        build(
            args.env,
            environ=os.environ if environ is None else environ,
            runner=runner,
            emit=print_line,
            aws_root=aws_root,
        )
    except ScriptError as exc:
        print(f"images refused: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"images failed: unexpected {type(exc).__name__} in the image step", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
