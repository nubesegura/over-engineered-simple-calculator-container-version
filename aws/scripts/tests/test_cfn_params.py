"""Parameters per root: each root gets only the keys it declares, run-time values are masked first."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import cfn_params
from fakes import FakeFactory, FakeSsm, Output
from iac_common import ScriptError
from mask import Masker
from support import FAKE_ACCOUNT, add_store_roots, fake_outputs

COGNITO_POOL = "us-east-2_FakePool1"
COGNITO_CLIENT = "fakeclientid0123456789abcd"
EMAIL = "owner-fake@example.org"
WEB_ACL = f"arn:aws:wafv2:us-east-2:{FAKE_ACCOUNT}:regional/webacl/fake/abc"
MIGRATION = "migrate-0123456789abcdef"


def env_vars(**overrides: str) -> dict[str, str]:
    values = {
        "AWS_REGION": "us-east-2",
        "SUPPORT_EMAIL": EMAIL,
        "COGNITO_USER_POOL_ID": COGNITO_POOL,
        "COGNITO_APP_CLIENT_ID": COGNITO_CLIENT,
    }
    values.update(overrides)
    return values


def assemble(
    aws_tree: Path,
    root: str,
    *,
    env: str = "dev",
    environ: dict[str, str] | None = None,
    out: Output | None = None,
    ssm: FakeSsm | None = None,
    outputs: dict[str, str] | None = None,
    image_tag: str = "0123abc",
) -> cfn_params.Assembly:
    return cfn_params.assemble(
        env,
        root,
        environ=env_vars() if environ is None else environ,
        factory=FakeFactory(ssm=ssm or FakeSsm()),
        masker=Masker(out or Output()),
        image_tag=image_tag,
        migration_tag=MIGRATION,
        outputs=fake_outputs() if outputs is None and root != "foundation" else outputs,
        aws_root=aws_tree,
    )


def declared(aws_tree: Path, root: str) -> set[str]:
    template = {"foundation": "root-foundation.yaml", "app": "root-app.yaml"}[root]
    return set(cfn_params.declared_parameters(aws_tree / "cloudformation" / "templates" / template))


@pytest.mark.parametrize("root", ["foundation", "app"])
@pytest.mark.parametrize("env", ["dev", "prod"])
def test_each_root_receives_only_declared_keys_and_every_required_one(aws_tree: Path, root: str, env: str) -> None:
    result = assemble(aws_tree, root, env=env)
    names = declared(aws_tree, root)
    assert set(result.parameters) <= names
    template = aws_tree / "cloudformation" / "templates" / f"root-{root}.yaml"
    required = {name for name, has_default in cfn_params.declared_parameters(template).items() if not has_default}
    assert required <= set(result.parameters)


def test_the_foundation_gets_its_runtime_values_and_none_of_the_app_ones(aws_tree: Path) -> None:
    result = assemble(aws_tree, "foundation")
    assert result.parameters["AlertEmail"] == EMAIL
    assert assemble(aws_tree, "postgres").parameters["MigrationImageTag"] == MIGRATION
    for name in ("ImageTag", "CognitoUserPoolId", "WebOrigin", "WebAclArn"):
        assert name not in result.parameters
    assert result.parameters["EnvironmentType"] == "dev"


def test_the_app_gets_outputs_runtime_values_and_the_certificate_ssm_name(aws_tree: Path) -> None:
    result = assemble(aws_tree, "app")
    assert result.parameters["ImageTag"] == "0123abc"
    assert result.parameters["CognitoUserPoolId"] == COGNITO_POOL
    assert result.parameters["CognitoAppClientId"] == COGNITO_CLIENT
    assert result.parameters["VpcId"] == fake_outputs()["VpcId"]
    assert result.parameters["ApiCertificateArn"] == "/oecalc/dev/api-certificate-arn"
    assert result.parameters["WebAclArn"] == ""
    assert result.parameters["AlbAccessLogsBucketSsmName"] == "/addons/org/elb-logs/bucket-name"
    for name in ("MigrateTaskDefinitionArn", "NatSchedulerFunctionName", "DefaultSecurityGroupId", "NatOnSchedule"):
        assert name not in result.parameters
    assert "ALB access logs off" not in " ".join(result.summary)


def test_the_tags_come_from_the_parameter_file(aws_tree: Path) -> None:
    result = assemble(aws_tree, "foundation")
    assert result.tags["env-type"] == "dev"
    assert result.tags["repo-name"] == result.parameters["TagRepoName"]


def test_run_time_values_are_masked_before_anything_else_and_before_a_refusal(aws_tree: Path) -> None:
    out = Output()
    with pytest.raises(ScriptError, match="COGNITO_APP_CLIENT_ID"):
        assemble(aws_tree, "app", environ=env_vars(COGNITO_APP_CLIENT_ID=""), out=out)
    assert f"::add-mask::{COGNITO_POOL}" in out.lines
    assert f"::add-mask::{EMAIL}" in out.lines
    assert out.lines[0].startswith("::add-mask::")


def test_a_missing_value_names_the_variable_and_never_a_value(aws_tree: Path) -> None:
    with pytest.raises(ScriptError) as raised:
        assemble(aws_tree, "app", environ=env_vars(COGNITO_USER_POOL_ID=" "))
    assert "COGNITO_USER_POOL_ID" in str(raised.value)
    assert COGNITO_CLIENT not in str(raised.value)


def test_the_app_needs_the_foundation_outputs(aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="foundation outputs"):
        assemble(aws_tree, "app", outputs={})


def test_the_outputs_handed_to_the_app_are_masked(aws_tree: Path) -> None:
    out = Output()
    assemble(aws_tree, "app", out=out)
    assert f"::add-mask::{fake_outputs()['VpcId']}" in out.lines
    assert f"::add-mask::{fake_outputs()['KmsKeyArn']}" in out.lines


@pytest.mark.parametrize("tag", ["", "has space", "a/b"])
def test_a_bad_image_tag_is_refused(aws_tree: Path, tag: str) -> None:
    with pytest.raises(ScriptError, match="IMAGE_TAG"):
        assemble(aws_tree, "app", image_tag=tag)


def test_a_bad_migration_tag_is_refused(aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="migration image tag"):
        cfn_params.assemble(
            "dev",
            "postgres",
            environ=env_vars(),
            factory=FakeFactory(),
            masker=Masker(Output()),
            migration_tag="latest",
            aws_root=aws_tree,
        )


def test_an_empty_support_email_is_allowed_in_dev_with_a_summary_line(aws_tree: Path) -> None:
    result = assemble(aws_tree, "foundation", environ=env_vars(SUPPORT_EMAIL=""))
    assert result.parameters["AlertEmail"] == ""
    assert cfn_params.NO_ALERTS_SUMMARY in result.summary


def test_an_empty_support_email_is_refused_in_prod(aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="SUPPORT_EMAIL is empty") as caught:
        assemble(aws_tree, "foundation", env="prod", environ=env_vars(SUPPORT_EMAIL="  "))
    assert EMAIL not in str(caught.value)


def test_a_support_email_is_accepted_in_prod(aws_tree: Path) -> None:
    result = assemble(aws_tree, "foundation", env="prod")
    assert result.parameters["AlertEmail"] == EMAIL
    assert cfn_params.NO_ALERTS_SUMMARY not in result.summary


def test_the_example_alert_address_is_refused(aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="example"):
        assemble(aws_tree, "foundation", environ=env_vars(SUPPORT_EMAIL="Alerts-Dev@Example.com"))


def test_an_unknown_root_is_refused(aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="unknown root"):
        assemble(aws_tree, "edge")


@pytest.mark.parametrize("region", ["", "us-west-2"])
def test_a_region_that_differs_from_samconfig_is_refused(aws_tree: Path, region: str) -> None:
    with pytest.raises(ScriptError, match="region|AWS_REGION"):
        assemble(aws_tree, "foundation", environ=env_vars(AWS_REGION=region))


def test_tags_must_be_complete_and_match_the_environment(aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "parameters" / "dev-us-east-2.json"
    data = json.loads(path.read_text())
    data["Tags"]["env-type"] = "prod"
    path.write_text(json.dumps(data))
    with pytest.raises(ScriptError, match="env-type"):
        assemble(aws_tree, "foundation")
    del data["Tags"]["app-name"]
    path.write_text(json.dumps(data))
    with pytest.raises(ScriptError, match="missing tags: app-name"):
        assemble(aws_tree, "foundation")


def test_a_declared_parameter_without_a_value_is_refused(aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "parameters" / "dev-us-east-2.json"
    data = json.loads(path.read_text())
    del data["Parameters"]["VpcCidr"]
    path.write_text(json.dumps(data))
    with pytest.raises(ScriptError, match="VpcCidr"):
        assemble(aws_tree, "foundation")


def test_a_store_root_takes_declared_outputs_and_only_where_the_environment_has_it(aws_tree: Path) -> None:
    add_store_roots(aws_tree)
    result = assemble(aws_tree, "postgres", outputs=fake_outputs())
    assert result.parameters == {"VpcId": fake_outputs()["VpcId"]}
    with pytest.raises(ScriptError, match="unknown root 'history'"):
        assemble(aws_tree, "history", env="prod")


def app_with_store_parameters(aws_tree: Path) -> None:
    """Point the app root at a template that declares only the parameters that depend on the data store."""
    templates = aws_tree / "cloudformation" / "templates"
    names = ("DataStore", "DbPort", "AppSecretArn", "RedisPort", "HistoryTableName", "HistoryTableArn")
    body = "".join(f"  {name}:\n    Type: String\n    Default: ''\n" for name in names)
    (templates / "root-store-app.yaml").write_text("Parameters:\n" + body, encoding="utf-8")
    registry = json.loads((templates / "stacks.json").read_text(encoding="utf-8"))
    registry["roots"]["app"]["template"] = "templates/root-store-app.yaml"
    (templates / "stacks.json").write_text(json.dumps(registry), encoding="utf-8")


@pytest.mark.parametrize(
    ("store", "filled"),
    [("", {"DbPort", "AppSecretArn", "RedisPort"}), ("dynamodb", {"HistoryTableArn"})],
)
def test_the_app_receives_the_values_of_its_store_only(aws_tree: Path, store: str, filled: set[str]) -> None:
    app_with_store_parameters(aws_tree)
    names = ["DbPort", "AppSecretArn", "RedisPort", "HistoryTableName", "HistoryTableArn"]
    result = assemble(aws_tree, "app", environ=env_vars(DATA_STORE=store), outputs=fake_outputs(names))
    values = dict(result.parameters)
    assert values.pop("DataStore") == (store or "postgres")
    assert {name for name, value in values.items() if value} == filled | {"HistoryTableName"}


@pytest.mark.parametrize(("env", "store"), [("prod", "dynamodb"), ("dev", "mysql")])
def test_a_data_store_the_environment_does_not_accept_is_refused(env: str, store: str) -> None:
    with pytest.raises(ScriptError, match="DATA_STORE"):
        cfn_params.data_store({"DATA_STORE": store}, env)


def set_prod_web_acl_name(aws_tree: Path, name: str) -> None:
    path = aws_tree / "cloudformation" / "templates" / "stacks.json"
    data = json.loads(path.read_text())
    data["webAclArnParameter"]["prod"] = name
    path.write_text(json.dumps(data))


def test_prod_without_a_web_acl_says_so(aws_tree: Path) -> None:
    result = assemble(aws_tree, "app", env="prod")
    assert result.parameters["WebAclArn"] == ""
    assert cfn_params.NO_WAF_SUMMARY in result.summary


def test_prod_reads_and_masks_the_web_acl_arn(aws_tree: Path) -> None:
    set_prod_web_acl_name(aws_tree, "/addons/org/waf/arn")
    out = Output()
    result = assemble(aws_tree, "app", env="prod", ssm=FakeSsm({"/addons/org/waf/arn": WEB_ACL}), out=out)
    assert result.parameters["WebAclArn"] == WEB_ACL
    assert out.lines.count(f"::add-mask::{WEB_ACL}") == 1


def test_prod_with_an_unpublished_web_acl_parameter_has_none(aws_tree: Path) -> None:
    set_prod_web_acl_name(aws_tree, "/addons/org/waf/arn")
    result = assemble(aws_tree, "app", env="prod", ssm=FakeSsm())
    assert result.parameters["WebAclArn"] == ""
    assert cfn_params.NO_WAF_SUMMARY in result.summary


def test_a_web_acl_that_is_not_regional_is_refused(aws_tree: Path) -> None:
    set_prod_web_acl_name(aws_tree, "/addons/org/waf/arn")
    with pytest.raises(ScriptError, match="not a regional web ACL"):
        assemble(aws_tree, "app", env="prod", ssm=FakeSsm({"/addons/org/waf/arn": "arn:aws:wafv2:global"}))


def test_an_ssm_error_for_the_web_acl_carries_the_code_only(aws_tree: Path) -> None:
    set_prod_web_acl_name(aws_tree, "/addons/org/waf/arn")
    with pytest.raises(ScriptError, match="AccessDenied"):
        assemble(aws_tree, "app", env="prod", ssm=FakeSsm(errors={"/addons/org/waf/arn": "AccessDenied"}))


def test_the_alb_logs_ssm_name_is_passed_when_the_registry_has_it(aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "templates" / "stacks.json"
    data = json.loads(path.read_text())
    data["albAccessLogsBucketParameter"] = "/addons/org/alb-logs/bucket-name"
    path.write_text(json.dumps(data))
    result = assemble(aws_tree, "app")
    assert result.parameters["AlbAccessLogsBucketSsmName"] == "/addons/org/alb-logs/bucket-name"
    assert not any("ALB access logs" in line for line in result.summary)
