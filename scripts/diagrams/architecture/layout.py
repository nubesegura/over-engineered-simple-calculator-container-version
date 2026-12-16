"""Shared canvas of the architecture page: zones and the slots where a scene may place its nodes.

Every scene draws its own nodes (ids carry a scene prefix), but all scenes share these zones, so a node is always
drawn inside the boundary it really lives in. A zone is shown only while one of its nodes is visible.
"""

from typing import Any

SIZE = [1400, 930]
NODE = [170, 56]

ZONES: list[dict[str, Any]] = [
    {"id": "out", "x": 10, "y": 10, "w": 166, "h": 910, "label": "Internet and GitHub"},
    {
        "id": "other",
        "x": 184,
        "y": 10,
        "w": 164,
        "h": 910,
        "label": "Other repositories",
        "inner": True,
    },
    {
        "id": "aws",
        "x": 356,
        "y": 10,
        "w": 1034,
        "h": 910,
        "label": "AWS account of the environment, Region us-east-2",
        "icon": "region",
    },
    {
        "id": "vpc",
        "x": 368,
        "y": 44,
        "w": 782,
        "h": 600,
        "label": "VPC",
        "icon": "virtual-private-cloud-vpc",
        "inner": True,
    },
    {"id": "pub", "x": 376, "y": 80, "w": 174, "h": 556, "label": "Public subnets", "inner": True},
    {
        "id": "priv",
        "x": 558,
        "y": 80,
        "w": 584,
        "h": 556,
        "label": "Private subnets",
        "inner": True,
    },
    {
        "id": "ecs",
        "x": 566,
        "y": 112,
        "w": 334,
        "h": 516,
        "label": "ECS cluster (Fargate)",
        "inner": True,
    },
]


def _slot(x: int, y: int, w: int) -> dict[str, int]:
    return {"x": x, "y": y, "w": w}


def OUT(y: int) -> dict[str, int]:  # noqa: N802 - slot helpers read like coordinates in the scene files
    """Left column: browser, owner, GitHub."""
    return _slot(16, y, 158)


def OTH(y: int, w: int = 152) -> dict[str, int]:  # noqa: N802
    """Resources of other repositories (grey dashed zone)."""
    return _slot(190, y, w)


def A(y: int) -> dict[str, int]:  # noqa: N802
    """Public subnets: load balancer, NAT gateway."""
    return _slot(382, y, 164)


def NS(row: int) -> dict[str, int]:  # noqa: N802
    """Inside the cluster, rows 0 to 4: the five HTTP services, or the one-off tasks of a scene."""
    return _slot(706, 196 + 88 * row, 180)


def D(y: int) -> dict[str, int]:  # noqa: N802
    """Private subnets, right of the cluster: cache, database, rotation function, S3 endpoint."""
    return _slot(970, y, 166)


def R(y: int) -> dict[str, int]:  # noqa: N802
    """Regional services, outside the VPC (right column)."""
    return _slot(1162, y, 200)


def B(col: int, row: int) -> dict[str, int]:  # noqa: N802
    """Regional services, outside the VPC (bottom band), 6 columns and 3 rows (y 660, 736, 812)."""
    return _slot(368 + 170 * col, 660 + 76 * row, 164)
