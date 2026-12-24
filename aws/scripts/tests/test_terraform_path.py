"""Terraform path of dev: selector, plan checks, mock gating, the steps between the units and the destroy."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from test_cfn_destroy import DestroyWorld
from test_smoke_test import ALB, GOOD_OPTIONS, GOOD_POST, ScriptedCurl

import cfn_deploy
import cfn_destroy
import images
import smoke_test
from deploy_world import World

ROOT = Path(__file__).resolve().parents[3]
CHECK = ROOT / ".github" / "actions" / "tf-units" / "check.jq"


@pytest.mark.parametrize(
    ("workflow", "tool", "target", "store", "code"),
    [
        ("deploy", "cloudformation", "prod", "postgres", 0),
        ("deploy", "terraform", "dev", "postgres", 0),
        ("deploy", "terraform", "dev", "dynamodb", 0),
        ("deploy", "terraform", "prod", "postgres", 1),
        ("deploy", "other", "dev", "postgres", 1),
        ("deploy", "terraform", "dev", "other", 1),
        ("deploy", "cloudformation", "dev", "dynamodb", 0),
        ("deploy", "cloudformation", "prod", "dynamodb", 1),
        ("destroy-dev", "cloudformation", "dev", "postgres", 0),
        ("destroy-dev", "terraform", "dev", "dynamodb", 0),
        ("destroy-dev", "other", "dev", "postgres", 1),
        ("destroy-dev", "cloudformation", "dev", "dynamodb", 0),
        ("destroy-dev", "cloudformation", "dev", "other", 1),
    ],
)
def test_the_first_step_refuses_an_unsupported_selector(
    workflow: str, tool: str, target: str, store: str, code: int
) -> None:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / f"{workflow}.yml").read_text(encoding="utf-8"))
    step = next(iter(data["jobs"].values()))["steps"][0]
    environ = {**os.environ, "IAC_TOOL": tool, "TARGET": target, "DATA_STORE": store, "DATA_STORE_VARIABLE": store}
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
    for unit in " ".join(units[key] for key in units if key.endswith("_UNITS")).split():
        text = (common / f"{unit}.hcl").read_text(encoding="utf-8")
        allowed = re.findall(r"mock_outputs_allowed_terraform_commands = (.+)", text)
        assert set(allowed) <= {"local.mock_commands"}, unit
        if allowed:
            assert 'get_env("TG_ALLOW_MOCKS", "false") == "true"' in text, unit
            assert ': ["init", "validate"]' in text, unit


def test_destroy_turns_the_nat_off_first_and_runs_the_units_in_reverse() -> None:
    workflows = ROOT / ".github" / "workflows"
    deploy, destroy = (
        yaml.safe_load((workflows / f"{name}.yml").read_text(encoding="utf-8")) for name in ("deploy", "destroy-dev")
    )
    applied = " ".join(value for key, value in deploy["env"].items() if key.endswith("_UNITS")).split()
    halves = " ".join(destroy["env"][f"TF_DESTROY_{half}_UNITS"] for half in ("FIRST", "LAST")).split()
    assert sorted(halves) == sorted(set(applied) - {"history-store"})  # the table is kept
    units = "alarms ingestion services edge db-rotation-schedule cache cluster db-rotation database storage registry"
    assert halves == f"{units} nat-scheduler security network".split()
    assert destroy["env"]["TF_UNUSED_STORE_UNITS"].split() == [
        "db-rotation-schedule",
        "cache",
        "db-rotation",
        "database",
    ]
    names = [step.get("name", "") for step in destroy["jobs"]["destroy"]["steps"]]
    order = ["front check and NAT off"]
    for half in ("first units", "last units", "final steps"):
        order.append(f"renew the credentials for the {half}")
        order.append("deregister task definitions" if half == "final steps" else f"plan or destroy the {half}")
    positions = [next(i for i, name in enumerate(names) if part in name) for part in order]
    assert positions == sorted(positions)
    verdicts = subprocess.run(  # noqa: S603
        ["jq", "-r", "--argjson", "destroy", "true", "-f", str(CHECK)],  # noqa: S607
        input=json.dumps(
            {
                "format_version": "1.2",
                "resource_changes": [
                    {"address": f"a.{i}", "type": "a", "change": {"actions": actions}}
                    for i, actions in enumerate((["delete"], ["update"], ["delete", "create"]))
                ],
            }
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    assert [line.startswith("BLOCKED ") for line in verdicts.stdout.splitlines()] == [False, True, True]


class TaskDefinitions:
    """One ACTIVE revision per family until it is deregistered."""

    def __init__(self) -> None:
        self.gone: list[str] = []

    def list_task_definitions(self, familyPrefix: str, status: str) -> dict[str, list[str]]:  # noqa: N803
        return {"taskDefinitionArns": [] if familyPrefix in self.gone else [familyPrefix]}

    def deregister_task_definition(self, taskDefinition: str) -> None:  # noqa: N803
        self.gone.append(taskDefinition)


def test_the_terraform_destroy_steps_around_the_units(tmp_path: Path) -> None:
    for unit, name, value in (("network", "vpc_id", "vpc-0fake0001"), ("nat-scheduler", "function_name", "fake-fn-1")):
        (tmp_path / f"{unit}.json").write_text(json.dumps({name: {"value": value}}), encoding="utf-8")
    world, ecs = DestroyWorld(), TaskDefinitions()
    lines: list[str] = []
    world.factory.clients["ecs"] = ecs
    arguments = ["--env", "dev", "--mode", "destroy", "--tf-outputs", str(tmp_path)]

    def run(*extra: str) -> int:
        return cfn_destroy.main(
            [*arguments, *extra],
            environ={"AWS_REGION": "us-east-2"},
            factory=world.factory,
            sleep=world.sleep,
            emit=lines.append,
            clock=lambda: datetime(2026, 12, 23, 17, tzinfo=UTC),  # noon in Panama
        )

    assert run() == 0
    assert world.events == ["nat_off", "nat_deleted"]
    assert "NAT Elastic IP released" in lines
    assert run("--after-units") == 0
    assert len(ecs.gone) == len(images.IMAGES)
    assert "ecst-useast2-oecalc-ecs-migrate-dev" in ecs.gone

    # Without the switch function a live gateway stops the run before any unit is destroyed.
    (tmp_path / "nat-scheduler.json").write_text("{}", encoding="utf-8")
    world.ec2.nats, world.ec2.stopping = [{"NatGatewayId": "nat-0fake2", "State": "available"}], False
    assert run() == 1


@pytest.mark.parametrize(("store", "last"), [("postgres", "migration:run"), ("dynamodb", "push:")])
def test_the_unit_outputs_drive_nat_push_migration_and_smoke_test(
    tmp_path: Path, aws_tree: Path, capsys: pytest.CaptureFixture[str], store: str, last: str
) -> None:
    repository = "123456789012.dkr.ecr.us-east-2.amazonaws.com/fake"
    units: dict[str, dict[str, object]] = {
        "nat-scheduler": {"function_name": "fake-nat-function-01"},
        "network": {"vpc_id": "vpc-0fake0001", "private_subnet_ids": ["subnet-0fake1", "subnet-0fake2"]},
        "cluster": {"cluster_arn": "arn:aws:ecs:us-east-2:123456789012:cluster/fake"},
        "registry": {"repository_urls": {image.name: f"{repository}-{image.name}" for image in images.IMAGES}},
        "edge": {"dns_name": ALB},
    }
    if store == "postgres":
        units["db-rotation"] = {
            "migrate_subnet_ids": ["subnet-0fake1", "subnet-0fake2"],
            "migrate_security_group_id": "sg-0fake0001",
            "migrate_task_definition_arn": "arn:aws:ecs:us-east-2:123456789012:task-definition/fake:1",
        }
    for unit, values in units.items():
        content = {name: {"value": value} for name, value in values.items()}
        (tmp_path / f"{unit}.json").write_text(json.dumps(content), encoding="utf-8")
    world = World(tmp_path)

    code = cfn_deploy.main(
        ["deploy", "--env", "dev", "--tf-outputs", str(tmp_path)],
        environ={"IMAGE_TAG": "0" * 40, "DATA_STORE": store},
        factory=world.factory,
        runner=world.runner,
        sleep=world.sleep,
        aws_root=aws_tree,
    )

    assert code == 0
    assert world.events[0] == "nat_on"
    assert world.events[-1].startswith(last)
    assert len([e for e in world.events if e.startswith("push:")]) == len(images.IMAGES)
    smoke = ["--env", "dev", "--tf-outputs", str(tmp_path)]
    assert smoke_test.main(smoke, curl=ScriptedCurl(GOOD_POST, GOOD_OPTIONS), aws_root=aws_tree) == 0
    shown = [line for line in capsys.readouterr().out.splitlines() if not line.startswith("::add-mask::")]
    assert "123456789012" not in "\n".join(shown)
    assert ALB not in "\n".join(shown)


class RunningStore:
    """One service whose task definition names its data store; no running task and no ingest rule target."""

    def __init__(self, store: str) -> None:
        self.store = store

    def list_services(self, **kwargs: object) -> dict[str, list[str]]:
        return {"serviceArns": ["service"]}

    def describe_services(self, **kwargs: object) -> dict[str, object]:
        return {"services": [{"taskDefinition": "definition"}]}

    def list_tasks(self, **kwargs: object) -> dict[str, list[str]]:
        return {"taskArns": []}

    def list_targets_by_rule(self, **kwargs: object) -> dict[str, list[str]]:
        return {"Targets": []}

    def describe_task_definition(self, **kwargs: object) -> dict[str, object]:
        environment = [{"name": "DATA_STORE", "value": self.store}]
        return {"taskDefinition": {"containerDefinitions": [{"environment": environment}]}}


@pytest.mark.parametrize(("store", "code"), [("dynamodb", 0), ("postgres", 1)])
def test_unused_store_refuses_while_a_task_definition_uses_postgres(tmp_path: Path, store: str, code: int) -> None:
    world = DestroyWorld()
    world.factory.clients["ecs"] = world.factory.clients["events"] = RunningStore(store)
    arguments = ["--env", "dev", "--mode", "plan", "--tf-outputs", str(tmp_path), "--unused-store"]
    environ = {"AWS_REGION": "us-east-2"}
    assert cfn_destroy.main(arguments, environ=environ, factory=world.factory, emit=lambda line: None) == code


class StoreInUse(RunningStore, TaskDefinitions):
    def __init__(self, store: str) -> None:
        RunningStore.__init__(self, store)
        TaskDefinitions.__init__(self)


@pytest.mark.parametrize(
    ("deployed", "running", "code"),
    [("dynamodb", "dynamodb", 0), ("dynamodb", "postgres", 1), ("postgres", "dynamodb", 1)],
)
def test_unused_store_deletes_only_the_postgres_root_after_the_refusals(deployed: str, running: str, code: int) -> None:
    world, ecs = DestroyWorld(), StoreInUse(running)
    world.cfn.data_store = deployed
    world.secrets.items = [{"Name": "sm-useast2-oecalc-ecs-app-dev", "DeletedDate": "2026-12-23"}]
    world.factory.clients["ecs"] = world.factory.clients["events"] = ecs
    result = cfn_destroy.main(
        ["--env", "dev", "--mode", "destroy", "--unused-store"],
        environ={"AWS_REGION": "us-east-2"},
        factory=world.factory,
        sleep=world.sleep,
        emit=lambda line: None,
        clock=lambda: datetime(2026, 12, 23, 17, tzinfo=UTC),
    )
    assert result == code
    assert world.events == ([] if code else ["delete_stack:postgres", "force_delete_secret"])
    assert ecs.gone == ([] if code else ["ecst-useast2-oecalc-ecs-migrate-dev"])


@pytest.mark.parametrize(("passed", "code"), [("true", 0), ("false", 1)])
def test_unused_store_needs_the_login_proof(passed: str, code: int) -> None:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / "destroy-dev.yml").read_text(encoding="utf-8"))
    script = next(
        step["run"] for step in data["jobs"]["destroy"]["steps"] if step.get("name") == "Validate the request"
    )
    environ = {**os.environ, "GITHUB_REF": "refs/heads/develop", "MODE": "destroy", "CONFIRM": "r", "REPO_NAME": "r"}
    environ |= {"SCOPE": "unused-store", "DATA_STORE_VARIABLE": "dynamodb", "AUTH_CHECK_PASSED": passed}
    result = subprocess.run(["bash", "-e", "-c", script], env=environ, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert result.returncode == code


@pytest.mark.parametrize(("running", "code"), [("2", 0), ("1", 1)])
def test_the_proof_fails_on_an_old_task_definition(tmp_path: Path, running: str, code: int) -> None:
    outputs: dict[str, dict[str, object]] = {
        "cluster": {"cluster_arn": "cluster"},
        "storage": {"ingest_bucket_name": "bucket"},
        "services": {"service_names": {"add": "add"}, "task_definition_arns": {"add": "family/add:2"}},
        "ingestion": {"task_definition_arn": "family/ingest:2"},
    }
    folder = tmp_path / "tf" / "outputs"
    folder.mkdir(parents=True)
    for unit, values in outputs.items():
        content = {name: {"value": value} for name, value in values.items()}
        (folder / f"{unit}.json").write_text(json.dumps(content), encoding="utf-8")
    overrides = {"containerOverrides": [{"environment": [{"value": "incoming/deploy-proof-7-1.csv"}]}]}
    task: dict[str, object] = {
        "lastStatus": "STOPPED",
        "taskDefinitionArn": "family/ingest:2",
        "containers": [{"exitCode": 0}],
    }
    task |= {"overrides": overrides}
    fake = f"""#!/usr/bin/env bash
case "$*" in
  *describe-services*) printf 'COMPLETED\\tfamily/add:{running}\\n' ;;
  *list-tasks*) echo task ;;
  *describe-tasks*) echo '{json.dumps({"tasks": [task]})}' ;;
  *"reports/"*) echo '{{"saved": 1}}' ;;
esac
"""
    for name, body in (("aws", fake), ("sleep", "#!/usr/bin/env bash\n")):
        (tmp_path / name).write_text(body, encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    data = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8"))
    steps = data["jobs"]["deploy"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Proof of the deployment")
    environ = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path)}
    environ |= {"GITHUB_RUN_ID": "7", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    result = subprocess.run(["bash", "-e", "-c", script], env=environ, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert result.returncode == code, result.stdout


def test_the_policy_rehearsal_is_skipped_without_the_postgres_store() -> None:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8"))
    steps = data["jobs"]["deploy"]["steps"]
    script = next(step["run"] for step in steps if str(step.get("name", "")).startswith("Rehearse"))
    environ = {**os.environ, "DATA_STORE": "dynamodb"}
    result = subprocess.run(["bash", "-e", "-c", script], env=environ, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert (result.returncode, "Skipped" in result.stdout) == (0, True)
