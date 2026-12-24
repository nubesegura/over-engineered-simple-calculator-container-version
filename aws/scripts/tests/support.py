"""Constants and fake values shared by the script tests (no real identifier)."""

from __future__ import annotations

import json
from pathlib import Path

REAL_AWS = Path(__file__).resolve().parents[2]
FAKE_ACCOUNT = "123456789012"


OUTPUT_ROOTS = ("history", "foundation", "postgres")  # the roots whose outputs the app root can receive


def root_outputs(root: str, aws_root: Path = REAL_AWS) -> list[str]:
    registry = json.loads((aws_root / "cloudformation" / "templates" / "stacks.json").read_text(encoding="utf-8"))
    return list(registry["roots"].get(root, {}).get("outputs", []))


def fake_outputs(names: list[str] | None = None) -> dict[str, str]:
    """Plausible fake values for the named outputs, by default those the app root can receive (no real identifier)."""
    outputs: dict[str, str] = {}
    for key in names if names is not None else [n for root in OUTPUT_ROOTS for n in root_outputs(root)]:
        if key.startswith("RepositoryUri"):
            value = f"{FAKE_ACCOUNT}.dkr.ecr.us-east-2.amazonaws.com/ecr-fake-{key[13:].lower()}"
        elif key.endswith("Arn"):
            value = f"arn:aws:fake:us-east-2:{FAKE_ACCOUNT}:resource/{key}"
        elif key in ("PublicSubnetIds", "PrivateSubnetIds"):
            value = f"subnet-0fake{key[:3].lower()}a1,subnet-0fake{key[:3].lower()}b2"
        elif key == "VpcId":
            value = "vpc-0fakevpc00000001"
        elif key.endswith("GroupId"):
            value = f"sg-0fake{key[:3].lower()}00001"
        elif key == "DbPort":
            value = "5432"
        elif key == "RedisPort":
            value = "6379"
        elif key == "DbName":
            value = "calculator"
        else:
            value = f"fake-{key.lower()}-value-01"
        outputs[key] = value
    return outputs


def add_store_roots(aws_tree: Path) -> None:
    """Give the registry copy the history root (dev only) and the postgres root, in deploy order."""
    templates = aws_tree / "cloudformation" / "templates"
    registry = json.loads((templates / "stacks.json").read_text(encoding="utf-8"))
    (templates / "root-store.yaml").write_text("Parameters:\n  VpcId:\n    Type: String\n", encoding="utf-8")
    for root in ("history", "postgres"):
        registry["roots"][root] = {"template": "templates/root-store.yaml"}
    for env, entry in registry["environments"].items():
        names = entry["rootStacks"]
        history = {"history": "stk-fake-history"} if env == "dev" else {}
        entry["rootStacks"] = {
            **history,
            "foundation": names["foundation"],
            "postgres": "stk-fake-postgres",
            "app": names["app"],
        }
    (templates / "stacks.json").write_text(json.dumps(registry), encoding="utf-8")
