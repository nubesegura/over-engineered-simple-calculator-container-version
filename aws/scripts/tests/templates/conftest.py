"""Shared fixtures for the CloudFormation template tests.

The loader turns the CloudFormation short-form tags into the long-form
dictionaries, so tests can walk a template as plain data. Offline only.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

FOUNDATION_CHILDREN = (
    "security",
    "network",
    "scheduler",
    "registry",
    "storage",
    "cluster",
)
POSTGRES_CHILDREN = ("database", "rotation", "migration", "cache")
APP_CHILDREN = ("edge", "services", "ingestion", "alarms", "night-stop")

# Tags whose long form has no "Fn::" prefix.
_PLAIN_TAGS = frozenset({"Ref", "Condition"})


class _CfnLoader(yaml.SafeLoader):
    """Safe YAML loader that understands the CloudFormation short tags."""


def _construct(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    raise yaml.constructor.ConstructorError(None, None, "unsupported node", node.start_mark)


def _tag_constructor(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node) -> Any:
    value = _construct(loader, node)
    if tag_suffix == "GetAtt" and isinstance(value, str):
        # The dotted form "Resource.Attribute" splits at the first dot only,
        # because attribute names such as "Outputs.Key" contain dots.
        value = value.split(".", 1)
    key = tag_suffix if tag_suffix in _PLAIN_TAGS else f"Fn::{tag_suffix}"
    return {key: value}


_CfnLoader.add_multi_constructor("!", _tag_constructor)


def load_cfn(path: str | Path) -> dict[str, Any]:
    """Load a CloudFormation template (YAML or JSON) into long-form dictionaries."""
    with open(path, encoding="utf-8") as handle:
        data = yaml.load(handle, Loader=_CfnLoader)  # noqa: S506  (subclass of SafeLoader)
    if not isinstance(data, dict):
        raise TypeError(f"{path} is not a mapping")
    return data


@pytest.fixture(scope="session")
def cfn_load() -> Callable[[str | Path], dict[str, Any]]:
    return load_cfn


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


@pytest.fixture(scope="session")
def templates_dir(repo_root: Path) -> Path:
    return repo_root / "aws" / "cloudformation" / "templates"


@pytest.fixture(scope="session")
def fixtures_dir(repo_root: Path) -> Path:
    return repo_root / "aws" / "scripts" / "tests" / "fixtures" / "templates"


@pytest.fixture(scope="session")
def stacks(templates_dir: Path) -> dict[str, Any]:
    """The stack registry (stacks.json)."""
    return json.loads((templates_dir / "stacks.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


@pytest.fixture(scope="session")
def repo_name(stacks: dict[str, Any]) -> str:
    """Name of this repository, as recorded in the stack registry."""
    return str(stacks["repository"])


@pytest.fixture(scope="session")
def foundation_root(templates_dir: Path) -> dict[str, Any]:
    return load_cfn(templates_dir / "root-foundation.yaml")


@pytest.fixture(scope="session")
def history_root(templates_dir: Path) -> dict[str, Any]:
    return load_cfn(templates_dir / "root-history.yaml")


@pytest.fixture(scope="session")
def postgres_root(templates_dir: Path) -> dict[str, Any]:
    return load_cfn(templates_dir / "root-postgres.yaml")


@pytest.fixture(scope="session")
def postgres_nested(templates_dir: Path) -> dict[str, dict[str, Any]]:
    return {name: load_cfn(templates_dir / "nested" / f"{name}.yaml") for name in POSTGRES_CHILDREN}


@pytest.fixture(scope="session")
def app_root(templates_dir: Path) -> dict[str, Any]:
    return load_cfn(templates_dir / "root-app.yaml")


@pytest.fixture(scope="session")
def foundation_nested(templates_dir: Path) -> dict[str, dict[str, Any]]:
    return {name: load_cfn(templates_dir / "nested" / f"{name}.yaml") for name in FOUNDATION_CHILDREN}


@pytest.fixture(scope="session")
def app_nested(templates_dir: Path) -> dict[str, dict[str, Any]]:
    return {name: load_cfn(templates_dir / "nested" / f"{name}.yaml") for name in APP_CHILDREN}


@pytest.fixture(scope="session")
def all_templates(
    foundation_root: dict[str, Any],
    app_root: dict[str, Any],
    history_root: dict[str, Any],
    postgres_root: dict[str, Any],
    postgres_nested: dict[str, dict[str, Any]],
    foundation_nested: dict[str, dict[str, Any]],
    app_nested: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Every template of the tree by name (the roots and the nested ones)."""
    roots = {"root-foundation": foundation_root, "root-app": app_root, "root-history": history_root}
    roots["root-postgres"] = postgres_root
    return {**roots, **foundation_nested, **postgres_nested, **app_nested}


@pytest.fixture(scope="session")
def parameter_files(repo_root: Path) -> dict[str, dict[str, Any]]:
    folder = repo_root / "aws" / "cloudformation" / "parameters"
    result: dict[str, dict[str, Any]] = {}
    for env in ("dev", "prod"):
        path = folder / f"{env}-us-east-2.json"
        result[env] = json.loads(path.read_text(encoding="utf-8"))
    return result
