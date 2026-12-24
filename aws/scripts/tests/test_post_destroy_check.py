"""Leftover check: a live NAT or Elastic IP fails it, tombstones and pending deletions do not."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import post_destroy_check
from fakes import FakeFactory, Output, client_error

REPO = "fake-repository-name"
ACCOUNT = "123456789012"
KEY_ARN = f"arn:aws:kms:us-east-2:{ACCOUNT}:key/fake-key-0001"
SECRET_ARN = f"arn:aws:secretsmanager:us-east-2:{ACCOUNT}:secret:sm-fake-dev-AbCdEf"
TASK_DEFINITION_ARN = f"arn:aws:ecs:us-east-2:{ACCOUNT}:task-definition/td-fake-dev:3"
BUCKET_ARN = f"arn:aws:s3:::bucket-fake-{ACCOUNT}-dev"


class FakeTagging:
    def __init__(self) -> None:
        self.resources: list[str] = []
        self.calls: list[dict[str, Any]] = []
        self.error: str | None = None
        self.after_calls: dict[int, list[str]] = {}  # pass number -> resources from that call on

    def get_resources(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.error:
            raise client_error(self.error, f"arn:aws:x:::secret {ACCOUNT}", "GetResources")
        resources = self.resources
        for number, items in sorted(self.after_calls.items()):
            if len(self.calls) >= number:
                resources = items
        return {"ResourceTagMappingList": [{"ResourceARN": arn} for arn in resources]}


class FakeEc2:
    def __init__(self) -> None:
        self.nats: list[dict[str, str]] = []
        self.addresses: list[dict[str, str]] = []
        self.filters: list[Any] = []

    def describe_nat_gateways(self, **kwargs: Any) -> dict[str, Any]:
        self.filters.append(kwargs["Filter"])
        wanted = next(f["Values"] for f in kwargs["Filter"] if f["Name"] == "state")
        return {"NatGateways": [n for n in self.nats if n["State"] in wanted]}

    def describe_addresses(self, **kwargs: Any) -> dict[str, Any]:
        self.filters.append(kwargs["Filters"])
        return {"Addresses": self.addresses}


class FakeKms:
    def __init__(self) -> None:
        self.states: dict[str, str] = {}

    def describe_key(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs["KeyId"] not in self.states:
            raise client_error("NotFoundException", operation="DescribeKey")
        return {"KeyMetadata": {"KeyState": self.states[kwargs["KeyId"]]}}


class FakeSecretsManager:
    def __init__(self) -> None:
        self.pending: set[str] = set()
        self.live: set[str] = set()

    def describe_secret(self, **kwargs: Any) -> dict[str, Any]:
        secret = kwargs["SecretId"]
        if secret in self.pending:
            return {"DeletedDate": "2026-12-14"}
        if secret in self.live:
            return {}
        raise client_error("ResourceNotFoundException", operation="DescribeSecret")


class FakeEcsReader:
    def __init__(self) -> None:
        self.active_task_definitions: set[str] = set()
        self.status = "INACTIVE"

    def describe_task_definition(self, **kwargs: Any) -> dict[str, Any]:
        status = "ACTIVE" if kwargs["taskDefinition"] in self.active_task_definitions else "INACTIVE"
        return {"taskDefinition": {"status": status}}

    def describe_clusters(self, **kwargs: Any) -> dict[str, Any]:
        return {"clusters": [{"status": self.status}]}

    def describe_services(self, **kwargs: Any) -> dict[str, Any]:
        return {"services": [{"status": self.status}]}

    def describe_tasks(self, **kwargs: Any) -> dict[str, Any]:
        return {"tasks": [{"lastStatus": self.status}] if self.status else []}


class World:
    def __init__(self) -> None:
        self.tagging = FakeTagging()
        self.ec2 = FakeEc2()
        self.kms = FakeKms()
        self.secrets = FakeSecretsManager()
        self.ecs = FakeEcsReader()
        self.sleeps: list[float] = []
        self.factory = FakeFactory(
            resourcegroupstaggingapi=self.tagging, ec2=self.ec2, kms=self.kms, secretsmanager=self.secrets, ecs=self.ecs
        )

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def main(self, *extra: str) -> tuple[int, Output]:
        out = Output()
        args = ["--repo-name", REPO, "--env", "dev", "--region", "us-east-2", *extra]
        code = post_destroy_check.main(args, factory=self.factory, sleep=self.sleep, emit=out)
        return code, out


@pytest.fixture
def world() -> World:
    return World()


def test_nothing_left_passes(world: World) -> None:
    code, out = world.main()
    assert code == 0
    assert "LEFT OVER: 0" in out.text


def test_a_live_nat_gateway_fails_the_check(world: World) -> None:
    world.ec2.nats = [{"NatGatewayId": "nat-0fake1", "State": "available"}]
    code, out = world.main()
    assert code == 1
    assert "nat gateway" in out.text.lower()


@pytest.mark.parametrize("state", ["deleted", "failed"])
def test_a_deleted_nat_gateway_is_ignored(world: World, state: str) -> None:
    world.ec2.nats = [{"NatGatewayId": "nat-0fake1", "State": state}]
    code, _ = world.main()
    assert code == 0


@pytest.mark.parametrize("state", ["pending", "deleting"])
def test_a_nat_gateway_that_is_going_away_still_counts(world: World, state: str) -> None:
    world.ec2.nats = [{"NatGatewayId": "nat-0fake1", "State": state}]
    assert world.main()[0] == 1


@pytest.mark.parametrize("associated", [True, False])
def test_an_elastic_ip_of_this_repository_fails_the_check(world: World, associated: bool) -> None:
    world.ec2.addresses = [{"AllocationId": "eipalloc-0fake1", **({"AssociationId": "x"} if associated else {})}]
    code, out = world.main()
    assert code == 1
    assert "elastic ip" in out.text.lower()


def test_the_lookups_use_the_repository_and_environment_tags(world: World) -> None:
    world.main()
    tag_filters = world.tagging.calls[0]["TagFilters"]
    assert {"Key": "repo-name", "Values": [REPO]} in tag_filters
    assert {"Key": "env-type", "Values": ["dev"]} in tag_filters
    for filters in world.ec2.filters:
        assert {"Name": "tag:repo-name", "Values": [REPO]} in filters


def test_a_key_pending_deletion_is_labelled_and_does_not_fail(world: World) -> None:
    world.tagging.resources = [KEY_ARN]
    world.kms.states = {KEY_ARN: "PendingDeletion"}
    code, out = world.main()
    assert code == 0
    assert "pending deletion" in out.text.lower()


def test_an_enabled_key_fails(world: World) -> None:
    world.tagging.resources = [KEY_ARN]
    world.kms.states = {KEY_ARN: "Enabled"}
    assert world.main()[0] == 1


def test_a_secret_pending_deletion_is_labelled_and_does_not_fail(world: World) -> None:
    world.tagging.resources = [SECRET_ARN]
    world.secrets.pending = {SECRET_ARN}
    code, out = world.main()
    assert code == 0
    assert "pending deletion" in out.text.lower()


def test_a_live_secret_fails(world: World) -> None:
    world.tagging.resources = [SECRET_ARN]
    world.secrets.live = {SECRET_ARN}
    assert world.main()[0] == 1


def test_a_resource_the_index_still_lists_but_is_gone_does_not_fail(world: World) -> None:
    world.tagging.resources = [TASK_DEFINITION_ARN, KEY_ARN, SECRET_ARN]
    code, _ = world.main()
    assert code == 0


def test_an_active_task_definition_fails(world: World) -> None:
    world.tagging.resources = [TASK_DEFINITION_ARN]
    world.ecs.active_task_definitions = {TASK_DEFINITION_ARN}
    assert world.main()[0] == 1


def test_a_kind_without_a_special_case_is_a_leftover(world: World) -> None:
    world.tagging.resources = [f"arn:aws:sqs:us-east-2:{ACCOUNT}:q-fake-dev"]
    assert world.main()[0] == 1


def test_the_nat_and_address_found_by_tag_are_not_counted_twice(world: World) -> None:
    world.ec2.nats = [{"NatGatewayId": "nat-0fake1", "State": "available"}]
    world.tagging.resources = [f"arn:aws:ec2:us-east-2:{ACCOUNT}:natgateway/nat-0fake1"]
    _, out = world.main()
    assert "LEFT OVER: 1" in out.text


def test_a_leftover_that_disappears_is_retried_until_the_last_pass(world: World) -> None:
    world.tagging.resources = [f"arn:aws:sqs:us-east-2:{ACCOUNT}:q-fake-dev"]
    world.tagging.after_calls = {2: []}
    code, _ = world.main("--retries", "4", "--wait", "7")
    assert code == 0
    assert world.sleeps == [7]
    assert len(world.tagging.calls) == 2


def test_a_leftover_that_stays_stops_after_the_given_passes(world: World) -> None:
    world.ec2.addresses = [{"AllocationId": "eipalloc-0fake1"}]
    code, _ = world.main("--retries", "3", "--wait", "5")
    assert code == 1
    assert world.sleeps == [5, 5]
    assert len(world.tagging.calls) == 3


def test_nothing_identifying_is_printed(world: World) -> None:
    world.tagging.resources = [BUCKET_ARN, TASK_DEFINITION_ARN, f"arn:aws:sqs:us-east-2:{ACCOUNT}:q-fake-dev"]
    world.ecs.active_task_definitions = {TASK_DEFINITION_ARN}
    code, out = world.main()
    assert code == 1
    assert ACCOUNT not in out.text and "arn:" not in out.text


def test_a_read_failure_exits_two_and_names_only_the_code(world: World) -> None:
    world.tagging.error = "AccessDenied"
    code, out = world.main()
    assert code == 2
    assert "AccessDenied" in out.text
    assert ACCOUNT not in out.text and "arn:" not in out.text


def test_no_bucket_is_read_and_iac_tool_is_not_needed(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IAC_TOOL", "terraform")
    code, _ = world.main()
    assert code == 0
    assert "s3" not in {service for service, _ in world.factory.requested}


@pytest.mark.parametrize("kind", ["cluster/c-fake-dev", "service/c-fake-dev/s-fake-dev"])
def test_an_ecs_cluster_or_service_counts_only_while_it_is_active(world: World, kind: str) -> None:
    world.tagging.resources = [f"arn:aws:ecs:us-east-2:{ACCOUNT}:{kind}"]
    assert world.main()[0] == 0
    world.ecs.status = "ACTIVE"
    assert world.main()[0] == 1


def test_a_deleted_ec2_resource_still_in_the_index_does_not_fail(world: World) -> None:
    arn = f"arn:aws:ec2:us-east-2:{ACCOUNT}:security-group/sg-0fake0001"
    world.tagging.resources = [arn]
    groups: list[dict[str, str]] = []
    world.ec2.describe_security_groups = lambda **kwargs: {"SecurityGroups": groups}  # type: ignore[attr-defined]
    assert world.main()[0] == 0
    groups.append({"GroupId": "sg-0fake0001"})
    assert world.main()[0] == 1


@pytest.mark.parametrize(("status", "code"), [("RUNNING", 1), ("STOPPED", 0), ("", 0)])
def test_an_ecs_task_counts_only_while_it_is_not_stopped(world: World, status: str, code: int) -> None:
    world.tagging.resources = [f"arn:aws:ecs:us-east-2:{ACCOUNT}:task/ecsc-fake-dev/0fake0001"]
    world.ecs.status = status
    assert world.main()[0] == code


@pytest.mark.parametrize(
    ("state", "code", "label"), [("Enabled", 0, "(not counted): 2"), ("Disabled", 1, "LEFT OVER: 2")]
)
def test_the_history_table_and_its_key_are_kept_while_the_key_is_enabled(
    world: World, state: str, code: int, label: str
) -> None:
    table = f"arn:aws:dynamodb:us-east-2:{ACCOUNT}:table/tb-useast2-oecalc-ecs-history-dev"
    name = [{"Key": "Name", "Value": "kms-useast2-oecalc-ecs-history-dev"}]
    listed = [{"ResourceARN": table}, {"ResourceARN": KEY_ARN, "Tags": name}]
    world.tagging.get_resources = lambda **kwargs: {"ResourceTagMappingList": listed}  # type: ignore[method-assign]
    description = {"Table": {"SSEDescription": {"KMSMasterKeyArn": KEY_ARN}}}
    world.factory.clients["dynamodb"] = SimpleNamespace(describe_table=lambda **kwargs: description)
    world.kms.states = {KEY_ARN: state}
    result, out = world.main()
    assert result == code
    assert label in out.text


@pytest.mark.parametrize(
    ("status", "code", "label"),
    [("UPDATE_COMPLETE", 0, "(not counted): 1"), ("UPDATE_ROLLBACK_FAILED", 1, "LEFT OVER: 1")],
)
def test_the_history_stack_is_kept_only_while_it_is_healthy(world: World, status: str, code: int, label: str) -> None:
    name = "stk-useast2-oecalc-ecs-history-dev"
    world.tagging.resources = [f"arn:aws:cloudformation:us-east-2:{ACCOUNT}:stack/{name}/0fake"]
    found = {"Stacks": [{"StackStatus": status}]}
    world.factory.clients["cloudformation"] = SimpleNamespace(describe_stacks=lambda **kwargs: found)
    result, out = world.main()
    assert result == code
    assert label in out.text
