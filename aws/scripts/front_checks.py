#!/usr/bin/env python3
"""Read-only front checks of the deploy workflow (design annex A3). Nothing is created or changed.

    python aws/scripts/front_checks.py --env dev|prod [--bucket] [--require-secrets] [--history-owner] [--profile P]

Always: (1) `IAC_TOOL` is unset or `cloudformation` (`terraform`: dev only,
without check 6); (2) the verified account equals `AWS_ACCOUNT_ID` when
that variable is set; (3) the baseline permissions boundary policy exists; (4) the API certificate named by
SSM exists and is ISSUED; (5) the Cognito values are present in the environment (`COGNITO_USER_POOL_ID`,
`COGNITO_APP_CLIENT_ID`: presence only, never printed); (6) the names of `mustNotExist` are free, checked only
while the root stack that creates them does not exist (secrets also with planned deletion; the application secret
belongs to the postgres root and is skipped with `DATA_STORE=dynamodb`); (7) dev: no
start within 100 minutes before the nightly NAT off time, either tool (A13); (8) prod: FinOps/budget record
(`PROD_FINOPS_BUDGET_RECORD`), nested policy rehearsal (`PROD_NESTED_POLICY_REHEARSAL`) and, after 2027-03-31,
a non-empty web ACL (A15).
`--bucket` (deploy): the SAM artifacts bucket named by SSM resolves, belongs to the verified account and lives in
us-east-2. `--require-secrets`: `ROLE_ARN` and `AWS_ACCOUNT_ID` are non-empty (S2). Warnings (ALB access logs
off, ALB-log SSM name unreadable; CloudFormation path only) never fail the run.
`--history-owner` (deploy only, never a destroy; only where the environment has a history root): the history table
and key alias, when they exist, belong to the tool of `IAC_TOOL`: held by the history stack (CloudFormation), or
by the state of the history-store unit and by no stack (Terraform). The state is never printed.
Every check runs even after a failure; exit code 0 when every check passes, 1 otherwise.

No message holds an account id, an ARN, a bucket name or a Cognito value: values are masked before use.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from botocore.exceptions import BotoCoreError, ClientError

from iac_common import (
    AWS_ROOT,
    ENVIRONMENTS,
    ClientFactory,
    ScriptError,
    aws_error,
    environment_entry,
    error_code,
    make_client_factory,
    print_line,
    read_json_object,
    read_registry,
    redact,
    require_environment,
    root_names,
    root_stack_name,
)
from mask import Masker

BUCKET_REGION = "us-east-2"
ADDONS_ACTION = "owner action: account add-ons"
BASELINE_ACTION = "owner action: account baseline"
# A run of either tool must end before the services stop at night.
NAT_GUARD_MINUTES = 100
WAF_DEADLINE = date(2027, 3, 31)
STATE_BUCKET_PARAMETER = "/addons/org/tfstate/bucket-name"
# CloudFormation resource type -> Terraform resource type of what must have one owner.
HISTORY_TYPES = {"AWS::DynamoDB::Table": "aws_dynamodb_table", "AWS::KMS::Alias": "aws_kms_alias"}
ADOPT_BY_CLOUDFORMATION = (
    "To move it to CloudFormation, with no deploy in between: destroy the rest of dev, remove the history-store "
    "resources from the Terraform state, import table, key and alias into the history stack with an import change set, "
    "detect drift, then set IAC_TOOL. If the history stack was deleted by hand and CloudFormation stays the tool, "
    "only the import change set and the drift detection are needed"
)
ADOPT_BY_TERRAFORM = (
    "To move it to Terraform: destroy the environment, delete the history stack (the resources stay), import them "
    "into the history-store unit, plan without replacement, then set IAC_TOOL"
)
COGNITO_VARIABLES = ("COGNITO_USER_POOL_ID", "COGNITO_APP_CLIENT_ID")
_CRON_TIME = re.compile(r"^cron\(\s*(\d{1,2})\s+(\d{1,2})\s")

Clock = Callable[[], datetime]


class FrontCheckError(Exception):
    """A front check failed; the message names the next step."""


@dataclass
class Report:
    """Outcome of all the checks: names of the passed ones, failure messages and warnings."""

    passed: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parameters(env: str, aws_root: Path) -> dict[str, Any]:
    entry = _entry(env, aws_root)
    path = aws_root / "cloudformation" / str(entry["parameters"])
    parameters = read_json_object(path, "parameter file").get("Parameters")
    if not isinstance(parameters, dict):
        raise FrontCheckError(f"{path.name}: no Parameters object")
    return parameters


def _entry(env: str, aws_root: Path) -> dict[str, Any]:
    try:
        return environment_entry(read_registry(aws_root), env)
    except ScriptError as exc:
        raise FrontCheckError(str(exc)) from exc


def boundary_name(env: str, aws_root: Path = AWS_ROOT) -> str:
    """Parameters.PermissionsBoundaryName of the parameter file of the environment."""
    name = _parameters(env, aws_root).get("PermissionsBoundaryName")
    if not isinstance(name, str) or not name:
        raise FrontCheckError("PermissionsBoundaryName must be a non-empty string in the parameter file")
    return name


def check_iac_tool(environ: Mapping[str, str], env: str) -> None:
    """IAC_TOOL unset (the default), `cloudformation`, or `terraform` in dev; the value is never shown."""
    tool = environ.get("IAC_TOOL", "").strip()
    if tool not in ("", "cloudformation") and (tool, env) != ("terraform", "dev"):
        raise FrontCheckError("IAC_TOOL must be cloudformation, or terraform for dev only")


def check_secrets_present(environ: Mapping[str, str]) -> None:
    """ROLE_ARN and AWS_ACCOUNT_ID are non-empty (S2); only the names are listed."""
    empty = [name for name in ("ROLE_ARN", "AWS_ACCOUNT_ID") if not environ.get(name, "").strip()]
    if empty:
        raise FrontCheckError(f"empty or missing secrets: {', '.join(empty)}; pass them by name from the caller")


def verified_account(factory: ClientFactory, masker: Masker) -> str:
    """The account of the credentials, masked at once."""
    try:
        account = str(factory("sts", BUCKET_REGION).get_caller_identity()["Account"])
    except (ClientError, BotoCoreError, KeyError) as exc:
        raise FrontCheckError(f"cannot verify the caller identity ({type(exc).__name__})") from exc
    masker.mask(account, always=True)
    return account


def check_account(account: str, environ: Mapping[str, str]) -> None:
    """The verified account equals AWS_ACCOUNT_ID when that is given."""
    expected = environ.get("AWS_ACCOUNT_ID", "").strip()
    if expected and expected != account:
        raise FrontCheckError("the credentials do not point to the account configured for this environment")


def check_boundary(factory: ClientFactory, account: str, name: str) -> None:
    """The baseline permissions boundary policy exists (ARN built from the verified account)."""
    arn = f"arn:aws:iam::{account}:policy/{name}"
    try:
        factory("iam", BUCKET_REGION).get_policy(PolicyArn=arn)
    except ClientError as exc:
        if error_code(exc) == "NoSuchEntity":
            raise FrontCheckError(
                f"{BASELINE_ACTION}: the permissions boundary policy {name} does not exist in this account"
            ) from exc
        raise FrontCheckError(f"cannot read the permissions boundary ({error_code(exc)})") from exc


def check_certificate(env: str, factory: ClientFactory, masker: Masker, aws_root: Path) -> None:
    """The certificate named by SSM exists and is ISSUED (requirement 10.3)."""
    registry = read_registry(aws_root)
    region = str(_entry(env, aws_root)["region"])
    name = (registry.get("certificateParameter") or {}).get(env)
    if not name:
        raise FrontCheckError(f"certificateParameter of {env} is missing in the stack registry")
    action = f"owner action: apply shared-resources for {env}"
    try:
        arn = str(factory("ssm", region).get_parameter(Name=name)["Parameter"]["Value"]).strip()
    except ClientError as exc:
        if error_code(exc) == "ParameterNotFound":
            raise FrontCheckError(f"{action}: the certificate parameter {name} does not exist") from exc
        raise FrontCheckError(f"cannot read the certificate parameter ({error_code(exc)})") from exc
    except (BotoCoreError, KeyError) as exc:
        raise FrontCheckError(f"cannot read the certificate parameter ({type(exc).__name__})") from exc
    masker.mask(arn, always=True)
    try:
        status = factory("acm", region).describe_certificate(CertificateArn=arn)["Certificate"]["Status"]
    except (ClientError, BotoCoreError, KeyError) as exc:
        label = aws_error(exc) if isinstance(exc, ClientError | BotoCoreError) else "KeyError"
        raise FrontCheckError(f"cannot read the certificate ({label})") from exc
    if status != "ISSUED":
        raise FrontCheckError(f"{action}: the certificate is not ISSUED (status {status})")


def check_cognito(environ: Mapping[str, str], masker: Masker) -> None:
    """Both Cognito values are present; values are masked and never printed (S6)."""
    values = {name: environ.get(name, "").strip() for name in COGNITO_VARIABLES}
    masker.mask_many(values.values(), always=True)
    empty = [name for name, value in values.items() if not value]
    if empty:
        raise FrontCheckError(f"empty or missing variables: {', '.join(empty)}")


def _bucket_problem(factory: ClientFactory, account: str, bucket: str) -> str | None:
    s3 = factory("s3", BUCKET_REGION)
    try:
        s3.head_bucket(Bucket=bucket, ExpectedBucketOwner=account)
    except (ClientError, BotoCoreError) as exc:
        return f"head-bucket with the expected owner failed ({aws_error(exc)})"
    try:
        location = s3.get_bucket_location(Bucket=bucket).get("LocationConstraint")
    except (ClientError, BotoCoreError) as exc:
        return f"cannot read the bucket Region ({aws_error(exc)})"
    if location != BUCKET_REGION:
        return f"the bucket Region is not {BUCKET_REGION}"
    return None


def check_artifacts_bucket(factory: ClientFactory, account: str, parameter: str, masker: Masker) -> None:
    """The SAM artifacts bucket of the account (the name is masked and never printed)."""
    try:
        bucket = str(factory("ssm", BUCKET_REGION).get_parameter(Name=parameter)["Parameter"]["Value"]).strip()
    except (ClientError, BotoCoreError, KeyError) as exc:
        label = aws_error(exc) if isinstance(exc, ClientError | BotoCoreError) else "KeyError"
        raise FrontCheckError(f"{ADDONS_ACTION}: SSM parameter {parameter} cannot be read ({label})") from exc
    if not bucket:
        raise FrontCheckError(f"{ADDONS_ACTION}: SSM parameter {parameter} is empty")
    masker.mask(bucket, always=True)
    problem = _bucket_problem(factory, account, bucket)
    if problem:
        raise FrontCheckError(f"{ADDONS_ACTION}: {problem}")


def alb_logs_warnings(env: str, factory: ClientFactory, masker: Masker, aws_root: Path) -> list[str]:
    """Warnings (never failures) while the account baseline publishes no ALB access-logs bucket."""
    registry = read_registry(aws_root)
    name = registry.get("albAccessLogsBucketParameter")
    if not name:
        return ["ALB access logs are off: the account baseline publishes no log bucket yet (deviation ALB-LOGS-OFF)"]
    try:
        value = str(
            factory("ssm", str(_entry(env, aws_root)["region"])).get_parameter(Name=str(name))["Parameter"]["Value"]
        )
    except ClientError, BotoCoreError, KeyError:
        return [f"the ALB access-logs SSM parameter {name} cannot be read: logs will not be delivered"]
    masker.mask(value, always=True)
    return []


def _stack_exists(cfn: Any, name: str) -> bool:
    try:
        cfn.describe_stacks(StackName=name)
    except ClientError as exc:
        if error_code(exc) == "ValidationError" and "does not exist" in str(exc):
            return False
        raise FrontCheckError(f"cannot read the stack status ({error_code(exc)})") from exc
    return True


def _secret_names(secrets: Any, name: str) -> bool:
    """True when a secret of exactly this name exists, a secret pending deletion included."""
    token: str | None = None
    while True:
        arguments: dict[str, Any] = {"IncludePlannedDeletion": True, "Filters": [{"Key": "name", "Values": [name]}]}
        if token:
            arguments["NextToken"] = token
        page = secrets.list_secrets(**arguments)
        if any(item.get("Name") == name for item in page.get("SecretList", [])):
            return True
        token = page.get("NextToken")
        if not token:
            return False


def _alias_exists(kms: Any, alias: str) -> bool:
    token: str | None = None
    while True:
        page = kms.list_aliases(**({"Marker": token} if token else {}))
        if any(item.get("AliasName") == alias for item in page.get("Aliases", [])):
            return True
        if not page.get("Truncated"):
            return False
        token = page.get("NextMarker")


def check_names_free(env: str, factory: ClientFactory, aws_root: Path, *, postgres: bool = True) -> None:
    """The mustNotExist names are absent; a root that exists already owns its names, so it is skipped."""
    registry = read_registry(aws_root)
    entry = _entry(env, aws_root)
    region = str(entry["region"])
    names = (registry.get("mustNotExist") or {}).get(env) or {}
    cfn = factory("cloudformation", region)
    found: list[str] = []
    try:
        if postgres and not _stack_exists(cfn, root_stack_name(entry, "postgres")):
            secrets = factory("secretsmanager", region)
            found += [f"secret {n}" for n in names.get("secrets", []) if _secret_names(secrets, n)]
        if not _stack_exists(cfn, root_stack_name(entry, "foundation")):
            kms = factory("kms", region)
            found += [f"alias {n}" for n in names.get("kmsAliases", []) if _alias_exists(kms, n)]
        if not _stack_exists(cfn, root_stack_name(entry, "app")):
            ssm = factory("ssm", region)
            for name in names.get("ssmParameters", []):
                try:
                    ssm.get_parameter(Name=name)
                except ClientError as exc:
                    if error_code(exc) != "ParameterNotFound":
                        raise
                else:
                    found.append(f"parameter {name}")
    except ClientError as exc:
        raise FrontCheckError(f"cannot check the reserved names ({error_code(exc)})") from exc
    except (BotoCoreError, ScriptError) as exc:
        raise FrontCheckError(f"cannot check the reserved names ({type(exc).__name__})") from exc
    if found:
        raise FrontCheckError(
            f"names already exist, stop: {', '.join(found)}. Remove them (or wait for the deletion window) "
            "before the first deploy of this environment; nothing was changed"
        )


def _existing_history(factory: ClientFactory, region: str) -> set[tuple[str, str]]:
    """(CloudFormation type, name) of the history table and key alias that exist in the account."""
    suffix = f"{region.replace('-', '')}-oecalc-ecs-history-dev"
    table, alias = f"tb-{suffix}", f"alias/kms-{suffix}"
    found: set[tuple[str, str]] = set()
    try:
        factory("dynamodb", region).describe_table(TableName=table)
        found.add(("AWS::DynamoDB::Table", table))
    except ClientError as exc:
        if error_code(exc) != "ResourceNotFoundException":
            raise
    if _alias_exists(factory("kms", region), alias):
        found.add(("AWS::KMS::Alias", alias))
    return found


def _held_by_stack(cfn: Any, stack: str) -> set[tuple[str, str]]:
    if not _stack_exists(cfn, stack):
        return set()
    return {
        (item["ResourceType"], item.get("PhysicalResourceId", ""))
        for item in cfn.describe_stack_resources(StackName=stack)["StackResources"]
        if item.get("ResourceStatus") not in ("DELETE_COMPLETE", "DELETE_SKIPPED")
    }


def _held_by_state(factory: ClientFactory, region: str, key: str, account: str, masker: Masker) -> set[tuple[str, str]]:
    """What the Terraform state object holds; no object holds nothing, any other problem fails."""
    types = {terraform: cloudformation for cloudformation, terraform in HISTORY_TYPES.items()}
    try:
        bucket = str(factory("ssm", region).get_parameter(Name=STATE_BUCKET_PARAMETER)["Parameter"]["Value"]).strip()
        masker.mask(bucket, always=True)
        body = factory("s3", region).get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=account)["Body"].read()
        return {
            (types[resource["type"]], instance["attributes"]["name"])
            for resource in json.loads(body)["resources"]
            if resource["mode"] == "managed" and resource["type"] in types
            for instance in resource["instances"]
        }
    except ClientError as exc:
        if error_code(exc) == "NoSuchKey":
            return set()
        problem = error_code(exc)
    except (BotoCoreError, ValueError, KeyError, TypeError) as exc:
        problem = type(exc).__name__
    raise FrontCheckError(f"cannot read the Terraform state of the history-store unit ({problem})")


def check_history_owner(
    env: str, factory: ClientFactory, account: str, environ: Mapping[str, str], masker: Masker, aws_root: Path
) -> None:
    """The existing history table and alias belong to the tool that is about to deploy."""
    entry = _entry(env, aws_root)
    if "history" not in root_names(entry):
        return
    region = str(entry["region"])
    stack = root_stack_name(entry, "history")
    existing = _existing_history(factory, region)
    if not existing:
        return
    held = _held_by_stack(factory("cloudformation", region), stack)

    def refuse(items: set[tuple[str, str]], reason: str, steps: str) -> None:
        if items:
            names = ", ".join(sorted(name for _, name in items))
            raise FrontCheckError(f"history ownership: {names} {reason}; nothing was changed. {steps}")

    if environ.get("IAC_TOOL", "").strip() != "terraform":
        refuse(existing - held, f"exists outside the history stack {stack}", ADOPT_BY_CLOUDFORMATION)
        return
    refuse(existing & held, f"belongs to the CloudFormation history stack {stack}", ADOPT_BY_TERRAFORM)
    repository = read_registry(aws_root)["repository"]
    key = f"{repository}/{env}/history-store/terraform.tfstate"
    refuse(
        existing - _held_by_state(factory, region, key, account, masker),
        "exists but the history-store state does not hold it",
        f"Import it into the history-store unit, or: {ADOPT_BY_CLOUDFORMATION}",
    )


def check_nat_off_time(env: str, aws_root: Path, clock: Clock) -> None:
    """Dev only: refuse to start within NAT_GUARD_MINUTES before the nightly NAT off time (A13)."""
    if env != "dev":
        return
    parameters = _parameters(env, aws_root)
    if str(parameters.get("NatScheduleEnabled", "")).lower() != "true":
        return
    match = _CRON_TIME.match(str(parameters.get("NatOffSchedule", "")))
    if not match:
        raise FrontCheckError("NatOffSchedule is not a cron expression with a fixed minute and hour")
    try:
        now = clock().astimezone(ZoneInfo(str(parameters.get("NatTimeZone", ""))))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise FrontCheckError("NatTimeZone is not a known time zone") from exc
    off = now.replace(hour=int(match.group(2)), minute=int(match.group(1)), second=0, microsecond=0)
    if off - timedelta(minutes=NAT_GUARD_MINUTES) <= now < off:
        raise FrontCheckError(
            f"the deploy would run into the nightly NAT shutdown ({off:%H:%M} {parameters['NatTimeZone']}): "
            f"start it more than {NAT_GUARD_MINUTES} minutes before, or from {off:%H:%M}"
        )


def check_prod_gates(
    factory: ClientFactory, environ: Mapping[str, str], aws_root: Path, clock: Clock, masker: Masker
) -> None:
    """Prod only (A15): FinOps/budget record, nested policy rehearsal, web ACL after the deviation date."""
    problems: list[str] = []
    if not environ.get("PROD_FINOPS_BUDGET_RECORD", "").strip():
        problems.append("PROD_FINOPS_BUDGET_RECORD is empty: record the FinOps estimate and the owner budget decision")
    if not environ.get("PROD_NESTED_POLICY_REHEARSAL", "").strip():
        problems.append("PROD_NESTED_POLICY_REHEARSAL is empty: run check-nested-policy in dev first")
    if clock().astimezone(UTC).date() > WAF_DEADLINE and not _web_acl_value(factory, aws_root, masker):
        problems.append(f"WebAclArn is empty after {WAF_DEADLINE}: the deviation ALB-WAF-PROD has expired")
    if problems:
        raise FrontCheckError("; ".join(problems))


def _web_acl_value(factory: ClientFactory, aws_root: Path, masker: Masker) -> str:
    name = (read_registry(aws_root).get("webAclArnParameter") or {}).get("prod") or ""
    if not name:
        return ""
    try:
        value = str(
            factory("ssm", str(_entry("prod", aws_root)["region"])).get_parameter(Name=name)["Parameter"]["Value"]
        )
    except ClientError as exc:
        if error_code(exc) == "ParameterNotFound":
            return ""
        raise FrontCheckError(f"cannot read WebAclArn ({error_code(exc)})") from exc
    masker.mask(value, always=True)
    return value.strip()


def _now() -> datetime:
    return datetime.now(UTC)


def run_checks(
    env: str,
    factory: ClientFactory,
    *,
    environ: Mapping[str, str],
    masker: Masker,
    bucket: bool = False,
    require_secrets: bool = False,
    history_owner: bool = False,
    aws_root: Path = AWS_ROOT,
    clock: Clock = _now,
) -> Report:
    """Run every check; each one runs even after a failure."""
    report = Report()

    def attempt(label: str, check: Callable[[], object]) -> None:
        try:
            check()
        except (FrontCheckError, ScriptError) as exc:
            report.failures.append(str(exc))
        except (ClientError, BotoCoreError) as exc:
            report.failures.append(f"{label}: AWS call failed ({aws_error(exc)})")
        else:
            report.passed.append(label)

    masker.mask_many(
        (environ.get(name, "") for name in ("ROLE_ARN", "AWS_ACCOUNT_ID", *COGNITO_VARIABLES)), always=True
    )
    attempt("IAC_TOOL", lambda: check_iac_tool(environ, env))
    if require_secrets:
        attempt("secrets present", lambda: check_secrets_present(environ))
    attempt("cognito values", lambda: check_cognito(environ, masker))
    if env == "dev":
        attempt("NAT off time", lambda: check_nat_off_time(env, aws_root, clock))
    try:
        account = verified_account(factory, masker)
        boundary = boundary_name(env, aws_root)
    except (FrontCheckError, ScriptError) as exc:
        report.failures.append(str(exc))
        return report
    attempt("account", lambda: check_account(account, environ))
    attempt("permissions boundary", lambda: check_boundary(factory, account, boundary))
    attempt("certificate", lambda: check_certificate(env, factory, masker, aws_root))
    # Terraform owns these names through its state and has no root stacks to tell a first deploy from a later one.
    if environ.get("IAC_TOOL", "").strip() != "terraform":
        postgres = environ.get("DATA_STORE", "").strip() != "dynamodb"
        attempt("reserved names", lambda: check_names_free(env, factory, aws_root, postgres=postgres))
    if history_owner:
        attempt("history owner", lambda: check_history_owner(env, factory, account, environ, masker, aws_root))
    if bucket:
        parameter = str(read_registry(aws_root)["artifactsBucketParameter"])
        attempt("artifacts bucket", lambda: check_artifacts_bucket(factory, account, parameter, masker))
    if env == "prod":
        attempt("prod gates", lambda: check_prod_gates(factory, environ, aws_root, clock, masker))
    # The Terraform path turns the access logs on in its edge unit, from the SSM name of the account add-ons.
    if environ.get("IAC_TOOL", "").strip() != "terraform":
        report.warnings.extend(alb_logs_warnings(env, factory, masker, aws_root))
    return report


def main(
    argv: Sequence[str] | None = None,
    factory: ClientFactory | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    aws_root: Path = AWS_ROOT,
    clock: Clock = _now,
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--env", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--bucket", action="store_true", help="also check the SAM artifacts bucket")
    parser.add_argument("--require-secrets", action="store_true", help="ROLE_ARN and AWS_ACCOUNT_ID must be set")
    parser.add_argument("--history-owner", action="store_true", help="deploy only: one owner of the history table")
    parser.add_argument("--profile")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    variables = os.environ if environ is None else environ
    masker = Masker(print_line)
    try:
        require_environment(args.env)
        report = run_checks(
            args.env,
            factory or make_client_factory(args.profile),
            environ=variables,
            masker=masker,
            bucket=args.bucket,
            require_secrets=args.require_secrets,
            history_owner=args.history_owner,
            aws_root=aws_root,
            clock=clock,
        )
    except (ScriptError, KeyError) as exc:
        print(f"::error::{redact(masker.scrub(str(exc)))}", file=sys.stderr)
        return 1
    for label in report.passed:
        print(f"front check {label}: ok")
    for message in report.warnings:
        print(f"::warning::{redact(masker.scrub(message))}")
    for message in report.failures:
        print(f"::error::{redact(masker.scrub(message))}", file=sys.stderr)
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
