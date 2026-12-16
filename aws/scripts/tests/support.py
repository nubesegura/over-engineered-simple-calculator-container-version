"""Constants and fake values shared by the script tests (no real identifier)."""

from __future__ import annotations

import json
from pathlib import Path

REAL_AWS = Path(__file__).resolve().parents[2]
FAKE_ACCOUNT = "123456789012"


def fake_outputs(names: list[str] | None = None) -> dict[str, str]:
    """Plausible fake values for the foundation outputs (no real identifier)."""
    registry = json.loads((REAL_AWS / "cloudformation" / "templates" / "stacks.json").read_text(encoding="utf-8"))
    outputs: dict[str, str] = {}
    for key in names or registry["roots"]["foundation"]["outputs"]:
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
