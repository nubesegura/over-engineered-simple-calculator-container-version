"""Terraform path of dev (tasks 5.1 and 5.2): selector, plan check, mock gating and the steps between the units."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from test_smoke_test import ALB, GOOD_OPTIONS, GOOD_POST, ScriptedCurl

import cfn_deploy
import images
import smoke_test
from deploy_world import World

ROOT = Path(__file__).resolve().parents[3]
CHECK = ROOT / ".github" / "actions" / "tf-units" / "check.jq"


@pytest.mark.parametrize(
    ("workflow", "tool", "target", "code"),
    [
        ("deploy", "cloudformation", "prod", 0),
        ("deploy", "terraform", "dev", 0),
        ("deploy", "terraform", "prod", 1),
        ("deploy", "other", "dev", 1),
        ("destroy-dev", "cloudformation", "dev", 0),
        ("destroy-dev", "terraform", "dev", 1),
    ],
)
def test_the_first_step_refuses_an_unsupported_selector(workflow: str, tool: str, target: str, code: int) -> None:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / f"{workflow}.yml").read_text(encoding="utf-8"))
    step = next(iter(data["jobs"].values()))["steps"][0]
    environ = {**os.environ, "IAC_TOOL": tool, "TARGET": target}
    result = subprocess.run(["bash", "-e", "-c", step["run"]], env=environ, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert result.returncode == code


def test_the_plan_check_blocks_delete_forget_and_replace_but_not_a_task_revision() -> None:
    def change(kind: str, *actions: str) -> dict[str, object]:
        detail = {"actions": list(actions), "before": {"password": "value-that-must-not-print"}}
        return {"address": f"{kind}.this", "type": kind, "change": detail}

    plan = {
        "format_version": "1.2",
        "resource_changes": [
            change("aws_s3_bucket", "delete"),
            change("aws_sqs_queue", "forget"),
            change("aws_lb", "create", "delete"),
            change("aws_ecs_task_definition", "delete"),
            change("aws_ecs_task_definition", "delete", "create"),
            change("aws_ecs_service", "update"),
            change("aws_vpc", "no-op"),
        ],
    }
    result = subprocess.run(  # noqa: S603
        ["jq", "-r", "-f", str(CHECK)],  # noqa: S607
        input=json.dumps(plan),
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.splitlines() == [
        "BLOCKED delete aws_s3_bucket.this aws_s3_bucket",
        "BLOCKED forget aws_sqs_queue.this aws_sqs_queue",
        "BLOCKED create+delete aws_lb.this aws_lb",
        "BLOCKED delete aws_ecs_task_definition.this aws_ecs_task_definition",
        "delete+create aws_ecs_task_definition.this aws_ecs_task_definition",
        "update aws_ecs_service.this aws_ecs_service",
    ]


def test_mock_outputs_reach_a_plan_only_when_asked() -> None:
    common = ROOT / "aws" / "terraform" / "environments" / "common"
    units = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8"))["env"]
    for unit in f"{units['TF_FOUNDATION_UNITS']} {units['TF_APP_UNITS']}".split():
        text = (common / f"{unit}.hcl").read_text(encoding="utf-8")
        allowed = re.findall(r"mock_outputs_allowed_terraform_commands = (.+)", text)
        assert set(allowed) <= {"local.mock_commands"}, unit
        if allowed:
            assert 'get_env("TG_ALLOW_MOCKS", "false") == "true"' in text, unit
            assert ': ["init", "validate"]' in text, unit


def test_the_unit_outputs_drive_nat_push_migration_and_smoke_test(
    tmp_path: Path, aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repository = "123456789012.dkr.ecr.us-east-2.amazonaws.com/fake"
    units: dict[str, dict[str, object]] = {
        "nat-scheduler": {"function_name": "fake-nat-function-01"},
        "network": {"vpc_id": "vpc-0fake0001"},
        "cluster": {
            "migrate_subnet_ids": ["subnet-0fake1", "subnet-0fake2"],
            "migrate_security_group_id": "sg-0fake0001",
            "cluster_arn": "arn:aws:ecs:us-east-2:123456789012:cluster/fake",
            "migrate_task_definition_arn": "arn:aws:ecs:us-east-2:123456789012:task-definition/fake:1",
        },
        "registry": {"repository_urls": {image.name: f"{repository}-{image.name}" for image in images.IMAGES}},
        "edge": {"dns_name": ALB},
    }
    for unit, values in units.items():
        content = {name: {"value": value} for name, value in values.items()}
        (tmp_path / f"{unit}.json").write_text(json.dumps(content), encoding="utf-8")
    world = World(tmp_path)

    code = cfn_deploy.main(
        ["deploy", "--env", "dev", "--tf-outputs", str(tmp_path)],
        environ={"IMAGE_TAG": "0" * 40},
        factory=world.factory,
        runner=world.runner,
        sleep=world.sleep,
        aws_root=aws_tree,
    )

    assert code == 0
    assert world.events[0] == "nat_on"
    assert world.events[-1] == "migration:run"
    assert len([e for e in world.events if e.startswith("push:")]) == len(images.IMAGES)
    smoke = ["--env", "dev", "--tf-outputs", str(tmp_path)]
    assert smoke_test.main(smoke, curl=ScriptedCurl(GOOD_POST, GOOD_OPTIONS), aws_root=aws_tree) == 0
    shown = [line for line in capsys.readouterr().out.splitlines() if not line.startswith("::add-mask::")]
    assert "123456789012" not in "\n".join(shown)
    assert ALB not in "\n".join(shown)
