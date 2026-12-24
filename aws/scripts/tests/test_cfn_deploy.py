"""Two-root deploy: order, empty-foundation skip, stop on migration failure, modes, prod policies, masking."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

import cfn_deploy
from deploy_world import APP, BUCKET, FOUNDATION, World
from fakes import Output, client_error
from iac_common import ScriptError
from mask import Masker
from support import FAKE_ACCOUNT, REAL_AWS, fake_outputs

POOL = "us-east-2_FakePool1"
CLIENT = "fakeclientid0123456789abcd"
EMAIL = "owner-fake@example.org"
SHA = "0123456789abcdef0123456789abcdef01234567"
ORDER_OF_A_FIRST_DEPLOY = [
    "execute:history",
    "package:foundation",
    "create_change_set:foundation",
    "guard:foundation",
    "verify:foundation",
    "execute:foundation",
    "lock_sg:ingress",
    "lock_sg:egress",
    "lock_sg:tags",
    "nat_on",
    "ecr_login",
    "push:ecr-fake-add",
    "package:postgres",
    "create_change_set:postgres",
    "guard:postgres",
    "verify:postgres",
    "execute:postgres",
    "migration:run",
    "package:app",
    "create_change_set:app",
    "guard:app",
    "verify:app",
    "execute:app",
]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def environ(**overrides: str) -> dict[str, str]:
    values = {
        "AWS_REGION": "us-east-2",
        "IMAGE_TAG": SHA,
        "SUPPORT_EMAIL": EMAIL,
        "COGNITO_USER_POOL_ID": POOL,
        "COGNITO_APP_CLIENT_ID": CLIENT,
        "GITHUB_RUN_ID": "4242",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    values.update(overrides)
    return values


def run_deploy(
    world: World,
    aws_tree: Path,
    out: Output | None = None,
    *,
    env: str = "dev",
    mode: str = "deploy",
    variables: dict[str, str] | None = None,
    half: str | None = None,
) -> cfn_deploy.DeployResult:
    return cfn_deploy.deploy(
        env,
        mode=mode,
        environ=environ() if variables is None else variables,
        factory=world.factory,
        runner=world.runner,
        emit=out or Output(),
        sleep=world.sleep,
        guard=world.guard,
        packager=world.packager,
        verifier=world.verifier,
        aws_root=aws_tree,
        half=half,
    )


def subsequence(events: list[str], wanted: list[str]) -> bool:
    iterator = iter(events)
    return all(item in iterator for item in wanted)


def only(events: list[str], prefixes: tuple[str, ...]) -> list[str]:
    return [e for e in events if e.startswith(prefixes)]


# -- order ------------------------------------------------------------------------------------


def test_a_first_deploy_runs_the_steps_in_the_order_of_the_design(world: World, aws_tree: Path) -> None:
    result = run_deploy(world, aws_tree)
    assert subsequence(world.events, ORDER_OF_A_FIRST_DEPLOY)
    assert result.executed == {"history": True, "foundation": True, "postgres": True, "app": True}
    assert world.events[-1] == "execute:app"


def test_a_deploy_with_dynamodb_never_touches_the_postgres_stack_and_runs_no_migration(
    world: World, aws_tree: Path
) -> None:
    world.cfn.status[world.cfn.postgres] = "UPDATE_COMPLETE"
    result = run_deploy(world, aws_tree, variables=environ(DATA_STORE="dynamodb"))
    assert subsequence(world.events, ["execute:history", "execute:foundation", "nat_on", "execute:app"])
    assert [e for e in world.events if e.endswith(":postgres") or e.startswith("migration:")] == []
    assert result.executed == {"history": True, "foundation": True, "app": True}


def test_prod_refuses_dynamodb_before_any_change(tmp_path: Path, aws_tree: Path) -> None:
    world = World(tmp_path, "prod")
    with pytest.raises(ScriptError, match="only available for dev"):
        run_deploy(world, aws_tree, env="prod", variables=environ(DATA_STORE="dynamodb"))
    assert world.events == []


def test_the_seven_images_are_pushed_after_the_nat_and_before_the_migration(world: World, aws_tree: Path) -> None:
    run_deploy(world, aws_tree)
    pushes = [e for e in world.events if e.startswith("push:")]
    assert pushes == [
        "push:ecr-fake-add",
        "push:ecr-fake-sub",
        "push:ecr-fake-mul",
        "push:ecr-fake-div",
        "push:ecr-fake-history",
        "push:ecr-fake-ingest",
        "push:ecr-fake-migrate",
    ]
    assert world.events.index("nat_on") < world.events.index(pushes[0])
    assert world.events.index("push:ecr-fake-ingest") < world.events.index("migration:run")


def test_nothing_runs_in_dev_for_the_prod_policies(world: World, aws_tree: Path) -> None:
    run_deploy(world, aws_tree)
    assert only(world.events, ("policy:", "termination_protection:")) == []


def test_the_foundation_change_set_carries_only_the_foundation_keys_and_the_app_the_app_keys(
    world: World, aws_tree: Path
) -> None:
    run_deploy(world, aws_tree)
    foundation = {p["ParameterKey"]: p["ParameterValue"] for p in world.cfn.created[FOUNDATION]["Parameters"]}
    app = {p["ParameterKey"]: p["ParameterValue"] for p in world.cfn.created[APP]["Parameters"]}
    postgres = {p["ParameterKey"]: p["ParameterValue"] for p in world.cfn.created[world.cfn.postgres]["Parameters"]}
    assert "ImageTag" not in foundation and "AlertEmail" in foundation and "MigrationImageTag" not in foundation
    assert "EnableFlowLogs" not in app and app["ImageTag"] == SHA and app["VpcId"] == fake_outputs()["VpcId"]
    for created in world.cfn.created.values():
        assert created["IncludeNestedStacks"] is True
        assert "CAPABILITY_AUTO_EXPAND" in created["Capabilities"]
        assert {t["Key"] for t in created["Tags"]} >= {"repo-name", "env-type"}
    assert postgres["MigrationImageTag"].startswith("migrate-")


def test_the_default_security_group_is_locked_and_named(world: World, aws_tree: Path) -> None:
    result = run_deploy(world, aws_tree)
    assert "default security group locked: 1 ingress and 1 egress rules removed" in result.summary
    tags = {t["Key"]: t["Value"] for t in world.ec2.tagged[0]["Tags"]}
    assert tags["Name"] == "sgp-useast2-oecalc-ecs-default-dev"
    assert tags["env-type"] == "dev"


def test_the_nat_function_is_invoked_with_action_on_and_the_route_is_awaited(world: World, aws_tree: Path) -> None:
    world.ec2.nat_ready_after = 3
    world.ecs.polls_before_stop = 0
    run_deploy(world, aws_tree)
    assert json.loads(world.lam.calls[0]["Payload"]) == {"action": "on"}
    assert world.lam.calls[0]["FunctionName"] == fake_outputs()["NatSchedulerFunctionName"]
    assert world.ec2.describes == 4
    assert world.sleeps.count(cfn_deploy.NAT_POLL_SECONDS) == 3


def test_a_nat_scheduler_error_stops_before_the_images(world: World, aws_tree: Path) -> None:
    world.lam.error = "Unhandled"
    with pytest.raises(ScriptError, match="NAT scheduler returned an error"):
        run_deploy(world, aws_tree)
    assert only(world.events, ("ecr_login", "push:", "migration:", "package:app")) == []


def test_a_nat_that_never_comes_up_times_out_after_a_bounded_wait(world: World, aws_tree: Path) -> None:
    world.ec2.nat_ready_after = 10_000
    with pytest.raises(ScriptError, match="timed out waiting for the NAT"):
        run_deploy(world, aws_tree)
    assert world.sleeps.count(cfn_deploy.NAT_POLL_SECONDS) == cfn_deploy.NAT_MAX_POLLS


# -- requirement 7.5: an app-only change leaves the foundation untouched ------------------------


def test_an_empty_foundation_change_set_is_skipped_and_the_rest_still_runs(world: World, aws_tree: Path) -> None:
    world.cfn.status[FOUNDATION] = "UPDATE_COMPLETE"
    world.cfn.changes["foundation"] = None
    result = run_deploy(world, aws_tree)
    assert result.executed == {"history": True, "foundation": False, "postgres": True, "app": True}
    assert "execute:foundation" not in world.events
    assert "delete_change_set:foundation" in world.events
    assert "foundation: no changes" in result.summary
    assert subsequence(world.events, ["nat_on", "migration:run", "create_change_set:app", "execute:app"])


def test_the_app_only_update_changes_nothing_in_the_foundation_parameters(world: World, aws_tree: Path) -> None:
    world.cfn.status[FOUNDATION] = "UPDATE_COMPLETE"
    world.cfn.changes["foundation"] = None
    run_deploy(world, aws_tree)
    first = {p["ParameterKey"]: p["ParameterValue"] for p in world.cfn.created[FOUNDATION]["Parameters"]}
    second_world = World(aws_tree.parent / "second")
    second_world.tmp_path.mkdir()
    second_world.cfn.status[FOUNDATION] = "UPDATE_COMPLETE"
    second_world.cfn.changes["foundation"] = None
    cfn_deploy.deploy(
        "dev",
        environ=environ(IMAGE_TAG="f" * 40),
        factory=second_world.factory,
        runner=second_world.runner,
        emit=Output(),
        sleep=second_world.sleep,
        guard=second_world.guard,
        packager=second_world.packager,
        verifier=second_world.verifier,
        aws_root=aws_tree,
    )
    again = {p["ParameterKey"]: p["ParameterValue"] for p in second_world.cfn.created[FOUNDATION]["Parameters"]}
    assert first == again


# -- two halves and the proof inputs (design section 6) -------------------------------------------


def nested_resources(world: World) -> None:
    """The nested stacks of the app root, as ListStackResources answers for them."""
    names = ("Add", "Sub", "Mul", "Div", "History")
    services = [("AWS::ECS::Service", f"Service{n}", f"service/{n.lower()}") for n in names]
    services += [("AWS::ECS::TaskDefinition", f"TaskDefinition{n}", f"family/{n.lower()}:2") for n in names]
    found = {
        APP: [("AWS::CloudFormation::Stack", n, f"nested-{n}") for n in ("ServicesStack", "IngestionStack")],
        "nested-ServicesStack": services,
        "nested-IngestionStack": [("AWS::ECS::TaskDefinition", "TaskDefinition", "family/ingest:2")],
    }
    keys = ("ResourceType", "LogicalResourceId", "PhysicalResourceId")
    world.cfn.list_stack_resources = lambda **kwargs: {  # type: ignore[method-assign]
        "StackResourceSummaries": [dict(zip(keys, item, strict=True)) for item in found[kwargs["StackName"]]]
    }


@pytest.mark.parametrize("store", ["postgres", "dynamodb"])
def test_the_two_halves_split_before_the_app_and_the_second_writes_the_proof_inputs(
    world: World, aws_tree: Path, tmp_path: Path, store: str
) -> None:
    nested_resources(world)
    folder = tmp_path / "tf" / "outputs"

    def half(name: str) -> int:
        arguments = ["deploy", "--env", "dev", "--half", name, "--proof-outputs", str(folder)]
        return cfn_deploy.main(
            arguments, environ=environ(DATA_STORE=store), factory=world.factory, runner=world.runner,
            guard=world.guard, packager=world.packager, verifier=world.verifier, sleep=world.sleep, aws_root=aws_tree,
        )  # fmt: skip

    assert half("first") == 0
    assert only(world.events, ("package:app", "wake:")) == [] and not folder.exists()
    assert world.events[-1] == ("migration:run" if store == "postgres" else "push:ecr-fake-migrate")
    done = len(world.events)
    assert half("last") == 0
    assert only(world.events[done:], ("execute:", "nat_on", "push:", "migration:")) == ["execute:app"]
    read = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in folder.iterdir()}
    assert read["cluster"]["cluster_arn"]["value"] == fake_outputs()["ClusterArn"]
    assert read["storage"]["ingest_bucket_name"]["value"] == fake_outputs()["IngestBucketName"]
    assert read["services"]["service_names"]["value"]["add"] == "service/add"
    assert read["services"]["task_definition_arns"]["value"]["history"] == "family/history:2"
    assert read["ingestion"]["task_definition_arn"]["value"] == "family/ingest:2"


# -- wake-up after the app (design section 5) ---------------------------------------------------


def stopped(world: World) -> None:
    """The night schedules left every service at zero, and the app change set is empty."""
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "UPDATE_COMPLETE")
    world.cfn.changes["app"] = None
    world.ecs.desired = dict.fromkeys(world.ecs.desired, 0)
    world.ecs.running = dict(world.ecs.desired)


def test_a_dev_deploy_wakes_the_stopped_services_even_with_an_empty_app_change_set(
    world: World, aws_tree: Path
) -> None:
    stopped(world)
    result = run_deploy(world, aws_tree)
    assert only(world.events, ("wake:",)) == [f"wake:{name}" for name in ("add", "sub", "mul", "div", "history")]
    assert set(world.ecs.running.values()) == {1}
    assert "services woken: 5" in result.summary


def test_services_that_never_become_stable_time_out_after_a_bounded_wait(world: World, aws_tree: Path) -> None:
    stopped(world)
    world.ecs.starts_tasks = False
    with pytest.raises(ScriptError, match="timed out waiting for the services"):
        run_deploy(world, aws_tree)
    assert world.sleeps.count(cfn_deploy.SERVICE_POLL_SECONDS) == cfn_deploy.SERVICE_MAX_POLLS


def test_prod_wakes_nothing(tmp_path: Path, aws_tree: Path) -> None:
    world = World(tmp_path, "prod")
    world.ecs.desired = dict.fromkeys(world.ecs.desired, 0)
    run_deploy(world, aws_tree, env="prod")
    assert only(world.events, ("wake:",)) == []


# -- the migration -----------------------------------------------------------------------------


def test_a_failed_migration_stops_before_the_app_and_prints_only_the_exit_code_and_reason(
    world: World, aws_tree: Path
) -> None:
    world.ecs.exit_code = 3
    world.ecs.stop_reason = "Essential container in task exited"
    with pytest.raises(ScriptError) as raised:
        run_deploy(world, aws_tree)
    assert (
        str(raised.value) == "the migration task failed: exit code 3, stop reason: Essential container in task exited"
    )
    assert only(world.events, ("package:app", "create_change_set:app", "execute:app")) == []


def test_a_migration_with_no_exit_code_is_a_failure(world: World, aws_tree: Path) -> None:
    world.ecs.exit_code = None
    with pytest.raises(ScriptError, match="exit code None"):
        run_deploy(world, aws_tree)
    assert "execute:app" not in world.events


def test_the_stop_reason_cannot_carry_an_identifier(world: World, aws_tree: Path) -> None:
    world.ecs.exit_code = 1
    world.ecs.stop_reason = f"Task failed arn:aws:ecs:us-east-2:{FAKE_ACCOUNT}:task/x and {FAKE_ACCOUNT}"
    with pytest.raises(ScriptError) as raised:
        run_deploy(world, aws_tree)
    assert FAKE_ACCOUNT not in str(raised.value)
    assert "arn:aws" not in str(raised.value)


def test_a_migration_that_cannot_start_reports_the_reasons_only(world: World, aws_tree: Path) -> None:
    world.ecs.failures = [
        {"arn": f"arn:aws:ecs:us-east-2:{FAKE_ACCOUNT}:container-instance/x", "reason": "RESOURCE:ENI"}
    ]
    with pytest.raises(ScriptError) as raised:
        run_deploy(world, aws_tree)
    assert str(raised.value) == "the migration task could not be started: RESOURCE:ENI"
    assert "execute:app" not in world.events


def test_the_migration_task_runs_in_the_private_subnets_with_the_jobs_group(world: World, aws_tree: Path) -> None:
    run_deploy(world, aws_tree)
    call = world.ecs.calls[0]
    outputs = fake_outputs()
    assert call["cluster"] == outputs["ClusterArn"]
    assert call["taskDefinition"] == world.cfn.by_root["postgres"]["MigrateTaskDefinitionArn"]
    network = call["networkConfiguration"]["awsvpcConfiguration"]
    assert network["subnets"] == outputs["PrivateSubnetIds"].split(",")
    assert network["securityGroups"] == [outputs["JobSecurityGroupId"]]
    assert network["assignPublicIp"] == "DISABLED"
    assert call["startedBy"] == "gha-4242"


def test_a_migration_that_never_stops_gives_up_after_a_bounded_wait(world: World, aws_tree: Path) -> None:
    world.ecs.polls_before_stop = 10_000
    with pytest.raises(ScriptError, match="timed out waiting for the migration task"):
        run_deploy(world, aws_tree)
    assert world.sleeps.count(cfn_deploy.TASK_POLL_SECONDS) == cfn_deploy.TASK_MAX_POLLS


# -- guard and change sets ---------------------------------------------------------------------


def test_a_guard_refusal_stops_the_run_before_any_execution(world: World, aws_tree: Path) -> None:
    world.guard_refusal = "Remove is not allowed: NetworkStack/Vpc (AWS::EC2::VPC)"
    with pytest.raises(cfn_deploy.GuardRefusalError, match="Remove is not allowed"):
        run_deploy(world, aws_tree)
    assert only(world.events, ("execute:", "nat_on", "migration:")) == []


def test_a_failed_integrity_check_deletes_the_change_set_and_stops(world: World, aws_tree: Path) -> None:
    def verifier(cfn: Any, s3: Any, **kwargs: Any) -> None:
        raise ScriptError("template of DataStack differs from the upload")

    with pytest.raises(ScriptError, match="differs from the upload"):
        cfn_deploy.deploy(
            "dev",
            environ=environ(),
            factory=world.factory,
            runner=world.runner,
            emit=Output(),
            sleep=world.sleep,
            guard=world.guard,
            packager=world.packager,
            verifier=verifier,
            aws_root=aws_tree,
        )
    assert "delete_change_set:history" in world.events
    assert only(world.events, ("execute:",)) == []


def test_a_change_set_that_fails_for_another_reason_is_redacted(world: World, aws_tree: Path) -> None:
    world.cfn.changes["foundation"] = None
    world.cfn.failed_reason = f"Template error in s3://{BUCKET}/x for {FAKE_ACCOUNT}"
    with pytest.raises(ScriptError) as raised:
        run_deploy(world, aws_tree)
    assert BUCKET not in str(raised.value)
    assert FAKE_ACCOUNT not in str(raised.value)


def test_an_execution_that_rolls_back_stops_the_run(world: World, aws_tree: Path) -> None:
    world.cfn.exec_final = "ROLLBACK_COMPLETE"
    with pytest.raises(ScriptError, match="ended in ROLLBACK_COMPLETE"):
        run_deploy(world, aws_tree)
    assert "lock_sg:tags" not in world.events


def test_a_stack_that_never_settles_times_out_after_a_bounded_wait(world: World, aws_tree: Path) -> None:
    world.cfn.in_progress_polls = 10_000
    with pytest.raises(ScriptError, match="timed out waiting for the stack"):
        run_deploy(world, aws_tree)
    assert len(world.sleeps) == cfn_deploy.MAX_POLLS


@pytest.mark.parametrize("status", ["UPDATE_IN_PROGRESS", "CREATE_FAILED", "DELETE_FAILED"])
def test_a_stack_in_an_unexpected_state_is_not_deployed(world: World, aws_tree: Path, status: str) -> None:
    world.cfn.status[FOUNDATION] = status
    with pytest.raises(ScriptError, match=f"in {status}"):
        run_deploy(world, aws_tree)
    assert "create_change_set:foundation" not in world.events


def test_a_dev_stack_in_rollback_complete_is_deleted_and_created_again(world: World, aws_tree: Path) -> None:
    world.cfn.status[FOUNDATION] = "ROLLBACK_COMPLETE"
    run_deploy(world, aws_tree)
    assert world.events.index("delete_stack:foundation") < world.events.index("create_change_set:foundation")
    assert world.cfn.created[FOUNDATION]["ChangeSetType"] == "CREATE"


def test_rollback_complete_in_review_only_is_refused_without_deleting(world: World, aws_tree: Path) -> None:
    world.cfn.status[FOUNDATION] = "ROLLBACK_COMPLETE"
    with pytest.raises(ScriptError, match="a review deletes nothing"):
        run_deploy(world, aws_tree, mode="review-only")
    assert "delete_stack:foundation" not in world.events


# -- modes -------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["review-only", "evidence"])
def test_the_review_modes_stop_after_the_change_sets(world: World, aws_tree: Path, mode: str) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "UPDATE_COMPLETE")
    result = run_deploy(world, aws_tree, mode=mode)
    assert subsequence(
        world.events,
        [
            "package:foundation",
            "create_change_set:foundation",
            "guard:foundation",
            "delete_change_set:foundation",
            "delete_change_set:postgres",
            "package:app",
            "create_change_set:app",
            "guard:app",
            "delete_change_set:app",
        ],
    )
    assert only(world.events, ("execute:", "lock_sg", "nat_on", "ecr_login", "push:", "migration:", "policy:")) == []
    assert result.stopped_after == "change sets"
    assert result.executed == dict.fromkeys(("history", "foundation", "postgres", "app"), False)


def test_a_first_review_says_the_app_change_set_cannot_be_built(world: World, aws_tree: Path) -> None:
    out = Output()
    result = run_deploy(world, aws_tree, out, mode="review-only")
    assert "app: the app change set cannot be built yet: the foundation stack does not exist" in out.lines
    assert "package:app" not in world.events
    assert "app: the app change set cannot be built yet: the foundation stack does not exist" in result.summary
    assert "delete_stack:foundation" in world.events  # the empty REVIEW_IN_PROGRESS shell is removed


def test_the_review_still_proves_the_environment_values_resolve(world: World, aws_tree: Path) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "UPDATE_COMPLETE")
    with pytest.raises(ScriptError, match="COGNITO_APP_CLIENT_ID"):
        run_deploy(world, aws_tree, mode="review-only", variables=environ(COGNITO_APP_CLIENT_ID=""))
    assert "create_change_set:app" not in world.events


def test_evidence_adds_count_lines_without_identifiers(world: World, aws_tree: Path) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "UPDATE_COMPLETE")
    result = run_deploy(world, aws_tree, mode="evidence")
    lines = [line for line in result.summary if line.startswith("evidence")]
    assert lines == [
        "evidence history: Add=1; guard and nested template integrity passed",
        "evidence foundation: Add=1; guard and nested template integrity passed",
        "evidence postgres: Add=1; guard and nested template integrity passed",
        "evidence app: Modify=1; guard and nested template integrity passed",
    ]


def test_review_only_has_no_evidence_lines(world: World, aws_tree: Path) -> None:
    world.cfn.status[FOUNDATION] = "UPDATE_COMPLETE"
    result = run_deploy(world, aws_tree, mode="review-only")
    assert not any(line.startswith("evidence") for line in result.summary)


@pytest.mark.parametrize("mode", ["review-only", "evidence"])
def test_the_review_modes_are_for_dev_only(world: World, aws_tree: Path, mode: str) -> None:
    with pytest.raises(ScriptError, match="only available for dev"):
        run_deploy(world, aws_tree, env="prod", mode=mode)
    assert world.events == []


def test_an_unknown_mode_or_environment_is_refused(world: World, aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="unknown mode"):
        run_deploy(world, aws_tree, mode="plan")
    with pytest.raises(ScriptError, match="staging"):
        run_deploy(world, aws_tree, env="staging")


# -- masking (S1): no identifier reaches any output ---------------------------------------------


def identifiers() -> list[str]:
    values = set(fake_outputs().values())
    for value in list(values):
        values.update(part for part in value.split(",") if part)
    values.update({BUCKET, POOL, CLIENT, EMAIL, "fake-ecr-password-token", "alb-fake-0001.us-east-2.elb.amazonaws.com"})
    return sorted(v for v in values if len(v) >= 8 and any(c in v for c in "-:./") or v == "fake-ecr-password-token")


def assert_masked_before_use(lines: list[str], value: str) -> None:
    masks = [i for i, line in enumerate(lines) if line == f"::add-mask::{value}"]
    uses = [i for i, line in enumerate(lines) if value in line and not line.startswith("::add-mask::")]
    assert not uses, f"{value} printed outside a mask command"
    assert masks or not uses


def test_no_identifier_is_printed_and_every_output_is_masked_first(world: World, aws_tree: Path) -> None:
    out = Output()
    result = run_deploy(world, aws_tree, out)
    for value in identifiers():
        assert_masked_before_use(out.lines, value)
        assert not any(value in line for line in result.summary), value
    masked = {line.removeprefix("::add-mask::") for line in out.lines if line.startswith("::add-mask::")}
    for key, value in fake_outputs().items():
        if key not in ("DbPort", "RedisPort", "DbName"):
            assert value in masked, key


def test_masks_come_before_the_first_command_that_could_show_a_value(world: World, aws_tree: Path) -> None:
    out = Output()
    at_push: list[int] = []

    def runner(command: list[str], *, stdin: str | None = None) -> Any:
        if command[:2] == ["docker", "push"]:
            at_push.append(len(out.lines))
        return world.runner(command, stdin=stdin)

    cfn_deploy.deploy(
        "dev",
        environ=environ(),
        factory=world.factory,
        runner=runner,
        emit=out,
        sleep=world.sleep,
        guard=world.guard,
        packager=world.packager,
        verifier=world.verifier,
        aws_root=aws_tree,
    )
    assert f"::add-mask::{fake_outputs()['RepositoryUriAdd']}" in out.lines[: at_push[0]]
    assert "::add-mask::fake-ecr-password-token" in out.lines[: at_push[0]]


def test_main_writes_a_summary_without_identifiers_and_nothing_to_github_output(
    world: World, aws_tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    github_output = tmp_path / "github-output.txt"
    variables = environ(GITHUB_STEP_SUMMARY=str(summary), GITHUB_OUTPUT=str(github_output))
    code = cfn_deploy.main(
        ["deploy", "--env", "dev"],
        environ=variables,
        runner=world.runner,
        factory=world.factory,
        guard=world.guard,
        packager=world.packager,
        verifier=world.verifier,
        sleep=world.sleep,
        aws_root=aws_tree,
    )
    captured = capsys.readouterr()
    assert code == 0
    text = summary.read_text(encoding="utf-8") if summary.exists() else ""
    for value in identifiers():
        assert value not in text
        assert value not in captured.err
        assert not any(value in line for line in captured.out.splitlines() if not line.startswith("::add-mask::"))
    assert not github_output.exists()


def test_main_hides_an_unexpected_error_and_a_refusal_is_masked(
    world: World, aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(command: list[str], *, stdin: str | None = None) -> None:
        raise RuntimeError(f"detail {FAKE_ACCOUNT}")

    world.cfn.status[FOUNDATION] = "UPDATE_COMPLETE"
    world.cfn.changes["foundation"] = None
    code = cfn_deploy.main(
        ["deploy", "--env", "dev"],
        environ=environ(),
        runner=broken,  # type: ignore[arg-type]
        factory=world.factory,
        guard=world.guard,
        packager=world.packager,
        sleep=world.sleep,
        aws_root=aws_tree,
    )
    err = capsys.readouterr().err
    assert code == 1
    assert "RuntimeError" in err
    assert FAKE_ACCOUNT not in err


def test_main_refuses_a_mode_pair_and_an_unknown_command(world: World, aws_tree: Path) -> None:
    with pytest.raises(SystemExit):
        cfn_deploy.main(["deploy", "--env", "dev", "--review-only", "--evidence"], aws_root=aws_tree)
    with pytest.raises(SystemExit):
        cfn_deploy.main(["destroy", "--env", "dev"], aws_root=aws_tree)


# -- prod: termination protection and stack policies --------------------------------------------


def test_prod_applies_termination_protection_and_the_listed_policies_to_roots_and_nested_stacks(
    tmp_path: Path, aws_tree: Path
) -> None:
    world = World(tmp_path, "prod")
    run_deploy(world, aws_tree, env="prod")
    policy_events = only(world.events, ("termination_protection:", "policy:"))
    postgres_events = [
        "termination_protection:postgres",
        f"policy:{world.cfn.postgres}",
        "policy:postgres-DatabaseStack",
        "policy:postgres-RotationStack",
    ]
    assert policy_events == [
        *postgres_events,
        "termination_protection:foundation",
        f"policy:{world.foundation}",
        "policy:foundation-SecurityStack",
        "policy:foundation-StorageStack",
        *postgres_events,
        "termination_protection:app",
        f"policy:{world.app}",
        "policy:app-EdgeStack",
    ]
    templates = aws_tree / "cloudformation" / "templates"
    app_policy = json.loads((templates / "stack-policy-app-prod.json").read_text())
    foundation_policy = json.loads((templates / "stack-policy-foundation-prod.json").read_text())
    assert json.loads(world.cfn.policies[world.app]) == app_policy
    assert json.loads(world.cfn.policies["nested-app-EdgeStack"]) == app_policy
    assert json.loads(world.cfn.policies[world.foundation]) == foundation_policy
    postgres_policy = json.loads((templates / "stack-policy-postgres-prod.json").read_text())
    assert json.loads(world.cfn.policies["nested-postgres-DatabaseStack"]) == postgres_policy
    assert world.cfn.termination == {world.foundation: True, world.cfn.postgres: True, world.app: True}
    assert world.events[-1] == "policy:app-EdgeStack"


def test_prod_protects_the_database_root_right_after_it_is_deployed(tmp_path: Path, aws_tree: Path) -> None:
    world = World(tmp_path, "prod")
    for _ in range(2):
        run_deploy(world, aws_tree, env="prod", half="first")
    assert world.cfn.termination == {world.cfn.postgres: True}
    events = world.events
    assert events.index("execute:postgres") < events.index("termination_protection:postgres")
    assert events.index("policy:postgres-RotationStack") < events.index("migration:run")


def test_a_policy_that_reads_back_different_fails_the_prod_deploy(tmp_path: Path, aws_tree: Path) -> None:
    world = World(tmp_path, "prod")

    def get_other(**kwargs: Any) -> dict[str, Any]:
        return {"StackPolicyBody": json.dumps({"Statement": []})}

    world.cfn.get_stack_policy = get_other  # type: ignore[method-assign]
    with pytest.raises(ScriptError, match="read back differs"):
        run_deploy(world, aws_tree, env="prod")


# -- nested policy rehearsal (dev) ---------------------------------------------------------------


def rehearse(world: World, aws_tree: Path) -> list[str]:
    return cfn_deploy.check_nested_policy("dev", factory=world.factory, emit=Output(), aws_root=aws_tree)


def test_the_rehearsal_sets_every_listed_nested_policy_reads_it_back_and_restores_allow_all(
    world: World, aws_tree: Path
) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "CREATE_COMPLETE")
    lines = rehearse(world, aws_tree)
    labels = ["SecurityStack", "StorageStack", "DatabaseStack", "RotationStack", "EdgeStack"]
    assert lines == [f"{x}: prod policy set and read back" for x in labels] + [
        f"{x}: allow-all restored" for x in labels
    ]
    assert all(json.loads(body) == json.loads(cfn_deploy.ALLOW_ALL_POLICY) for body in world.cfn.policies.values())
    assert len(world.cfn.policies) == 5
    assert "nested-app-EdgeStack" in world.cfn.policies


def test_the_rehearsal_restores_allow_all_even_when_one_policy_is_refused(world: World, aws_tree: Path) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "CREATE_COMPLETE")
    original = world.cfn.set_stack_policy
    calls: list[str] = []

    def flaky(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["StackName"])
        if kwargs["StackName"] == "nested-app-EdgeStack" and calls.count("nested-app-EdgeStack") == 1:
            raise ScriptError("cannot set the stack policy of EdgeStack: AccessDenied")
        return original(**kwargs)

    world.cfn.set_stack_policy = flaky  # type: ignore[method-assign]
    with pytest.raises(ScriptError, match="EdgeStack"):
        rehearse(world, aws_tree)
    assert all(json.loads(body) == json.loads(cfn_deploy.ALLOW_ALL_POLICY) for body in world.cfn.policies.values())
    assert len(world.cfn.policies) == 5


def test_the_rehearsal_is_dev_only_and_needs_every_stack(world: World, aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="only runs on dev"):
        cfn_deploy.check_nested_policy("prod", factory=world.factory, emit=Output(), aws_root=aws_tree)
    with pytest.raises(ScriptError, match="deploy dev first"):
        rehearse(world, aws_tree)


def test_a_nested_stack_missing_from_the_root_fails_the_rehearsal(world: World, aws_tree: Path) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "CREATE_COMPLETE")
    world.cfn.nested[APP] = ["ServicesStack"]
    with pytest.raises(ScriptError, match="not found in the root stack: EdgeStack"):
        rehearse(world, aws_tree)


def test_main_dispatches_the_rehearsal(world: World, aws_tree: Path) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds, "CREATE_COMPLETE")
    assert cfn_deploy.main(["check-nested-policy", "--env", "dev"], factory=world.factory, aws_root=aws_tree) == 0
    assert cfn_deploy.main(["check-nested-policy", "--env", "prod"], factory=world.factory, aws_root=aws_tree) == 1


# -- helpers -----------------------------------------------------------------------------------


def test_read_outputs_names_a_missing_output_and_masks_the_rest(world: World) -> None:
    world.cfn.status[FOUNDATION] = "CREATE_COMPLETE"
    del world.cfn.outputs["VpcId"]
    out = Output()
    root = cfn_deploy._Root("dev", "foundation", FOUNDATION, "us-east-2")
    with pytest.raises(ScriptError, match="lacks the outputs: VpcId"):
        cfn_deploy.read_outputs(world.cfn, root, ["VpcId", "KmsKeyArn"], Masker(out))
    assert f"::add-mask::{fake_outputs()['KmsKeyArn']}" in out.lines


def test_the_change_set_name_is_valid_and_bounded() -> None:
    name = cfn_deploy._change_set_name({"GITHUB_RUN_ID": "12 34/x", "GITHUB_RUN_ATTEMPT": "2"}, "app")
    assert re.fullmatch(r"[A-Za-z0-9-]{1,128}", name)
    assert name == "deploy-app-12-34-x-2"
    assert cfn_deploy._change_set_name({}, "app").startswith("deploy-app-local-")


def test_the_fake_outputs_cover_the_registry() -> None:
    registry = json.loads((REAL_AWS / "cloudformation" / "templates" / "stacks.json").read_text())
    assert set(fake_outputs()) == {key for root in registry["roots"].values() for key in root.get("outputs", [])}


# -- the real guard inside the deploy ------------------------------------------------------------


def test_the_real_guard_refuses_and_removes_the_empty_first_create_root(world: World, aws_tree: Path) -> None:
    from test_cfn_guard import GuardCfn, change

    cfn = GuardCfn()
    cfn.add("root-set", [change("Remove", "Vpc", "AWS::EC2::VPC", None)])
    deleted: list[str] = []

    class Shell(GuardCfn):
        def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
            return {"Stacks": [{"StackStatus": "REVIEW_IN_PROGRESS"}]}

        def delete_stack(self, **kwargs: Any) -> dict[str, Any]:
            deleted.append(kwargs["StackName"])
            return {}

    shell = Shell()
    shell.sets = cfn.sets
    guard = cfn_deploy.make_guard(lambda _: None)
    with pytest.raises(cfn_deploy.GuardRefusalError, match="protected resource") as raised:
        guard(shell, stack_name="root-stack", change_set_name="root-set")
    assert "root-stack" not in str(raised.value)
    assert deleted == ["root-stack"]
    assert shell.deleted == [{"ChangeSetName": "root-set", "StackName": "root-stack"}]


def test_the_real_guard_lets_a_clean_change_set_through() -> None:
    from test_cfn_guard import GuardCfn, change

    cfn = GuardCfn()
    cfn.add("root-set", [change("Add", "Thing", "AWS::SQS::Queue", None)])
    cfn_deploy.make_guard(lambda _: None)(cfn, stack_name="root-stack", change_set_name="root-set")
    assert cfn.deleted == []


# -- default security group with moto --------------------------------------------------------------


def test_the_default_security_group_loses_every_rule_and_is_tagged(monkeypatch: pytest.MonkeyPatch) -> None:
    import boto3
    from moto import mock_aws

    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    with mock_aws():
        ec2 = boto3.client("ec2", region_name="us-east-2")
        vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
        filters = [{"Name": "vpc-id", "Values": [vpc]}, {"Name": "group-name", "Values": ["default"]}]
        group = ec2.describe_security_groups(Filters=filters)["SecurityGroups"][0]["GroupId"]

        def rules() -> list[Any]:
            found = ec2.describe_security_group_rules(Filters=[{"Name": "group-id", "Values": [group]}])
            return list(found["SecurityGroupRules"])

        assert rules()
        line = cfn_deploy.lock_default_security_group(ec2, group, "sgp-fake-default", {"env-type": "dev"})
        described = ec2.describe_security_groups(GroupIds=[group])["SecurityGroups"][0]
        tags = {t["Key"]: t["Value"] for t in described["Tags"]}
        assert rules() == []
        assert tags == {"Name": "sgp-fake-default", "env-type": "dev"}
        assert "rules removed" in line
        # idempotent: a second run has nothing to remove
        assert "0 ingress and 0 egress" in cfn_deploy.lock_default_security_group(ec2, group, "sgp-fake-default", {})


def test_a_lock_error_carries_the_code_only(world: World) -> None:
    def broken(**kwargs: Any) -> None:
        raise cfn_deploy_client_error("AccessDenied")

    world.ec2.describe_security_group_rules = broken  # type: ignore[assignment,method-assign]
    with pytest.raises(ScriptError, match="cannot lock the default security group: AccessDenied"):
        cfn_deploy.lock_default_security_group(world.ec2, "sg-0fake", "n", {})


def cfn_deploy_client_error(code: str) -> ClientError:
    return client_error(code, f"arn:aws:iam::{FAKE_ACCOUNT}:role/x")


STEP_ERRORS = [
    ("ecs.run_task", "cannot start the migration task: AccessDenied"),
    ("ecs.describe_tasks", "cannot read the migration task: AccessDenied"),
    ("ec2.describe_nat_gateways", "cannot read the NAT gateway state: AccessDenied"),
    ("lam.invoke", "cannot invoke the NAT scheduler: AccessDenied"),
]


@pytest.mark.parametrize(("target", "message"), STEP_ERRORS)
def test_aws_errors_in_the_steps_carry_the_code_only(world: World, aws_tree: Path, target: str, message: str) -> None:
    client, method = target.split(".")

    def broken(**kwargs: Any) -> None:
        raise cfn_deploy_client_error("AccessDenied")

    setattr(getattr(world, client), method, broken)
    with pytest.raises(ScriptError, match=message) as raised:
        run_deploy(world, aws_tree)
    assert FAKE_ACCOUNT not in str(raised.value)


def test_a_stack_status_error_carries_the_code_only(world: World) -> None:
    def broken(**kwargs: Any) -> None:
        raise cfn_deploy_client_error("Throttling")

    world.cfn.describe_stacks = broken  # type: ignore[assignment,method-assign]
    with pytest.raises(ScriptError, match="cannot read the stack status: Throttling"):
        cfn_deploy.stack_status(world.cfn, FOUNDATION)
