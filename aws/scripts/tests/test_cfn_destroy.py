"""Destroy DEV: plan by default, the refusals, the order of the steps, the cleanups and the masking."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import cfn_destroy
from cfn_deploy import NAT_MAX_POLLS
from deploy_world import APP, FOUNDATION, FakeEc2, FakeLambdaClient, FakeStackCfn
from fakes import FakeFactory, Output, client_error
from iac_common import ScriptError
from mask import Masker
from support import REAL_AWS, fake_outputs

ZONE_ID = "Z0FAKEZONE000001"
POSTGRES = FOUNDATION.replace("-foundation-", "-postgres-")
REPOSITORY = "over-engineered-simple-calculator-container-version"


def api_host() -> str:
    parameters = json.loads((REAL_AWS / "cloudformation" / "parameters" / "dev-us-east-2.json").read_text("utf-8"))
    return "api." + str(parameters["Parameters"]["WebOrigin"]).removeprefix("https://")


class DestroyEc2(FakeEc2):
    """NAT gateways that disappear some polls after the scheduler turns them off, the NAT address and extras."""

    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.nats: list[dict[str, str]] = [{"NatGatewayId": "nat-0fake1", "State": "available"}]
        self.stopping = False
        self.polls_after_off = 2
        self.stuck = False
        self.eip_stays = False
        self.addresses: list[dict[str, str]] = [{"AllocationId": "eipalloc-0fake1", "AssociationId": "eipassoc-0fake1"}]
        self.endpoints: list[dict[str, str]] = []
        self.groups: list[dict[str, str]] = []
        self.address_filters: list[Any] = []

    def turn_off(self) -> None:
        self.stopping = True

    def describe_nat_gateways(self, **kwargs: Any) -> dict[str, Any]:
        if self.stopping and not self.stuck:
            if self.polls_after_off <= 0:
                self.nats = []
                if not self.eip_stays:
                    self.addresses = [{"AllocationId": a["AllocationId"]} for a in self.addresses]
                self.events.append("nat_deleted")
            self.polls_after_off -= 1
        wanted = next(f["Values"] for f in kwargs["Filter"] if f["Name"] == "state")
        return {"NatGateways": [n for n in self.nats if n["State"] in wanted]}

    def describe_addresses(self, **kwargs: Any) -> dict[str, Any]:
        self.address_filters.append(kwargs["Filters"])
        return {"Addresses": self.addresses}

    def describe_vpc_endpoints(self, **kwargs: Any) -> dict[str, Any]:
        return {"VpcEndpoints": self.endpoints}

    def describe_security_groups(self, **kwargs: Any) -> dict[str, Any]:
        return {"SecurityGroups": self.groups}


class OffLambda(FakeLambdaClient):
    def __init__(self, events: list[str], ec2: DestroyEc2) -> None:
        super().__init__(events)
        self.ec2 = ec2

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        action = json.loads(kwargs["Payload"])["action"]
        self.calls.append(kwargs)
        self.events.append(f"nat_{action}")
        self.ec2.turn_off()
        return {"FunctionError": self.error} if self.error else {"StatusCode": 200}


class DestroyCfn(FakeStackCfn):
    def __init__(self, events: list[str], foundation: str, app: str) -> None:
        super().__init__(events, foundation, app)
        self.fail_delete: set[str] = set()
        self.keep: set[str] = set()  # delete_stack accepted but the stack stays as it is
        self.data_store = "dynamodb"  # the DataStore parameter of the deployed app root

    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        found = super().describe_stacks(**kwargs)
        found["Stacks"][0]["Parameters"] = [{"ParameterKey": "DataStore", "ParameterValue": self.data_store}]
        return found

    def delete_stack(self, **kwargs: Any) -> dict[str, Any]:
        name = kwargs["StackName"]
        if name in self.keep:
            self.events.append(f"delete_stack:{self._kind(name)}")
            return {}
        super().delete_stack(**kwargs)
        if name in self.fail_delete:
            self.final[name] = "DELETE_FAILED"
        return {}


class VersionedBucket:
    def __init__(self, events: list[str], versions: int = 3, markers: int = 1) -> None:
        self.events = events
        self.versions = [{"Key": f"k{i}", "VersionId": f"v{i}"} for i in range(versions)]
        self.markers = [{"Key": f"m{i}", "VersionId": f"d{i}"} for i in range(markers)]
        self.page = 2
        self.errors: list[dict[str, str]] = []
        self.missing = False
        self.deleted: list[dict[str, str]] = []
        self.noop = False

    def list_object_versions(self, **kwargs: Any) -> dict[str, Any]:
        if self.missing:
            raise client_error("NoSuchBucket", operation="ListObjectVersions")
        items = [("Versions", v) for v in self.versions] + [("DeleteMarkers", m) for m in self.markers]
        page = items[: self.page]
        return {
            "Versions": [i for k, i in page if k == "Versions"],
            "DeleteMarkers": [i for k, i in page if k == "DeleteMarkers"],
        }

    def delete_objects(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("empty_bucket")
        objects = kwargs["Delete"]["Objects"]
        assert all(set(o) == {"Key", "VersionId"} for o in objects)
        if self.noop:
            return {}
        self.deleted += objects
        ids = {o["VersionId"] for o in objects}
        self.versions = [v for v in self.versions if v["VersionId"] not in ids]
        self.markers = [m for m in self.markers if m["VersionId"] not in ids]
        return {"Errors": self.errors} if self.errors else {}


class FakeSecrets:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.items: list[dict[str, Any]] = []
        self.deleted: list[dict[str, Any]] = []

    def list_secrets(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["IncludePlannedDeletion"] is True
        return {"SecretList": self.items}

    def delete_secret(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("force_delete_secret")
        self.deleted.append(kwargs)
        return {}


class FakeRoute53:
    def __init__(self) -> None:
        zone = api_host().split(".", 1)[1]
        self.zones: list[dict[str, Any]] = [{"Id": f"/hostedzone/{ZONE_ID}", "Name": f"{zone}.", "Config": {}}]
        self.records: list[dict[str, Any]] = []
        self.error: str | None = None

    def list_hosted_zones(self, **kwargs: Any) -> dict[str, Any]:
        if self.error:
            raise client_error(self.error, operation="ListHostedZones")
        return {"HostedZones": self.zones, "IsTruncated": False}

    def list_resource_record_sets(self, **kwargs: Any) -> dict[str, Any]:
        return {"ResourceRecordSets": self.records, "IsTruncated": False}

    @staticmethod
    def weighted(identifier: str, weight: int) -> dict[str, Any]:
        return {"Name": f"{api_host()}.", "Type": "A", "SetIdentifier": identifier, "Weight": weight}


class DestroyWorld:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.cfn = DestroyCfn(self.events, FOUNDATION, APP)
        self.cfn.status = dict.fromkeys(self.cfn.kinds, "CREATE_COMPLETE")
        self.cfn.outputs = {**fake_outputs(), "IngestBucketName": "fake-ingest-bucket-dev-0001"}
        self.ec2 = DestroyEc2(self.events)
        self.lam = OffLambda(self.events, self.ec2)
        self.s3 = VersionedBucket(self.events)
        self.secrets = FakeSecrets(self.events)
        self.route53 = FakeRoute53()
        self.route53.records = [FakeRoute53.weighted("sls", 100), FakeRoute53.weighted("ecs", 0)]
        self.sleeps: list[float] = []
        self.factory = FakeFactory(
            cloudformation=self.cfn,
            ec2=self.ec2,
            s3=self.s3,
            secretsmanager=self.secrets,
            route53=self.route53,
            **{"lambda": self.lam},
        )

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


@pytest.fixture(autouse=True)
def noon(monkeypatch: pytest.MonkeyPatch) -> None:
    """The command line refuses a destroy in the morning window; the tests must not depend on the time of day."""
    monkeypatch.setattr(cfn_destroy, "_now", lambda: datetime(2026, 12, 23, 17, tzinfo=UTC))


@pytest.fixture
def world() -> DestroyWorld:
    return DestroyWorld()


def run(
    world: DestroyWorld, out: Output | None = None, *, mode: str = "destroy", env: str = "dev"
) -> cfn_destroy.DestroyResult:
    return cfn_destroy.destroy(
        env,
        mode=mode,
        region="us-east-2",
        factory=world.factory,
        emit=out or Output(),
        sleep=world.sleep,
        masker=Masker(out or Output()),
        aws_root=REAL_AWS,
    )


def writes(world: DestroyWorld) -> list[str]:
    return [e for e in world.events if not e.startswith("create_change_set")]


# -- plan (default, read-only) --------------------------------------------------------------------


def test_plan_changes_nothing_and_says_so(world: DestroyWorld) -> None:
    out = Output()
    result = run(world, out, mode="plan")
    assert world.events == []
    assert world.s3.deleted == [] and world.secrets.deleted == []
    assert result.executed is False
    assert "plan" in out.text.lower()
    assert any("NAT" in line for line in result.summary)


def test_the_command_line_defaults_to_plan(world: DestroyWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    out: list[str] = []
    code = cfn_destroy.main(
        ["--env", "dev"],
        environ={"AWS_REGION": "us-east-2"},
        factory=world.factory,
        sleep=world.sleep,
        aws_root=REAL_AWS,
        emit=out.append,
    )
    assert code == 0
    assert world.events == []


# -- order -----------------------------------------------------------------------------------------


def test_destroy_runs_the_steps_in_the_order_of_the_design(world: DestroyWorld) -> None:
    world.secrets.items = [{"Name": "sm-useast2-oecalc-ecs-app-dev", "DeletedDate": "2026-12-14"}]
    result = run(world)
    assert result.executed is True
    assert writes(world) == [
        "nat_off",
        "nat_deleted",
        "empty_bucket",
        "empty_bucket",
        "delete_stack:app",
        "delete_stack:postgres",
        "delete_stack:foundation",
        "force_delete_secret",
    ]  # the history stack is in no delete call


@pytest.mark.parametrize("mode", ["plan", "destroy"])
def test_the_history_stack_is_named_as_kept(world: DestroyWorld, mode: str) -> None:
    assert any(line.startswith("Kept: history stack") for line in run(world, mode=mode).summary)


def test_the_two_halves_split_before_the_foundation_so_that_the_session_is_renewed(world: DestroyWorld) -> None:
    def half(name: str, hour: int) -> int:
        return cfn_destroy.main(
            ["--env", "dev", "--mode", "destroy", "--half", name],
            environ={"AWS_REGION": "us-east-2"},
            factory=world.factory,
            sleep=world.sleep,
            emit=lambda line: None,
            clock=lambda: datetime(2026, 12, 23, hour, tzinfo=UTC),
        )

    assert half("last", 17) == 1 and writes(world) == []  # refused while app or postgres exist
    assert half("first", 11) == 0
    assert writes(world)[-2:] == ["delete_stack:app", "delete_stack:postgres"]
    assert half("last", 12) == 0  # started before the morning window: it is finished inside it
    assert writes(world)[-1] == "delete_stack:foundation"


def test_the_ecs_weight_is_read_before_anything_changes(world: DestroyWorld) -> None:
    world.route53.records = [FakeRoute53.weighted("ecs", 0)]
    run(world)
    assert world.events[0] == "nat_off"
    assert ("route53", "us-east-2") in world.factory.requested


def test_the_bucket_is_emptied_page_by_page_with_every_version_and_marker(world: DestroyWorld) -> None:
    run(world)
    assert len(world.s3.deleted) == 4
    assert world.s3.versions == [] and world.s3.markers == []


def test_a_missing_bucket_is_not_an_error(world: DestroyWorld) -> None:
    world.s3.missing = True
    run(world)
    assert "empty_bucket" not in world.events and "delete_stack:foundation" in world.events


def test_a_delete_error_on_the_bucket_stops_before_the_stacks(world: DestroyWorld) -> None:
    world.s3.errors = [{"Key": "k0", "Code": "AccessDenied"}]
    with pytest.raises(ScriptError, match="could not be deleted"):
        run(world)
    assert "delete_stack:app" not in world.events


def test_a_bucket_that_never_empties_stops_after_the_passes(world: DestroyWorld) -> None:
    world.s3.noop = True
    with pytest.raises(ScriptError, match="maximum number of passes"):
        run(world)
    assert "delete_stack:app" not in world.events


# -- refusals --------------------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["prod", "stage"])
def test_any_environment_but_dev_is_refused(world: DestroyWorld, env: str) -> None:
    with pytest.raises(ScriptError):
        run(world, env=env)
    assert world.events == []
    assert world.factory.requested == []


@pytest.mark.parametrize("mode", ["plan", "destroy"])
def test_destroy_refuses_while_ecs_still_has_weight(world: DestroyWorld, mode: str) -> None:
    world.route53.records = [FakeRoute53.weighted("sls", 0), FakeRoute53.weighted("ecs", 50)]
    with pytest.raises(ScriptError, match="weight"):
        run(world, mode=mode)
    assert world.events == []


def test_no_ecs_record_lets_the_destroy_go_on(world: DestroyWorld) -> None:
    world.route53.records = [FakeRoute53.weighted("sls", 100)]
    out = Output()
    run(world, out)
    assert "delete_stack:foundation" in world.events
    assert "no ecs record" in out.text


def test_the_weight_check_fails_closed_when_route53_cannot_be_read(world: DestroyWorld) -> None:
    world.route53.error = "AccessDenied"
    with pytest.raises(ScriptError, match="AccessDenied"):
        run(world)
    assert world.events == []


def test_the_foundation_is_refused_while_the_app_root_exists(world: DestroyWorld) -> None:
    world.cfn.keep = {APP}  # the delete is accepted but the stack stays
    with pytest.raises(ScriptError, match="app root"):
        cfn_destroy.delete_foundation_if_app_gone(
            world.cfn, app_name=APP, foundation_name=FOUNDATION, sleep=world.sleep, emit=Output()
        )
    assert "delete_stack:foundation" not in world.events


def test_a_failed_app_deletion_stops_before_the_foundation(world: DestroyWorld) -> None:
    world.cfn.fail_delete = {APP}
    with pytest.raises(ScriptError, match="app"):
        run(world)
    assert "delete_stack:app" in world.events
    assert "delete_stack:foundation" not in world.events


def test_guardduty_endpoint_and_group_block_the_foundation_deletion(world: DestroyWorld) -> None:
    world.ec2.endpoints = [{"VpcEndpointId": "vpce-0guard1"}]
    world.ec2.groups = [{"GroupId": "sg-0guard1"}]
    out = Output()
    with pytest.raises(ScriptError, match="GuardDuty") as raised:
        run(world, out)
    assert "1 VPC endpoint" in str(raised.value) and "1 security group" in str(raised.value)
    assert "vpce-0guard1" not in str(raised.value) + out.text
    assert "delete_stack:app" in world.events and "delete_stack:foundation" not in world.events


def test_the_plan_reports_a_guardduty_blocker(world: DestroyWorld) -> None:
    world.ec2.groups = [{"GroupId": "sg-0guard1"}]
    result = run(world, mode="plan")
    assert any("blocking" in line and "GuardDuty" in line for line in result.summary)
    assert world.events == []


# -- NAT -------------------------------------------------------------------------------------------


def test_the_nat_is_off_and_gone_before_the_bucket_and_the_stacks(world: DestroyWorld) -> None:
    run(world)
    assert world.events.index("nat_deleted") < world.events.index("empty_bucket")
    assert world.sleeps  # it waited


def test_a_nat_that_never_goes_away_fails_the_wait(world: DestroyWorld) -> None:
    world.ec2.stuck = True
    with pytest.raises(ScriptError, match="NAT"):
        run(world)
    assert "empty_bucket" not in world.events
    assert len(world.sleeps) <= NAT_MAX_POLLS


def test_the_nat_address_must_be_released(world: DestroyWorld) -> None:
    world.ec2.eip_stays = True
    with pytest.raises(ScriptError, match="Elastic IP"):
        run(world)
    assert "empty_bucket" not in world.events
    assert world.ec2.address_filters[0] == [
        {"Name": "tag:repo-name", "Values": [REPOSITORY]},
        {"Name": "tag:env-type", "Values": ["dev"]},
    ]


def test_a_scheduler_error_stops_the_destroy(world: DestroyWorld) -> None:
    world.lam.error = "Unhandled"
    with pytest.raises(ScriptError, match="Unhandled"):
        run(world)
    assert "delete_stack:app" not in world.events


# -- secrets and a missing environment --------------------------------------------------------------


def test_only_the_secrets_pending_deletion_are_force_deleted(world: DestroyWorld) -> None:
    world.secrets.items = [
        {"Name": "sm-useast2-oecalc-ecs-app-dev", "DeletedDate": "2026-12-14"},
        {"Name": "sm-useast2-oecalc-ecs-app-dev-other"},
    ]
    run(world)
    assert world.secrets.deleted == [{"SecretId": "sm-useast2-oecalc-ecs-app-dev", "ForceDeleteWithoutRecovery": True}]


def test_a_secret_still_live_is_reported_not_deleted(world: DestroyWorld) -> None:
    world.secrets.items = [{"Name": "sm-useast2-oecalc-ecs-app-dev"}]
    out = Output()
    run(world, out)
    assert world.secrets.deleted == []
    assert "still exists" in out.text


def test_nothing_to_destroy_is_a_clean_run(world: DestroyWorld) -> None:
    world.cfn.status = dict.fromkeys(world.cfn.kinds)
    out = Output()
    result = run(world, out)
    assert result.executed is True
    assert [e for e in world.events if e.startswith(("nat", "delete", "empty"))] == []
    assert "does not exist" in out.text


def test_a_foundation_without_outputs_skips_the_nat_and_the_bucket(world: DestroyWorld) -> None:
    world.cfn.outputs = {}
    out = Output()
    run(world, out)
    assert "nat_off" not in world.events and "empty_bucket" not in world.events
    assert "delete_stack:foundation" in world.events


# -- masking and the command line ---------------------------------------------------------------------


def test_identifiers_are_masked_before_use_and_never_printed(world: DestroyWorld) -> None:
    out = Output()
    run(world, out)
    bucket = "fake-ingest-bucket-dev-0001"
    first_use = next(
        (i for i, line in enumerate(out.lines) if bucket in line and not line.startswith("::add-mask::")), None
    )
    assert f"::add-mask::{bucket}" in out.lines
    assert first_use is None
    assert f"::add-mask::{ZONE_ID}" in out.lines
    assert "vpc-0fakevpc00000001" not in "\n".join(line for line in out.lines if not line.startswith("::add-mask::"))


def test_the_region_must_match_the_registry(world: DestroyWorld) -> None:
    code = cfn_destroy.main(
        ["--env", "dev", "--mode", "destroy"],
        environ={"AWS_REGION": "eu-west-1"},
        factory=world.factory,
        sleep=world.sleep,
        aws_root=REAL_AWS,
        emit=lambda line: None,
    )
    assert code == 1
    assert world.events == []


def test_main_refuses_prod_with_exit_one(world: DestroyWorld, capsys: pytest.CaptureFixture[str]) -> None:
    code = cfn_destroy.main(
        ["--env", "prod", "--mode", "destroy"],
        environ={"AWS_REGION": "us-east-2"},
        factory=world.factory,
        sleep=world.sleep,
        aws_root=REAL_AWS,
        emit=lambda line: None,
    )
    assert code == 1
    assert "refused" in capsys.readouterr().err


def test_an_unexpected_error_prints_only_the_class(world: DestroyWorld, capsys: pytest.CaptureFixture[str]) -> None:
    world.route53.list_hosted_zones = lambda **_: 1 / 0  # type: ignore[method-assign,assignment]
    code = cfn_destroy.main(
        ["--env", "dev", "--mode", "destroy"],
        environ={"AWS_REGION": "us-east-2"},
        factory=world.factory,
        sleep=world.sleep,
        aws_root=REAL_AWS,
        emit=lambda line: None,
    )
    assert code == 1
    assert "ZeroDivisionError" in capsys.readouterr().err


def test_the_summary_goes_to_the_step_summary_file(world: DestroyWorld, tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    code = cfn_destroy.main(
        ["--env", "dev"],
        environ={"AWS_REGION": "us-east-2", "GITHUB_STEP_SUMMARY": str(summary)},
        factory=world.factory,
        sleep=world.sleep,
        aws_root=REAL_AWS,
        emit=lambda line: None,
    )
    assert code == 0
    assert "plan" in summary.read_text(encoding="utf-8").lower()


# Panama is UTC-5 all year: the window 07:00-08:20 is 12:00-13:20 UTC.
@pytest.mark.parametrize(
    ("hour", "minute", "mode", "code"),
    [
        (11, 59, "destroy", 0),
        (12, 0, "destroy", 1),
        (13, 19, "destroy", 1),
        (13, 20, "destroy", 0),
        (13, 0, "plan", 0),
    ],
)
def test_destroy_is_refused_around_the_morning_nat_schedule(
    world: DestroyWorld, hour: int, minute: int, mode: str, code: int
) -> None:
    result = cfn_destroy.main(
        ["--env", "dev", "--mode", mode],
        environ={"AWS_REGION": "us-east-2"},
        factory=world.factory,
        sleep=world.sleep,
        clock=lambda: datetime(2026, 12, 23, hour, minute, tzinfo=UTC),
    )
    assert result == code
    assert (writes(world) == []) == (code == 1 or mode == "plan")
