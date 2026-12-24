"""Resource inventory of the CloudFormation templates, for the draw.io builders (layers and components).

Reads aws/cloudformation/templates/stacks.json (the roots in deploy order with their nested stacks), every nested
template and the dev parameter file, and returns, per nested stack, every resource with its type, its condition
and the deployed name pattern (<env> and <account-id> placeholders, never a real identifier). Needs PyYAML.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
CFN = REPO / "aws" / "cloudformation"
NAME_KEYS = (
    "Name",
    "RoleName",
    "ClusterName",
    "Family",
    "ServiceName",
    "RepositoryName",
    "CacheSubnetGroupName",
    "ReplicationGroupId",
    "QueueName",
    "BucketName",
    "AlarmName",
    "LogGroupName",
    "FunctionName",
    "TopicName",
    "TableName",
    "AliasName",
    "DBInstanceIdentifier",
    "DBSubnetGroupName",
    "DBParameterGroupName",
    "GroupName",
)


class CfnLoader(yaml.SafeLoader):
    """Safe loader that keeps the CloudFormation short tags as {"Fn::X": value}."""


def _tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
        if suffix == "GetAtt":
            value = str(value).split(".", 1)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)  # type: ignore[arg-type]
    return {name: value}


CfnLoader.add_multi_constructor("!", _tag)


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.load(path.read_text(encoding="utf-8"), Loader=CfnLoader)  # noqa: S506
    return data


def _name(props: dict[str, Any], subs: dict[str, str]) -> str:
    raw: Any = next((props[k] for k in NAME_KEYS if k in props), None)
    if raw is None and isinstance(props.get("Tags"), list):
        raw = next(
            (
                t.get("Value")
                for t in props["Tags"]
                if isinstance(t, dict) and t.get("Key") == "Name"
            ),
            None,
        )
    if isinstance(raw, dict) and isinstance(raw.get("Fn::Sub"), str):
        raw = raw["Fn::Sub"]
    if not isinstance(raw, str):
        return ""
    name = re.sub(r"\$\{([^}]+)\}", lambda m: subs.get(m.group(1), m.group(0)), raw)
    return "" if "${" in name or name.startswith("com.amazonaws.") else name


def inventory() -> dict[str, Any]:
    """{"roots": {root: {"stack": name, "nested": [{"logical", "unit", "template", "sam", "resources": [...]}]}}}.

    Each resource: {"logical", "type", "name", "condition"}; name is "" when the service generates it.
    """
    stacks = json.loads((CFN / "templates" / "stacks.json").read_text(encoding="utf-8"))
    dev = stacks["environments"]["dev"]
    params = json.loads((CFN / dev["parameters"]).read_text(encoding="utf-8"))["Parameters"]
    subs = {
        "StrippedRegion": params["StrippedRegion"],
        "Context": params["Context"],
        "EnvironmentType": "<env>",
        "AWS::AccountId": "<account-id>",
        "AWS::Region": dev["region"],
        "AWS::Partition": "aws",
    }
    out: dict[str, Any] = {"roots": {}, "region": dev["region"]}
    for root, spec in stacks["roots"].items():
        nested = []
        for n in spec["nestedStacks"]:
            tpl = load(CFN / n["template"])
            res = [
                {
                    "logical": logical,
                    "type": body["Type"],
                    "name": _name(body.get("Properties") or {}, subs),
                    "condition": body.get("Condition", ""),
                }
                for logical, body in (tpl.get("Resources") or {}).items()
            ]
            nested.append(
                {
                    "logical": n["logicalId"],
                    "unit": n["logicalId"].removesuffix("Stack").lower(),
                    "template": f"aws/cloudformation/{n['template']}",
                    "sam": bool(n.get("sam")),
                    "resources": res,
                }
            )
        out["roots"][root] = {
            "stack": dev["rootStacks"][root].removesuffix("-dev") + "-<env>",
            "template": f"aws/cloudformation/{spec['template']}",
            "nested": nested,
        }
    return out


def names(inv: dict[str, Any], rtype: str, unit: str | None = None) -> list[str]:
    """Deployed names of every resource of a type (optionally of one nested stack), deduplicated, in order."""
    found = [
        r["name"]
        for root in inv["roots"].values()
        for n in root["nested"]
        if unit in (None, n["unit"])
        for r in n["resources"]
        if r["type"] == rtype and r["name"]
    ]
    return list(dict.fromkeys(found))


def count(inv: dict[str, Any], rtype: str) -> int:
    """How many resources of a type, a dev-only and prod-only pair counted once."""
    seen = set()
    for root in inv["roots"].values():
        for n in root["nested"]:
            for r in n["resources"]:
                if r["type"] == rtype:
                    seen.add((n["unit"], r["logical"].removesuffix("Dev").removesuffix("Prod")))
    return len(seen)
