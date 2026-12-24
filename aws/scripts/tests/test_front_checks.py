"""Front checks: each pass and each fail, against moto and small fakes; no value reaches a message."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import pytest
from moto import mock_aws

import front_checks
from fakes import Output, client_error
from iac_common import ClientFactory
from mask import Masker
from support import FAKE_ACCOUNT

REGION = "us-east-2"
BOUNDARY = "iamp-useast2-baseline-boundary-org"
CERT_PARAMETER = "/oecalc/dev/api-certificate-arn"
CERT_ARN = f"arn:aws:acm:{REGION}:{FAKE_ACCOUNT}:certificate/fake-certificate-id"
BUCKET_PARAMETER = "/addons/org/sam-artifacts/bucket-name"
BUCKET = "fake-artifacts-bucket-0001"
POOL = "us-east-2_FakePool1"
CLIENT = "fakeclientid0123456789abcd"
ROLE = f"arn:aws:iam::{FAKE_ACCOUNT}:role/fake-deploy-role"
DEV_SECRET = "sm-useast2-oecalc-ecs-app-dev"
DEV_ALIAS = "alias/kms-useast2-oecalc-ecs-data-dev"
DEV_PARAMETER = "/oecalc/dev/api-backends/ecs/dns-name"
HISTORY_TABLE = "tb-useast2-oecalc-ecs-history-dev"
HISTORY_ALIAS = "alias/kms-useast2-oecalc-ecs-history-dev"
STATE_PARAMETER = "/addons/org/tfstate/bucket-name"
STATE_KEY = "over-engineered-simple-calculator-container-version/dev/history-store/terraform.tfstate"
NOON = datetime(2026, 12, 14, 17, 0, tzinfo=UTC)  # 12:00 in America/Panama


class FakeAcm:
    def __init__(self, status: str = "ISSUED", error: str | None = None) -> None:
        self.status = status
        self.error = error

    def describe_certificate(self, **kwargs: Any) -> dict[str, Any]:
        if self.error:
            raise client_error(self.error, f"arn {FAKE_ACCOUNT}", "DescribeCertificate")
        return {"Certificate": {"Status": self.status}}


class FakeStacks:
    """describe_stacks over a set of existing stack names."""

    def __init__(self, existing: set[str] | None = None) -> None:
        self.existing = existing or set()
        self.resources: list[dict[str, str]] = []

    def describe_stack_resources(self, **kwargs: Any) -> dict[str, Any]:
        return {"StackResources": self.resources}

    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        name = kwargs["StackName"]
        if name not in self.existing:
            raise client_error("ValidationError", f"Stack with id {name} does not exist", "DescribeStacks")
        return {"Stacks": [{"StackName": name, "StackStatus": "CREATE_COMPLETE"}]}


class World:
    """A moto account holding everything the dev checks need, with fakes for ACM and CloudFormation."""

    def __init__(self) -> None:
        self.acm = FakeAcm()
        self.stacks = FakeStacks()
        self.overrides: dict[str, Any] = {"acm": self.acm, "cloudformation": self.stacks}
        ssm = boto3.client("ssm", region_name=REGION)
        for env in ("dev", "prod"):
            ssm.put_parameter(Name=f"/oecalc/{env}/api-certificate-arn", Value=CERT_ARN, Type="String")
        ssm.put_parameter(Name=BUCKET_PARAMETER, Value=BUCKET, Type="String")
        boto3.client("iam", region_name=REGION).create_policy(
            PolicyName=BOUNDARY,
            PolicyDocument=json.dumps(
                {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "s3:Get*", "Resource": "*"}]}
            ),
        )
        boto3.client("s3", region_name=REGION).create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION}
        )

    def factory(self) -> ClientFactory:
        def build(service: str, region: str) -> Any:
            return self.overrides.get(service) or boto3.client(service, region_name=region)

        return build


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SECURITY_TOKEN", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    with mock_aws():
        yield World()


def good_environ(**overrides: str) -> dict[str, str]:
    values = {
        "COGNITO_USER_POOL_ID": POOL,
        "COGNITO_APP_CLIENT_ID": CLIENT,
        "AWS_ACCOUNT_ID": FAKE_ACCOUNT,
        "ROLE_ARN": ROLE,
        "PROD_FINOPS_BUDGET_RECORD": "recorded",
        "PROD_NESTED_POLICY_REHEARSAL": "passed",
    }
    values.update(overrides)
    return values


def run(
    world: World,
    aws_tree: Path,
    *,
    env: str = "dev",
    environ: dict[str, str] | None = None,
    out: Output | None = None,
    when: datetime = NOON,
    bucket: bool = True,
    require_secrets: bool = True,
    history_owner: bool = False,
) -> front_checks.Report:
    return front_checks.run_checks(
        env,
        world.factory(),
        environ=good_environ() if environ is None else environ,
        masker=Masker(out or Output()),
        bucket=bucket,
        require_secrets=require_secrets,
        history_owner=history_owner,
        aws_root=aws_tree,
        clock=lambda: when,
    )


def test_every_check_passes_on_a_ready_dev_account(world: World, aws_tree: Path) -> None:
    report = run(world, aws_tree)
    assert report.failures == []
    assert report.passed == [
        "IAC_TOOL",
        "secrets present",
        "cognito values",
        "NAT off time",
        "account",
        "permissions boundary",
        "certificate",
        "reserved names",
        "artifacts bucket",
    ]
    assert len(report.warnings) == 1
    assert "cannot be read" in report.warnings[0]


@pytest.mark.parametrize("value", ["Terraform", "x"])
def test_iac_tool_other_than_cloudformation_fails_without_echoing_it(world: World, aws_tree: Path, value: str) -> None:
    report = run(world, aws_tree, environ=good_environ(IAC_TOOL=value))
    assert any("IAC_TOOL must be cloudformation" in f for f in report.failures)
    assert not any(value in f.replace("IAC_TOOL", "").replace("cloudformation", "") for f in report.failures)


@pytest.mark.parametrize("value", ["", "cloudformation"])
def test_iac_tool_unset_or_cloudformation_passes(world: World, aws_tree: Path, value: str) -> None:
    assert run(world, aws_tree, environ=good_environ(IAC_TOOL=value)).failures == []


def test_terraform_passes_in_dev_without_the_name_check_and_fails_in_prod(world: World, aws_tree: Path) -> None:
    environ = good_environ(IAC_TOOL="terraform")
    report = run(world, aws_tree, environ=environ)
    assert report.failures == []
    assert "reserved names" not in report.passed
    assert any("dev only" in f for f in run(world, aws_tree, env="prod", environ=environ).failures)


@pytest.mark.parametrize("name", ["ROLE_ARN", "AWS_ACCOUNT_ID"])
def test_an_empty_secret_fails_by_name(world: World, aws_tree: Path, name: str) -> None:
    report = run(world, aws_tree, environ=good_environ(**{name: " "}))
    assert any(f"empty or missing secrets: {name}" in f for f in report.failures)


def test_secrets_are_checked_only_when_asked(world: World, aws_tree: Path) -> None:
    report = run(
        world, aws_tree, environ={k: v for k, v in good_environ().items() if k != "ROLE_ARN"}, require_secrets=False
    )
    assert report.failures == []


def test_the_wrong_account_fails_without_showing_either_id(world: World, aws_tree: Path) -> None:
    report = run(world, aws_tree, environ=good_environ(AWS_ACCOUNT_ID="999999999999"))
    assert any("do not point to the account" in f for f in report.failures)
    assert not any("999999999999" in f or FAKE_ACCOUNT in f for f in report.failures)


def test_cognito_values_are_required_masked_and_never_printed(world: World, aws_tree: Path) -> None:
    out = Output()
    report = run(world, aws_tree, environ=good_environ(COGNITO_APP_CLIENT_ID=""), out=out)
    assert report.failures == ["empty or missing variables: COGNITO_APP_CLIENT_ID"]
    assert f"::add-mask::{POOL}" in out.lines
    assert all(POOL not in line for line in out.lines if not line.startswith("::add-mask::"))


def test_a_missing_boundary_policy_is_an_owner_action(world: World, aws_tree: Path) -> None:
    iam = boto3.client("iam", region_name=REGION)
    iam.delete_policy(PolicyArn=f"arn:aws:iam::{FAKE_ACCOUNT}:policy/{BOUNDARY}")
    report = run(world, aws_tree)
    assert any("owner action: account baseline" in f for f in report.failures)


def test_a_missing_certificate_parameter_is_an_owner_action(world: World, aws_tree: Path) -> None:
    boto3.client("ssm", region_name=REGION).delete_parameter(Name=CERT_PARAMETER)
    report = run(world, aws_tree)
    assert any("owner action: apply shared-resources for dev" in f for f in report.failures)


def test_a_certificate_that_is_not_issued_fails_and_the_arn_is_masked(world: World, aws_tree: Path) -> None:
    world.acm.status = "PENDING_VALIDATION"
    out = Output()
    report = run(world, aws_tree, out=out)
    assert any("not ISSUED (status PENDING_VALIDATION)" in f for f in report.failures)
    assert f"::add-mask::{CERT_ARN}" in out.lines
    assert not any(CERT_ARN in f for f in report.failures)


def test_a_certificate_read_error_carries_the_code_only(world: World, aws_tree: Path) -> None:
    world.acm.error = "AccessDeniedException"
    report = run(world, aws_tree)
    assert any("AccessDeniedException" in f for f in report.failures)
    assert not any(FAKE_ACCOUNT in f for f in report.failures)


def test_a_missing_artifacts_parameter_is_an_owner_action(world: World, aws_tree: Path) -> None:
    boto3.client("ssm", region_name=REGION).delete_parameter(Name=BUCKET_PARAMETER)
    report = run(world, aws_tree)
    assert any("owner action: account add-ons" in f for f in report.failures)


def test_a_bucket_that_does_not_exist_fails_and_is_masked(world: World, aws_tree: Path) -> None:
    boto3.client("ssm", region_name=REGION).put_parameter(
        Name=BUCKET_PARAMETER, Value="other-missing-bucket-0002", Type="String", Overwrite=True
    )
    out = Output()
    report = run(world, aws_tree, out=out)
    assert any("head-bucket" in f for f in report.failures)
    assert "::add-mask::other-missing-bucket-0002" in out.lines
    assert not any("other-missing-bucket-0002" in f for f in report.failures)


def test_a_bucket_outside_us_east_2_fails(world: World, aws_tree: Path) -> None:
    boto3.client("s3", region_name="us-west-2").create_bucket(
        Bucket="west-bucket-0003", CreateBucketConfiguration={"LocationConstraint": "us-west-2"}
    )
    boto3.client("ssm", region_name=REGION).put_parameter(
        Name=BUCKET_PARAMETER, Value="west-bucket-0003", Type="String", Overwrite=True
    )
    report = run(world, aws_tree)
    assert any("Region is not us-east-2" in f for f in report.failures)


def test_the_bucket_is_checked_only_with_the_flag(world: World, aws_tree: Path) -> None:
    boto3.client("ssm", region_name=REGION).delete_parameter(Name=BUCKET_PARAMETER)
    assert run(world, aws_tree, bucket=False).failures == []


# -- reserved names ---------------------------------------------------------------------------


def test_an_existing_secret_blocks_the_first_deploy(world: World, aws_tree: Path) -> None:
    boto3.client("secretsmanager", region_name=REGION).create_secret(Name=DEV_SECRET, SecretString="x")
    report = run(world, aws_tree)
    assert any(f"secret {DEV_SECRET}" in f for f in report.failures)


def test_a_secret_pending_deletion_still_blocks(world: World, aws_tree: Path) -> None:
    client = boto3.client("secretsmanager", region_name=REGION)
    client.create_secret(Name=DEV_SECRET, SecretString="x")
    client.delete_secret(SecretId=DEV_SECRET, RecoveryWindowInDays=7)
    report = run(world, aws_tree)
    assert any(f"secret {DEV_SECRET}" in f for f in report.failures)


def test_an_existing_kms_alias_blocks_the_first_deploy(world: World, aws_tree: Path) -> None:
    kms = boto3.client("kms", region_name=REGION)
    key = kms.create_key()["KeyMetadata"]["KeyId"]
    kms.create_alias(AliasName=DEV_ALIAS, TargetKeyId=key)
    report = run(world, aws_tree)
    assert any(f"alias {DEV_ALIAS}" in f for f in report.failures)


def test_an_existing_contract_parameter_blocks_while_the_app_root_is_absent(world: World, aws_tree: Path) -> None:
    boto3.client("ssm", region_name=REGION).put_parameter(Name=DEV_PARAMETER, Value="x", Type="String")
    report = run(world, aws_tree)
    assert any(f"parameter {DEV_PARAMETER}" in f for f in report.failures)


def test_names_owned_by_an_existing_root_are_not_checked(world: World, aws_tree: Path) -> None:
    boto3.client("secretsmanager", region_name=REGION).create_secret(Name=DEV_SECRET, SecretString="x")
    boto3.client("ssm", region_name=REGION).put_parameter(Name=DEV_PARAMETER, Value="x", Type="String")
    world.stacks.existing = {f"stk-useast2-oecalc-ecs-{root}-dev" for root in ("foundation", "postgres", "app")}
    assert run(world, aws_tree).failures == []


@pytest.mark.parametrize(("store", "root", "refused"), [("", "foundation", True), ("dynamodb", "foundation", False)])
def test_the_secret_is_reserved_until_the_postgres_stack_exists_in_the_postgres_store(
    world: World, aws_tree: Path, store: str, root: str, refused: bool
) -> None:
    boto3.client("secretsmanager", region_name=REGION).create_secret(Name=DEV_SECRET, SecretString="x")
    world.stacks.existing = {f"stk-useast2-oecalc-ecs-{root}-dev"}
    report = run(world, aws_tree, environ=good_environ(DATA_STORE=store))
    assert any(f"secret {DEV_SECRET}" in f for f in report.failures) is refused


def test_a_stack_status_error_is_reported_with_the_code(world: World, aws_tree: Path) -> None:
    class Broken:
        def describe_stacks(self, **kwargs: Any) -> None:
            raise client_error("AccessDenied", operation="DescribeStacks")

    world.overrides["cloudformation"] = Broken()
    report = run(world, aws_tree)
    assert any("cannot check the reserved names" in f or "AccessDenied" in f for f in report.failures)


# -- history table ownership ------------------------------------------------------------------


def history_world(world: World, *, in_stack: bool, in_state: bool) -> World:
    """The history table and alias exist; the stack and the Terraform state hold them or not."""
    boto3.client("dynamodb", region_name=REGION).create_table(
        TableName=HISTORY_TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
    )
    kms = boto3.client("kms", region_name=REGION)
    kms.create_alias(AliasName=HISTORY_ALIAS, TargetKeyId=kms.create_key()["KeyMetadata"]["KeyId"])
    names = (("AWS::DynamoDB::Table", HISTORY_TABLE), ("AWS::KMS::Alias", HISTORY_ALIAS))
    if in_stack:
        world.stacks.existing = {"stk-useast2-oecalc-ecs-history-dev"}
        world.stacks.resources = [
            {"ResourceType": kind, "PhysicalResourceId": name, "ResourceStatus": "CREATE_COMPLETE"}
            for kind, name in names
        ]
    boto3.client("ssm", region_name=REGION).put_parameter(Name=STATE_PARAMETER, Value=BUCKET, Type="String")
    if in_state:
        resources = [
            {"mode": "managed", "type": kind, "instances": [{"attributes": {"name": name}}]}
            for kind, name in (("aws_dynamodb_table", HISTORY_TABLE), ("aws_kms_alias", HISTORY_ALIAS))
        ]
        boto3.client("s3", region_name=REGION).put_object(
            Bucket=BUCKET, Key=STATE_KEY, Body=json.dumps({"resources": resources})
        )
    return world


@pytest.mark.parametrize(
    ("tool", "in_stack", "in_state", "refusal"),
    [
        ("", False, True, "outside the history stack"),
        ("", True, False, None),
        ("terraform", True, True, "belongs to the CloudFormation history stack"),
        ("terraform", False, False, "the history-store state does not hold"),
        ("terraform", False, True, None),
    ],
)
def test_each_tool_refuses_a_history_table_it_does_not_own(
    world: World, aws_tree: Path, tool: str, in_stack: bool, in_state: bool, refusal: str | None
) -> None:
    owned = history_world(world, in_stack=in_stack, in_state=in_state)
    failures = run(owned, aws_tree, environ=good_environ(IAC_TOOL=tool), history_owner=True).failures
    assert (failures == []) if refusal is None else (refusal in failures[0] and "IAC_TOOL" in failures[0])


def test_a_history_stack_deleted_by_hand_needs_only_the_import(world: World, aws_tree: Path) -> None:
    owned = history_world(world, in_stack=False, in_state=False)
    failure = run(owned, aws_tree, environ=good_environ(), history_owner=True).failures[0]
    assert "history stack was deleted by hand" in failure and "only the import" in failure


def test_the_history_ownership_is_checked_only_when_asked(world: World, aws_tree: Path) -> None:
    assert run(history_world(world, in_stack=False, in_state=False), aws_tree).failures == []


def test_an_unreadable_state_fails_closed(world: World, aws_tree: Path) -> None:
    owned = history_world(world, in_stack=False, in_state=False)
    boto3.client("s3", region_name=REGION).put_object(Bucket=BUCKET, Key=STATE_KEY, Body="not json")
    report = run(owned, aws_tree, environ=good_environ(IAC_TOOL="terraform"), history_owner=True)
    assert report.failures == ["cannot read the Terraform state of the history-store unit (JSONDecodeError)"]


# -- dev NAT off time (A13) -------------------------------------------------------------------


def panama(hour: int, minute: int) -> datetime:
    """A moment given in America/Panama (UTC-5, no daylight saving)."""
    return (
        datetime(2026, 12, 14, hour + 5, minute, tzinfo=UTC)
        if hour + 5 < 24
        else datetime(2026, 12, 15, hour - 19, minute, tzinfo=UTC)
    )


@pytest.mark.parametrize("tool", ["", "terraform"])
@pytest.mark.parametrize(("hour", "minute"), [(20, 20), (20, 21), (21, 59)])
def test_dev_refuses_to_start_within_100_minutes_of_the_off_time_with_either_tool(
    world: World, aws_tree: Path, tool: str, hour: int, minute: int
) -> None:
    report = run(world, aws_tree, environ=good_environ(IAC_TOOL=tool), when=panama(hour, minute))
    assert any("100 minutes" in f and "or from 22:00" in f for f in report.failures)


@pytest.mark.parametrize(("hour", "minute"), [(20, 19), (22, 0), (23, 30), (8, 0), (12, 0)])
def test_dev_starts_outside_the_window(world: World, aws_tree: Path, hour: int, minute: int) -> None:
    assert run(world, aws_tree, when=panama(hour, minute)).failures == []


def test_a_disabled_schedule_has_no_window(world: World, aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "parameters" / "dev-us-east-2.json"
    data = json.loads(path.read_text())
    data["Parameters"]["NatScheduleEnabled"] = "false"
    path.write_text(json.dumps(data))
    assert run(world, aws_tree, when=panama(21, 30)).failures == []


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [("NatOffSchedule", "rate(1 day)", "cron"), ("NatTimeZone", "Nowhere/City", "time zone")],
)
def test_a_bad_schedule_setting_fails(world: World, aws_tree: Path, key: str, value: str, message: str) -> None:
    path = aws_tree / "cloudformation" / "parameters" / "dev-us-east-2.json"
    data = json.loads(path.read_text())
    data["Parameters"][key] = value
    path.write_text(json.dumps(data))
    assert any(message in f for f in run(world, aws_tree).failures)


# -- prod gates (A15) -------------------------------------------------------------------------


def prod_world(world: World) -> World:
    boto3.client("secretsmanager", region_name=REGION)  # prod names are free in the moto account
    return world


def test_prod_passes_with_the_records_and_before_the_waf_date(world: World, aws_tree: Path) -> None:
    report = run(prod_world(world), aws_tree, env="prod")
    assert report.failures == []
    assert "prod gates" in report.passed
    assert "NAT off time" not in report.passed


@pytest.mark.parametrize(
    ("name", "message"),
    [("PROD_FINOPS_BUDGET_RECORD", "FinOps"), ("PROD_NESTED_POLICY_REHEARSAL", "check-nested-policy")],
)
def test_prod_needs_the_finops_record_and_the_rehearsal(world: World, aws_tree: Path, name: str, message: str) -> None:
    report = run(prod_world(world), aws_tree, env="prod", environ=good_environ(**{name: ""}))
    assert any(message in f for f in report.failures)


def test_prod_after_the_waf_date_needs_a_web_acl(world: World, aws_tree: Path) -> None:
    report = run(prod_world(world), aws_tree, env="prod", when=datetime(2027, 4, 1, 12, 0, tzinfo=UTC))
    assert any("WebAclArn is empty after 2027-03-31" in f for f in report.failures)


def test_prod_on_the_waf_date_itself_still_passes(world: World, aws_tree: Path) -> None:
    assert run(prod_world(world), aws_tree, env="prod", when=datetime(2027, 3, 31, 23, 0, tzinfo=UTC)).failures == []


def test_prod_after_the_waf_date_passes_with_a_published_web_acl(world: World, aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "templates" / "stacks.json"
    data = json.loads(path.read_text())
    data["webAclArnParameter"]["prod"] = "/addons/org/waf/arn"
    path.write_text(json.dumps(data))
    arn = f"arn:aws:wafv2:{REGION}:{FAKE_ACCOUNT}:regional/webacl/fake/abc"
    boto3.client("ssm", region_name=REGION).put_parameter(Name="/addons/org/waf/arn", Value=arn, Type="String")
    out = Output()
    report = run(prod_world(world), aws_tree, env="prod", when=datetime(2027, 4, 1, tzinfo=UTC), out=out)
    assert report.failures == []
    assert f"::add-mask::{arn}" in out.lines


# -- ALB logs warnings ------------------------------------------------------------------------


def test_a_published_but_unreadable_alb_logs_parameter_warns_without_failing(world: World, aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "templates" / "stacks.json"
    data = json.loads(path.read_text())
    data["albAccessLogsBucketParameter"] = "/addons/org/alb-logs/bucket-name"
    path.write_text(json.dumps(data))
    report = run(world, aws_tree)
    assert report.failures == []
    assert any("cannot be read" in w for w in report.warnings)


def test_a_readable_alb_logs_parameter_is_masked_and_does_not_warn(world: World, aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "templates" / "stacks.json"
    data = json.loads(path.read_text())
    data["albAccessLogsBucketParameter"] = "/addons/org/alb-logs/bucket-name"
    path.write_text(json.dumps(data))
    boto3.client("ssm", region_name=REGION).put_parameter(
        Name="/addons/org/alb-logs/bucket-name", Value="logs-bucket-0009", Type="String"
    )
    out = Output()
    report = run(world, aws_tree, out=out)
    assert report.warnings == []
    assert "::add-mask::logs-bucket-0009" in out.lines


# -- main -------------------------------------------------------------------------------------


def main_run(world: World, aws_tree: Path, argv: list[str], environ: dict[str, str]) -> Callable[[], int]:
    return lambda: front_checks.main(argv, world.factory(), environ=environ, aws_root=aws_tree, clock=lambda: NOON)


def test_main_prints_ok_lines_and_warnings_and_returns_zero(
    world: World, aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main_run(world, aws_tree, ["--env", "dev", "--bucket", "--require-secrets"], good_environ())()
    captured = capsys.readouterr()
    assert code == 0
    assert "front check certificate: ok" in captured.out
    assert "::warning::the ALB access-logs SSM parameter" in captured.out
    for value in (FAKE_ACCOUNT, BUCKET, POOL, CLIENT, ROLE, CERT_ARN):
        assert all(
            value in line for line in captured.out.splitlines() if value in line and line.startswith("::add-mask::")
        )
        assert not any(value in line for line in captured.out.splitlines() if not line.startswith("::add-mask::"))


def test_main_failures_are_annotations_without_ids_and_return_one(
    world: World, aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world.acm.status = "PENDING_VALIDATION"
    code = main_run(world, aws_tree, ["--env", "dev"], good_environ(AWS_ACCOUNT_ID="999999999999"))()
    captured = capsys.readouterr()
    assert code == 1
    assert "::error::" in captured.err
    assert CERT_ARN not in captured.err + captured.out.replace(f"::add-mask::{CERT_ARN}", "")
    assert "999999999999" not in captured.err


def test_main_rejects_an_unknown_environment_with_code_two(world: World, aws_tree: Path) -> None:
    assert main_run(world, aws_tree, ["--env", "staging"], {})() == 2


def test_main_help_returns_zero(world: World, aws_tree: Path) -> None:
    assert main_run(world, aws_tree, ["--help"], {})() == 0


def test_the_terraform_path_does_not_report_the_alb_logs_as_off(world: World, aws_tree: Path) -> None:
    assert run(world, aws_tree, environ=good_environ(IAC_TOOL="terraform")).warnings == []
