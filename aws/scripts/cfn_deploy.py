#!/usr/bin/env python3
"""Two-root deploy of one environment through reviewed change sets (design annex A3).

`deploy --env <env>` runs, in this order (mode `deploy`):

1. parameters of the foundation root (`cfn_params`) and packaging (`cfn_package`);
2. foundation change set (`IncludeNestedStacks`), integrity check of the nested templates, change set guard
   (`cfn_guard`) and execution; an empty change set is skipped (requirement 7.5);
3. lock of the default security group of the VPC (deviation VPC-DEFAULT-SG-PIPELINE);
4. read of the foundation outputs, masked before any other use (S1);
5. NAT on (the scheduler function is invoked) and wait for the gateway and the private route;
6. push of the images (`images.push`: commit SHA tag; migration tag = content hash, skipped when present);
7. migration task: only the exit code and the stop reason are printed; a non-zero exit stops the deploy;
8. app change set with the outputs as typed parameters (always created: an unchanged app yields an empty change
   set, a changed output or image tag yields changes), guard, execution;
9. prod only: termination protection and the stack policies of both roots and of the nested stacks listed in
   `prodStackPolicies` (EdgeStack of the app root included), each read back.

`--review-only` and `--evidence` (dev only) stop after the change sets: each one is created, checked and deleted,
nothing is executed, no NAT, image or migration step runs. If the foundation stack does not exist yet the app
change set cannot be built, and the run says so. `--evidence` adds one count line per root (no identifiers).

`check-nested-policy --env dev` sets the prod stack policies on the dev nested stacks, reads them back and
restores allow-all, so dev stays destroyable.

Nothing prints an identifier: summaries list the action, logical id, type and replacement of each change;
values that hold an id are masked before any line can show them; nothing is written to `GITHUB_OUTPUT`.

Exit codes: 0 done; 1 refused or failed (the message names the cause, never a value).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from botocore.exceptions import BotoCoreError, ClientError

import cfn_guard
import cfn_package
import images
from cfn_params import Assembly, assemble
from iac_common import (
    AWS_ROOT,
    ROOTS,
    ClientFactory,
    Emit,
    Runner,
    ScriptError,
    Sleep,
    append_lines,
    aws_error,
    default_runner,
    environment_entry,
    error_code,
    make_client_factory,
    print_line,
    read_json_object,
    read_registry,
    redact,
    require_environment,
    root_stack_name,
)
from mask import Masker

CAPABILITIES = ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM", "CAPABILITY_AUTO_EXPAND"]
OK_TO_DEPLOY = frozenset({"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE", "IMPORT_COMPLETE"})
EMPTY_CHANGE_SET_REASONS = ("didn't contain changes", "No updates are to be performed")
MODES = ("deploy", "review-only", "evidence")
POLL_SECONDS = 15
MAX_POLLS = 240  # 60 minutes
REASON_LIMIT = 300
NAT_POLL_SECONDS = 10
NAT_MAX_POLLS = 60
TASK_POLL_SECONDS = 10
TASK_MAX_POLLS = 120  # 20 minutes, the timeout of the migration step
STOP_REASON_LIMIT = 200
ROOT_POLICY_KEY = "root"
STACK_TYPE = "AWS::CloudFormation::Stack"
ALLOW_ALL_POLICY = json.dumps(
    {"Statement": [{"Effect": "Allow", "Action": "Update:*", "Principal": "*", "Resource": "*"}]}
)
FOUNDATION_ONLY_OUTPUTS = ("MigrateTaskDefinitionArn", "NatSchedulerFunctionName", "DefaultSecurityGroupId")

Packager = Callable[..., cfn_package.PackageResult]
Verifier = Callable[..., None]


class ChangeSetGuard(Protocol):
    """Refuses a root change set that holds a forbidden change, nested stacks included.

    An implementation deletes the change set before it raises `ScriptError` that names the logical ids.
    """

    def __call__(self, cfn: Any, *, stack_name: str, change_set_name: str) -> None: ...


class GuardRefusalError(ScriptError):
    """The real guard refused; it has already deleted the change set (and the empty root)."""


@dataclass
class DeployResult:
    """What the workflow summary needs: lines without identifiers and what ran."""

    summary: list[str] = field(default_factory=list)
    executed: dict[str, bool] = field(default_factory=dict)
    stopped_after: str = ""


@dataclass(frozen=True)
class _Root:
    """One root stack of one environment."""

    env: str
    kind: str
    stack_name: str
    region: str


def _root(registry: Mapping[str, Any], env: str, kind: str) -> _Root:
    entry = environment_entry(registry, env)
    return _Root(env, kind, root_stack_name(entry, kind), str(entry["region"]))


# --------------------------------------------------------------------------------------------------
# Stack status and change sets
# --------------------------------------------------------------------------------------------------


def stack_status(cfn: Any, name: str) -> str | None:
    """The status of a stack, or None when it does not exist."""
    try:
        return str(cfn.describe_stacks(StackName=name)["Stacks"][0]["StackStatus"])
    except ClientError as exc:
        if error_code(exc) == "ValidationError" and "does not exist" in str(exc):
            return None
        raise ScriptError(f"cannot read the stack status: {aws_error(exc)}") from exc
    except BotoCoreError as exc:
        raise ScriptError(f"cannot read the stack status: {aws_error(exc)}") from exc


def wait_stack(cfn: Any, name: str, sleep: Sleep, accepted: frozenset[str]) -> str | None:
    """Poll until the stack leaves *_IN_PROGRESS; return the status, or None when it is gone."""
    for _ in range(MAX_POLLS):
        status = stack_status(cfn, name)
        if status is None or not status.endswith("_IN_PROGRESS"):
            if status is not None and status not in accepted:
                raise ScriptError(f"the stack ended in {status}")
            return status
        sleep(POLL_SECONDS)
    raise ScriptError("timed out waiting for the stack")


def _change_set_name(environ: Mapping[str, str], kind: str) -> str:
    run_id = environ.get("GITHUB_RUN_ID", "").strip() or f"local-{uuid.uuid4().hex[:8]}"
    attempt = environ.get("GITHUB_RUN_ATTEMPT", "").strip() or "1"
    return re.sub(r"[^A-Za-z0-9-]", "-", f"deploy-{kind}-{run_id}-{attempt}")[:128]


def _prepare_stack(cfn: Any, root: _Root, sleep: Sleep, emit: Emit, review: bool) -> str:
    """The change set type for the current status; dev recovers a failed first create (never in a review)."""
    status = stack_status(cfn, root.stack_name)
    if status is None or status == "REVIEW_IN_PROGRESS":
        return "CREATE"
    if status in OK_TO_DEPLOY:
        return "UPDATE"
    if status == "ROLLBACK_COMPLETE":
        if review:
            raise ScriptError(
                f"the {root.kind} stack is in ROLLBACK_COMPLETE; a review deletes nothing: run the deploy"
            )
        if root.env != "dev":
            raise ScriptError(
                f"the {root.kind} stack is in ROLLBACK_COMPLETE; next step: the owner reviews the stack events "
                "and deletes it by hand, then runs the deploy again"
            )
        emit(f"{root.kind}: ROLLBACK_COMPLETE, deleting the stack to create it again (dev)")
        try:
            cfn.delete_stack(StackName=root.stack_name)
        except (ClientError, BotoCoreError) as exc:
            raise ScriptError(f"cannot delete the stack: {aws_error(exc)}") from exc
        wait_stack(cfn, root.stack_name, sleep, frozenset({"DELETE_COMPLETE"}))
        return "CREATE"
    raise ScriptError(f"the {root.kind} stack is in {status}: investigate it (read-only) before deploying again")


def _all_changes(cfn: Any, stack_name: str | None, change_set_name: str) -> tuple[str, str, list[dict[str, Any]]]:
    """Status, reason and every change of a change set (all pages).

    The nested changes come from following the `ChangeSetId` of each nested stack change; that id is an
    ARN, so a nested call passes no stack name.
    """
    changes: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        arguments: dict[str, Any] = {"ChangeSetName": change_set_name}
        if stack_name:
            arguments["StackName"] = stack_name
        if token:
            arguments["NextToken"] = token
        page = cfn.describe_change_set(**arguments)
        changes.extend(page.get("Changes", []))
        token = page.get("NextToken")
        if not token:
            return str(page.get("Status", "")), str(page.get("StatusReason", "")), changes


def _wait_change_set(
    cfn: Any, stack_name: str, change_set_name: str, sleep: Sleep, hidden: tuple[str, ...] = ()
) -> bool:
    """Wait for the change set; False means it holds no changes. `hidden` values never reach the message."""
    for _ in range(MAX_POLLS):
        try:
            status, reason, _ = _all_changes(cfn, stack_name, change_set_name)
        except (ClientError, BotoCoreError) as exc:
            raise ScriptError(f"cannot read the change set: {aws_error(exc)}") from exc
        if status == "CREATE_COMPLETE":
            return True
        if status == "FAILED":
            if any(text in reason for text in EMPTY_CHANGE_SET_REASONS):
                return False
            raise ScriptError(f"change set failed: {redact(reason, hidden)[:REASON_LIMIT]}")
        sleep(POLL_SECONDS)
    raise ScriptError("timed out waiting for the change set")


def _describe(change: Mapping[str, Any]) -> str:
    detail = change.get("ResourceChange", {})
    return (
        f"{detail.get('Action', '-')} {detail.get('LogicalResourceId', '-')} {detail.get('ResourceType', '-')}"
        f" replacement={detail.get('Replacement', '-')}"
    )


def change_summary(cfn: Any, stack_name: str, change_set_name: str) -> tuple[list[str], Counter[str]]:
    """One line per change (action, logical id, type, replacement), nested stacks included, and the action counts."""
    lines: list[str] = []
    counts: Counter[str] = Counter()
    _, _, changes = _all_changes(cfn, stack_name, change_set_name)
    for change in changes:
        lines.append(_describe(change))
        detail = change.get("ResourceChange", {})
        counts[str(detail.get("Action", "-"))] += 1
        if detail.get("ChangeSetId"):
            _, _, nested = _all_changes(cfn, None, str(detail["ChangeSetId"]))
            lines.extend(f"{detail.get('LogicalResourceId')}: {_describe(item)}" for item in nested)
            counts.update(str(item.get("ResourceChange", {}).get("Action", "-")) for item in nested)
    return lines, counts


def _discard(cfn: Any, stack_name: str, change_set_name: str, kind: str) -> None:
    """Delete the change set and, after a first create, the empty stack it leaves behind."""
    try:
        cfn.delete_change_set(StackName=stack_name, ChangeSetName=change_set_name)
        if kind == "CREATE" and stack_status(cfn, stack_name) == "REVIEW_IN_PROGRESS":
            cfn.delete_stack(StackName=stack_name)
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot delete the change set: {aws_error(exc)}") from exc


def _discard_quietly(cfn: Any, stack_name: str, change_set_name: str, kind: str) -> None:
    """Best-effort cleanup of a review that failed; the original error is the one to report."""
    try:
        _discard(cfn, stack_name, change_set_name, kind)
    except ScriptError as exc:
        print(f"cleanup after the refusal failed: {exc}", file=sys.stderr)


def _delete_review_shell(cfn: Any, stack_name: str) -> None:
    """Delete the stack only when it is the empty REVIEW_IN_PROGRESS shell a first create leaves."""
    try:
        if stack_status(cfn, stack_name) == "REVIEW_IN_PROGRESS":
            cfn.delete_stack(StackName=stack_name)
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot delete the empty stack: {aws_error(exc)}") from exc


def make_guard(sleep: Sleep = time.sleep) -> ChangeSetGuard:
    """The change set guard of `cfn_guard`, as a `ChangeSetGuard`; a refusal also removes the empty root."""

    def guard(cfn: Any, *, stack_name: str, change_set_name: str) -> None:
        try:
            cfn_guard.check_root_change_set(cfn, stack_name, change_set_name, sleep)
        except cfn_guard.GuardRefusedError as exc:
            _delete_review_shell(cfn, stack_name)
            raise GuardRefusalError(
                "the change set guard refused the stack and the change set was deleted: "
                + "; ".join(redact(violation) for violation in exc.violations)
            ) from exc

    return guard


@dataclass(frozen=True)
class _Services:
    """What every root step needs, bundled so the steps keep short signatures."""

    factory: ClientFactory
    runner: Runner
    emit: Emit
    sleep: Sleep
    masker: Masker
    guard: ChangeSetGuard
    packager: Packager
    verifier: Verifier
    environ: Mapping[str, str]
    aws_root: Path


def _review_and_execute(
    cfn: Any,
    root: _Root,
    name: str,
    kind: str,
    *,
    packaged_template: Path,
    s3: Any,
    services: _Services,
    summary: list[str],
    review: bool,
    bucket: str,
) -> tuple[bool, Counter[str]]:
    """Wait for the change set, check it and execute it; False when nothing was executed.

    A review stops after the guard: the change set (and an empty first-create root) is deleted.
    """
    emit, sleep = services.emit, services.sleep
    counts: Counter[str] = Counter()
    try:
        ready = _wait_change_set(cfn, root.stack_name, name, sleep, (bucket,) if bucket else ())
        lines, counts = change_summary(cfn, root.stack_name, name) if ready else ([], counts)
    except (ClientError, BotoCoreError) as exc:
        _discard_quietly(cfn, root.stack_name, name, kind)
        raise ScriptError(f"cannot read the change set: {aws_error(exc)}") from exc
    except ScriptError:
        _discard_quietly(cfn, root.stack_name, name, kind)
        raise
    if not ready:
        _discard(cfn, root.stack_name, name, kind)
        summary.append(f"{root.kind}: no changes")
        emit(summary[-1])
        return False, counts
    for line in lines:
        emit(line)
    summary.extend(f"{root.kind}: {line}" for line in lines)
    try:
        # The guard waits for every nested change set, so the integrity check reads them only when ready.
        services.guard(cfn, stack_name=root.stack_name, change_set_name=name)
        services.verifier(
            cfn,
            s3,
            stack_name=root.stack_name,
            change_set_name=name,
            packaged_template=packaged_template,
            change_set_type=kind,
            bucket=bucket or None,
        )
    except GuardRefusalError:
        raise
    except ScriptError:
        _discard_quietly(cfn, root.stack_name, name, kind)
        raise
    if review:
        _discard(cfn, root.stack_name, name, kind)
        summary.append(f"{root.kind}: review only, change set deleted, nothing executed")
        emit(summary[-1])
        return False, counts
    try:
        cfn.execute_change_set(StackName=root.stack_name, ChangeSetName=name)
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot execute the change set: {aws_error(exc)}") from exc
    wait_stack(cfn, root.stack_name, sleep, frozenset({"CREATE_COMPLETE" if kind == "CREATE" else "UPDATE_COMPLETE"}))
    emit(f"{root.kind}: {kind.lower()} complete")
    summary.append(f"{root.kind}: {kind.lower()} complete")
    return True, counts


def _run_root(
    root: _Root, assembly: Assembly, services: _Services, summary: list[str], *, review: bool
) -> tuple[bool, Counter[str]]:
    """Package one root, create its change set, check it and execute it (or only review it)."""
    cfn = services.factory("cloudformation", root.region)
    packaged = services.packager(
        root.env,
        root.kind,
        environ=services.environ,
        factory=services.factory,
        runner=services.runner,
        masker=services.masker,
        aws_root=services.aws_root,
    )
    kind = _prepare_stack(cfn, root, services.sleep, services.emit, review)
    name = _change_set_name(services.environ, root.kind)
    try:
        cfn.create_change_set(
            StackName=root.stack_name,
            ChangeSetName=name,
            ChangeSetType=kind,
            TemplateBody=packaged.packaged_template.read_text(encoding="utf-8"),
            Parameters=[{"ParameterKey": k, "ParameterValue": v} for k, v in assembly.parameters.items()],
            Tags=[{"Key": k, "Value": v} for k, v in assembly.tags.items()],
            Capabilities=CAPABILITIES,
            IncludeNestedStacks=True,
        )
    except (ClientError, BotoCoreError, OSError) as exc:
        label = aws_error(exc) if isinstance(exc, ClientError | BotoCoreError) else type(exc).__name__
        raise ScriptError(f"cannot create the {root.kind} change set: {label}") from exc
    return _review_and_execute(
        cfn,
        root,
        name,
        kind,
        packaged_template=packaged.packaged_template,
        s3=services.factory("s3", root.region),
        services=services,
        summary=summary,
        review=review,
        bucket=packaged.bucket,
    )


# --------------------------------------------------------------------------------------------------
# Foundation outputs and the steps between the two roots
# --------------------------------------------------------------------------------------------------


def read_outputs(cfn: Any, root: _Root, expected: Sequence[str], masker: Masker) -> dict[str, str]:
    """The outputs of a root stack, masked before they are returned; a missing expected output fails."""
    try:
        stack = cfn.describe_stacks(StackName=root.stack_name)["Stacks"][0]
        values = {str(item["OutputKey"]): str(item["OutputValue"]) for item in stack.get("Outputs", [])}
    except (ClientError, BotoCoreError, KeyError, IndexError) as exc:
        label = aws_error(exc) if isinstance(exc, ClientError | BotoCoreError) else type(exc).__name__
        raise ScriptError(f"cannot read the {root.kind} stack outputs: {label}") from exc
    masker.mask_outputs(values)
    missing = [key for key in expected if not values.get(key)]
    if missing:
        raise ScriptError(f"the {root.kind} stack lacks the outputs: {', '.join(missing)}")
    return values


def lock_default_security_group(ec2: Any, group_id: str, name: str, tags: Mapping[str, str]) -> str:
    """Remove every rule of the VPC default security group and tag it (VPC-DEFAULT-SG-PIPELINE). Idempotent."""
    rules: list[dict[str, Any]] = []
    token: str | None = None
    try:
        while True:
            arguments: dict[str, Any] = {"Filters": [{"Name": "group-id", "Values": [group_id]}]}
            if token:
                arguments["NextToken"] = token
            page = ec2.describe_security_group_rules(**arguments)
            rules.extend(page.get("SecurityGroupRules", []))
            token = page.get("NextToken")
            if not token:
                break
        ingress = [r["SecurityGroupRuleId"] for r in rules if not r["IsEgress"]]
        egress = [r["SecurityGroupRuleId"] for r in rules if r["IsEgress"]]
        if ingress:
            ec2.revoke_security_group_ingress(GroupId=group_id, SecurityGroupRuleIds=ingress)
        if egress:
            ec2.revoke_security_group_egress(GroupId=group_id, SecurityGroupRuleIds=egress)
        ec2.create_tags(
            Resources=[group_id],
            Tags=[{"Key": "Name", "Value": name}, *({"Key": k, "Value": v} for k, v in tags.items())],
        )
    except (ClientError, BotoCoreError, KeyError) as exc:
        label = aws_error(exc) if isinstance(exc, ClientError | BotoCoreError) else "KeyError"
        raise ScriptError(f"cannot lock the default security group: {label}") from exc
    return f"default security group locked: {len(ingress)} ingress and {len(egress)} egress rules removed"


def nat_on(lambda_client: Any, ec2: Any, outputs: Mapping[str, str], sleep: Sleep, emit: Emit) -> None:
    """Invoke the scheduler with action `on`, then wait until every private subnet routes to an available NAT."""
    try:
        response = lambda_client.invoke(
            FunctionName=outputs["NatSchedulerFunctionName"],
            InvocationType="RequestResponse",
            Payload=json.dumps({"action": "on"}).encode("utf-8"),
        )
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot invoke the NAT scheduler: {aws_error(exc)}") from exc
    if response.get("FunctionError"):
        raise ScriptError(f"the NAT scheduler returned an error ({response['FunctionError']})")
    emit("NAT scheduler invoked with action 'on'")
    subnets = [item for item in outputs["PrivateSubnetIds"].split(",") if item]
    for _ in range(NAT_MAX_POLLS):
        if _private_route_ready(ec2, outputs["VpcId"], subnets):
            emit("NAT gateway available and private route present")
            return
        sleep(NAT_POLL_SECONDS)
    raise ScriptError("timed out waiting for the NAT gateway and the private route")


def _private_route_ready(ec2: Any, vpc_id: str, subnets: Sequence[str]) -> bool:
    try:
        gateways = ec2.describe_nat_gateways(
            Filter=[{"Name": "vpc-id", "Values": [vpc_id]}, {"Name": "state", "Values": ["available"]}]
        ).get("NatGateways", [])
        available = {str(item["NatGatewayId"]) for item in gateways}
        tables = ec2.describe_route_tables(Filters=[{"Name": "association.subnet-id", "Values": list(subnets)}])
    except (ClientError, BotoCoreError, KeyError) as exc:
        label = aws_error(exc) if isinstance(exc, ClientError | BotoCoreError) else "KeyError"
        raise ScriptError(f"cannot read the NAT gateway state: {label}") from exc
    routed = {
        str(association["SubnetId"])
        for table in tables.get("RouteTables", [])
        if any(
            route.get("DestinationCidrBlock") == "0.0.0.0/0" and route.get("NatGatewayId") in available
            for route in table.get("Routes", [])
        )
        for association in table.get("Associations", [])
        if association.get("SubnetId")
    }
    return bool(available) and set(subnets) <= routed


def run_migration(ecs: Any, outputs: Mapping[str, str], run_id: str, sleep: Sleep, masker: Masker, emit: Emit) -> None:
    """Run the migration task and wait for it; prints the exit code and stop reason only."""
    try:
        response = ecs.run_task(
            cluster=outputs["ClusterArn"],
            taskDefinition=outputs["MigrateTaskDefinitionArn"],
            launchType="FARGATE",
            count=1,
            startedBy=f"gha-{run_id}"[:36],
            networkConfiguration={
                "awsvpcConfiguration": {
                    "subnets": [item for item in outputs["PrivateSubnetIds"].split(",") if item],
                    "securityGroups": [outputs["JobSecurityGroupId"]],
                    "assignPublicIp": "DISABLED",
                }
            },
        )
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot start the migration task: {aws_error(exc)}") from exc
    failures = response.get("failures") or []
    if failures or not response.get("tasks"):
        reasons = sorted({str(item.get("reason", "unknown")) for item in failures}) or ["no task"]
        text = redact(masker.scrub(", ".join(reasons)))[:STOP_REASON_LIMIT]
        raise ScriptError(f"the migration task could not be started: {text}")
    task_arn = str(response["tasks"][0]["taskArn"])
    masker.mask(task_arn, always=True)
    task = _wait_task_stopped(ecs, outputs["ClusterArn"], task_arn, sleep)
    containers = task.get("containers") or [{}]
    code = containers[0].get("exitCode")
    if code != 0:
        reason = redact(masker.scrub(str(task.get("stoppedReason") or "unknown")))[:STOP_REASON_LIMIT]
        raise ScriptError(f"the migration task failed: exit code {code}, stop reason: {reason}")
    emit("Migration task finished with exit code 0")


def _wait_task_stopped(ecs: Any, cluster: str, task_arn: str, sleep: Sleep) -> dict[str, Any]:
    for _ in range(TASK_MAX_POLLS):
        try:
            tasks = ecs.describe_tasks(cluster=cluster, tasks=[task_arn]).get("tasks") or [{}]
        except (ClientError, BotoCoreError) as exc:
            raise ScriptError(f"cannot read the migration task: {aws_error(exc)}") from exc
        if tasks[0].get("lastStatus") == "STOPPED":
            return dict(tasks[0])
        sleep(TASK_POLL_SECONDS)
    raise ScriptError("timed out waiting for the migration task")


# CloudFormation output key -> (unit, Terraform output[, map key]) on the Terraform path (R1.1).
TERRAFORM_OUTPUTS: dict[str, tuple[str, ...]] = {
    "NatSchedulerFunctionName": ("nat-scheduler", "function_name"),
    "VpcId": ("network", "vpc_id"),
    "PrivateSubnetIds": ("network", "private_subnet_ids"),
    "ClusterArn": ("cluster", "cluster_arn"),
    **{image.repository_output: ("registry", "repository_urls", image.name) for image in images.IMAGES},
}
# Read only with DATA_STORE=postgres: the db-rotation unit is not applied with dynamodb.
MIGRATION_OUTPUTS: dict[str, tuple[str, ...]] = {
    "PrivateSubnetIds": ("db-rotation", "migrate_subnet_ids"),
    "JobSecurityGroupId": ("db-rotation", "migrate_security_group_id"),
    "MigrateTaskDefinitionArn": ("db-rotation", "migrate_task_definition_arn"),
}


def terraform_outputs(folder: Path, sources: Mapping[str, tuple[str, ...]], masker: Masker) -> dict[str, str]:
    """`terragrunt output -json` files (<unit>.json) read under the stack output keys, masked before use (S1)."""
    values: dict[str, str] = {}
    for key, (unit, name, *item) in sources.items():
        try:
            value = read_json_object(folder / f"{unit}.json", "unit outputs")[name]["value"]
            value = value[item[0]] if item else value
        except (KeyError, TypeError) as exc:
            raise ScriptError(f"the {unit} unit lacks the output {name}") from exc
        values[key] = ",".join(value) if isinstance(value, list) else str(value)
    masker.mask_outputs(values)
    return values


def after_foundation(
    folder: Path, environ: Mapping[str, str], factory: ClientFactory, runner: Runner, sleep: Sleep, masker: Masker,
    aws_root: Path,
) -> None:  # fmt: skip
    """Terraform path (dev only), before the app units: NAT on, image push and, with postgres, the migration."""
    region = str(environment_entry(read_registry(aws_root), "dev")["region"])
    postgres = environ.get("DATA_STORE", "").strip() != "dynamodb"
    outputs = terraform_outputs(folder, TERRAFORM_OUTPUTS | (MIGRATION_OUTPUTS if postgres else {}), masker)
    nat_on(factory("lambda", region), factory("ec2", region), outputs, sleep, print_line)
    images.push("dev", outputs, environ=environ, factory=factory, runner=runner, masker=masker, emit=print_line,
                aws_root=aws_root)  # fmt: skip
    if not postgres:
        return
    run_id = environ.get("GITHUB_RUN_ID", "").strip() or "local"
    run_migration(factory("ecs", region), outputs, run_id, sleep, masker, print_line)


# --------------------------------------------------------------------------------------------------
# Stack policies (prod) and their dev rehearsal
# --------------------------------------------------------------------------------------------------


def _policy_map(registry: Mapping[str, Any], kind: str) -> dict[str, str]:
    """Logical id (`root` or a nested stack) -> policy file name of one root, from the stack registry."""
    mapping = (registry.get("prodStackPolicies") or {}).get(kind)
    if not isinstance(mapping, dict) or not isinstance(mapping.get(ROOT_POLICY_KEY), str):
        raise ScriptError(f"the stack registry lacks prodStackPolicies for {kind}")
    return {str(key): str(value) for key, value in mapping.items()}


def _read_policy(aws_root: Path, file_name: str) -> str:
    try:
        return (aws_root / "cloudformation" / "templates" / file_name).read_text(encoding="utf-8")
    except OSError as exc:
        raise ScriptError(f"cannot read the stack policy file: {type(exc).__name__}") from exc


def _same_json(left: str, right: str, label: str) -> bool:
    try:
        return bool(json.loads(left) == json.loads(right))
    except ValueError as exc:
        raise ScriptError(f"the stack policy of {label} is not valid JSON") from exc


def _apply_policy(cfn: Any, stack: str, policy: str, label: str) -> None:
    """SetStackPolicy, then GetStackPolicy and compare; `label` (never the stack id) names the stack."""
    try:
        cfn.set_stack_policy(StackName=stack, StackPolicyBody=policy)
        applied = cfn.get_stack_policy(StackName=stack).get("StackPolicyBody", "")
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot set the stack policy of {label}: {aws_error(exc)}") from exc
    if not applied or not _same_json(applied, policy, label):
        raise ScriptError(f"the stack policy of {label} read back differs from the versioned one")


def _nested_stack_ids(cfn: Any, root: str, logical_ids: Sequence[str], masker: Masker) -> dict[str, str]:
    """Physical stack ids of the nested stacks, by logical id, masked; a missing one fails."""
    found: dict[str, str] = {}
    token: str | None = None
    try:
        while True:
            page = cfn.list_stack_resources(StackName=root, **({"NextToken": token} if token else {}))
            for item in page.get("StackResourceSummaries", []):
                if item.get("ResourceType") == STACK_TYPE and item.get("LogicalResourceId") in logical_ids:
                    found[str(item["LogicalResourceId"])] = str(item["PhysicalResourceId"])
            token = page.get("NextToken")
            if not token:
                break
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot list the nested stacks: {aws_error(exc)}") from exc
    for value in found.values():
        masker.mask(value, always=True)
    missing = [logical for logical in logical_ids if logical not in found]
    if missing:
        raise ScriptError(f"nested stack not found in the root stack: {', '.join(missing)}")
    return found


def harden_prod(cfn: Any, root: _Root, registry: Mapping[str, Any], aws_root: Path, masker: Masker) -> list[str]:
    """Termination protection, root policy and nested policies of one prod root, each read back."""
    files = _policy_map(registry, root.kind)
    policies = {logical: _read_policy(aws_root, name) for logical, name in files.items()}
    try:
        cfn.update_termination_protection(StackName=root.stack_name, EnableTerminationProtection=True)
        stack = cfn.describe_stacks(StackName=root.stack_name)["Stacks"][0]
        if not stack.get("EnableTerminationProtection"):
            raise ScriptError("termination protection is not on after it was set")
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot protect the {root.kind} stack: {aws_error(exc)}") from exc
    _apply_policy(cfn, root.stack_name, policies[ROOT_POLICY_KEY], f"the {root.kind} root stack")
    nested = [logical for logical in files if logical != ROOT_POLICY_KEY]
    ids = _nested_stack_ids(cfn, root.stack_name, nested, masker)
    for logical in nested:
        _apply_policy(cfn, ids[logical], policies[logical], logical)
    return [
        f"{root.kind}: termination protection on, stack policy attached to the root and "
        f"{', '.join(nested) or 'no nested stack'}"
    ]


def check_nested_policy(
    env: str,
    *,
    factory: ClientFactory,
    emit: Emit,
    masker: Masker | None = None,
    aws_root: Path = AWS_ROOT,
) -> list[str]:
    """Dev rehearsal of the prod nested policies of both roots: set them, read them back, restore allow-all.

    The only write is SetStackPolicy on the dev nested stacks; allow-all is restored even when a policy is
    refused or differs, so dev stays destroyable.
    """
    if env != "dev":
        raise ScriptError("the nested policy rehearsal only runs on dev")
    hide = masker or Masker(emit)
    registry = read_registry(aws_root)
    lines: list[str] = []
    failure: ScriptError | None = None
    targets: list[tuple[str, str, str]] = []  # (label, stack id, policy)
    for kind in ROOTS:
        root = _root(registry, env, kind)
        files = _policy_map(registry, kind)
        nested = [logical for logical in files if logical != ROOT_POLICY_KEY]
        cfn = factory("cloudformation", root.region)
        if stack_status(cfn, root.stack_name) is None:
            raise ScriptError(f"the {kind} stack not found: deploy dev first")
        ids = _nested_stack_ids(cfn, root.stack_name, nested, hide)
        targets += [(logical, ids[logical], _read_policy(aws_root, files[logical])) for logical in nested]
    cfn = factory("cloudformation", str(environment_entry(registry, env)["region"]))
    for label, stack_id, policy in targets:
        try:
            _apply_policy(cfn, stack_id, policy, label)
            lines.append(f"{label}: prod policy set and read back")
        except ScriptError as exc:
            failure = failure or exc
    for label, stack_id, _ in targets:
        try:
            _apply_policy(cfn, stack_id, ALLOW_ALL_POLICY, label)
            lines.append(f"{label}: allow-all restored")
        except ScriptError as exc:
            failure = failure or exc
    if failure:
        raise failure
    for line in lines:
        emit(line)
    return lines


# --------------------------------------------------------------------------------------------------
# The deploy
# --------------------------------------------------------------------------------------------------


def _evidence_line(kind: str, counts: Counter[str]) -> str:
    detail = ", ".join(f"{action}={counts[action]}" for action in sorted(counts)) or "no changes"
    return f"evidence {kind}: {detail}; guard and nested template integrity passed"


def _default_security_group_name(parameters: Mapping[str, str], env: str) -> str:
    return f"sgp-{parameters['StrippedRegion']}-{parameters['Context']}-ecs-default-{env}"


def _app_review(
    env: str,
    registry: Mapping[str, Any],
    services: _Services,
    summary: list[str],
    *,
    evidence: bool,
) -> None:
    """Review of the app change set from the current foundation outputs, or a statement that it cannot be built."""
    foundation = _root(registry, env, "foundation")
    cfn = services.factory("cloudformation", foundation.region)
    if stack_status(cfn, foundation.stack_name) not in OK_TO_DEPLOY:
        line = "app: the app change set cannot be built yet: the foundation stack does not exist"
        services.emit(line)
        summary.append(line)
        return
    outputs = read_outputs(cfn, foundation, registry["roots"]["foundation"]["outputs"], services.masker)
    assembly = assemble(
        env,
        "app",
        environ=services.environ,
        factory=services.factory,
        masker=services.masker,
        image_tag=services.environ.get("IMAGE_TAG", "").strip(),
        outputs=outputs,
        aws_root=services.aws_root,
    )
    summary.extend(assembly.summary)
    _, counts = _run_root(_root(registry, env, "app"), assembly, services, summary, review=True)
    if evidence:
        summary.append(_evidence_line("app", counts))


def deploy(
    env: str,
    *,
    mode: str = "deploy",
    environ: Mapping[str, str],
    factory: ClientFactory,
    runner: Runner,
    emit: Emit,
    sleep: Sleep,
    guard: ChangeSetGuard,
    packager: Packager = cfn_package.package,
    verifier: Verifier = cfn_package.verify_nested_integrity,
    masker: Masker | None = None,
    aws_root: Path = AWS_ROOT,
) -> DeployResult:
    """Deploy one environment (or only review it); raises ScriptError on any refusal."""
    require_environment(env)
    if mode not in MODES:
        raise ScriptError(f"unknown mode '{mode}' (expected one of {', '.join(MODES)})")
    review = mode != "deploy"
    if review and env != "dev":
        raise ScriptError(f"mode {mode} is only available for dev")
    hide = masker or Masker(emit)
    services = _Services(factory, runner, emit, sleep, hide, guard, packager, verifier, environ, aws_root)
    registry = read_registry(aws_root)
    foundation, app = _root(registry, env, "foundation"), _root(registry, env, "app")
    result = DeployResult()
    summary = result.summary

    assembly = assemble(
        env,
        "foundation",
        environ=environ,
        factory=factory,
        masker=hide,
        migration_tag=images.migration_tag(aws_root),
        aws_root=aws_root,
    )
    summary.extend(assembly.summary)
    executed, counts = _run_root(foundation, assembly, services, summary, review=review)
    result.executed["foundation"] = executed
    if review:
        if mode == "evidence":
            summary.append(_evidence_line("foundation", counts))
        _app_review(env, registry, services, summary, evidence=mode == "evidence")
        result.stopped_after = "change sets"
        return result

    cfn = factory("cloudformation", foundation.region)
    outputs = read_outputs(cfn, foundation, registry["roots"]["foundation"]["outputs"], hide)
    tags = assembly.tags
    summary.append(
        lock_default_security_group(
            factory("ec2", foundation.region),
            outputs["DefaultSecurityGroupId"],
            _default_security_group_name(assembly.parameters, env),
            tags,
        )
    )
    emit(summary[-1])
    nat_on(factory("lambda", foundation.region), factory("ec2", foundation.region), outputs, sleep, emit)
    pushed = images.push(
        env, outputs, environ=environ, factory=factory, runner=runner, masker=hide, emit=emit, aws_root=aws_root
    )
    summary.append(f"images pushed: {', '.join(pushed) if pushed else 'none (all tags present)'}")
    run_id = environ.get("GITHUB_RUN_ID", "").strip() or "local"
    run_migration(factory("ecs", foundation.region), outputs, run_id, sleep, hide, emit)
    summary.append("migration task finished with exit code 0")

    app_assembly = assemble(
        env,
        "app",
        environ=environ,
        factory=factory,
        masker=hide,
        image_tag=environ.get("IMAGE_TAG", "").strip(),
        outputs=outputs,
        aws_root=aws_root,
    )
    summary.extend(app_assembly.summary)
    result.executed["app"], _ = _run_root(app, app_assembly, services, summary, review=False)
    if env == "prod":
        for root in (foundation, app):
            summary.extend(harden_prod(cfn, root, registry, aws_root, hide))
        for line in summary[-2:]:
            emit(line)
    return result


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    runner: Runner = default_runner,
    factory: ClientFactory | None = None,
    guard: ChangeSetGuard | None = None,
    packager: Packager = cfn_package.package,
    verifier: Verifier = cfn_package.verify_nested_integrity,
    sleep: Sleep = time.sleep,
    aws_root: Path = AWS_ROOT,
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    deploy_parser = commands.add_parser("deploy", help="deploy both root stacks of an environment")
    deploy_parser.add_argument("--env", required=True)
    modes = deploy_parser.add_mutually_exclusive_group()
    modes.add_argument("--review-only", action="store_true", help="create, check and delete the change sets")
    modes.add_argument("--evidence", action="store_true", help="like --review-only, plus count lines for the record")
    modes.add_argument("--tf-outputs", type=Path, help="Terraform path: only NAT on, image push and migration")
    rehearsal = commands.add_parser(
        "check-nested-policy", help="dev rehearsal of the prod nested stack policies (restores allow-all)"
    )
    rehearsal.add_argument("--env", required=True)
    args = parser.parse_args(argv)
    variables = os.environ if environ is None else environ
    masker = Masker(print_line)
    try:
        if args.command == "check-nested-policy":
            check_nested_policy(
                args.env, factory=factory or make_client_factory(), emit=print_line, masker=masker, aws_root=aws_root
            )
            return 0
        if args.tf_outputs:
            if args.env != "dev":
                raise ScriptError("the Terraform path exists for dev only")
            clients = factory or make_client_factory()
            after_foundation(args.tf_outputs, variables, clients, runner, sleep, masker, aws_root)
            return 0
        mode = "review-only" if args.review_only else "evidence" if args.evidence else "deploy"
        result = deploy(
            args.env,
            mode=mode,
            environ=variables,
            factory=factory or make_client_factory(),
            runner=runner,
            emit=print_line,
            sleep=sleep,
            guard=guard or make_guard(sleep),
            packager=packager,
            verifier=verifier,
            masker=masker,
            aws_root=aws_root,
        )
        append_lines(variables.get("GITHUB_STEP_SUMMARY"), [masker.scrub(line) for line in result.summary])
    except ScriptError as exc:
        print(f"refused: {masker.scrub(str(exc))}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        # Safety net: the message and arguments of these errors can hold ARNs, account ids or bucket names.
        print(f"failed: unexpected {type(exc).__name__} in the {args.command} step", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
