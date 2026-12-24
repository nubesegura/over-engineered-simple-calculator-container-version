#!/usr/bin/env python3
"""Read-only check that nothing of this repository is left in an environment after a destroy.

1. NAT gateways and Elastic IPs carrying the repository tags, looked up directly (the tagging index lags and
   a NAT gateway in State=deleted stays visible for about an hour): a gateway that is pending, available or
   deleting and any Elastic IP of the repository is a leftover.
2. Every other resource the Resource Groups Tagging API lists with the `repo-name` (and `env-type`) tags. A
   listed resource that is gone or a tombstone (INACTIVE or stopped ECS items, deleted EC2 resources) does not count;
   KMS keys and secrets pending deletion are labelled, not counted.
3. The history resources stay on purpose and are labelled while healthy: the table, its key and, on the
   CloudFormation path, their stack. A table whose key is not enabled cannot be read any more, so it counts as a
   leftover.

The baseline log bucket is never read or changed (no S3 call), the output holds no account id, ARN, or secret,
and `IAC_TOOL` is not read. Only list and describe calls are made.

Exit codes: 0 nothing left; 1 something is left after the last pass; 2 the check could not be completed.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from iac_common import (
    ClientFactory,
    Emit,
    ScriptError,
    Sleep,
    aws_error,
    error_code,
    make_client_factory,
    print_line,
    redact,
)

LIVE_NAT_STATES = ["pending", "available", "deleting"]
DIRECT_KINDS = ("natgateway", "elastic-ip")  # looked up directly, so the tagging pass skips them
MAX_LISTED = 60
HEALTHY_STACK_STATES = frozenset(
    {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE", "IMPORT_COMPLETE", "IMPORT_ROLLBACK_COMPLETE"}
)
ABSENT_CODES = frozenset({"NotFoundException", "ResourceNotFoundException", "ClusterNotFoundException"})
ECS_TOMBSTONES = frozenset({"INACTIVE", "DELETE_IN_PROGRESS"})
# EC2 resource type of an ARN -> (describe call, key of its answer, id filter). The tagging index keeps deleted
# resources; an id filter answers an empty list for one that is gone. A type not listed here counts.
EC2_LOOKUPS = {
    "network-interface": ("describe_network_interfaces", "NetworkInterfaces", "network-interface-id"),
    "vpc": ("describe_vpcs", "Vpcs", "vpc-id"),
    "subnet": ("describe_subnets", "Subnets", "subnet-id"),
    "security-group": ("describe_security_groups", "SecurityGroups", "group-id"),
    "security-group-rule": ("describe_security_group_rules", "SecurityGroupRules", "security-group-rule-id"),
    "route-table": ("describe_route_tables", "RouteTables", "route-table-id"),
    "internet-gateway": ("describe_internet_gateways", "InternetGateways", "internet-gateway-id"),
    "vpc-endpoint": ("describe_vpc_endpoints", "VpcEndpoints", "vpc-endpoint-id"),
}


@dataclass
class Findings:
    """One pass: leftovers, labelled residues (expected, kept on purpose) and tombstones, as (category, item) pairs."""

    left: list[tuple[str, str]] = field(default_factory=list)
    expected: list[tuple[str, str]] = field(default_factory=list)
    kept: list[tuple[str, str]] = field(default_factory=list)
    stale: int = 0


def _short(arn: str) -> str:
    """`service:resource` of an ARN, without partition, region or account."""
    parts = arn.split(":", 5)
    return f"{parts[2]}:{parts[5]}" if len(parts) > 5 else arn


def _absent(exc: ClientError) -> bool:
    return error_code(exc) in ABSENT_CODES


def _ecs_status(ecs: Any, arn: str, resource: str) -> bool:
    """True when an ECS item is gone or a tombstone."""
    kind, _, name = resource.partition("/")
    if kind == "task-definition":
        return str(ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]["status"]) in ECS_TOMBSTONES
    if kind == "cluster":
        found = ecs.describe_clusters(clusters=[arn]).get("clusters", [])
    elif kind == "service":
        found = ecs.describe_services(cluster=name.split("/")[0], services=[arn]).get("services", [])
    elif kind == "task":
        tasks = ecs.describe_tasks(cluster=name.split("/")[0], tasks=[arn]).get("tasks", [])
        return not tasks or str(tasks[0].get("lastStatus")) == "STOPPED"
    else:
        return False
    return not found or str(found[0]["status"]) in ECS_TOMBSTONES


def _ec2_exists(ec2: Any, resource: str) -> bool:
    """False only when EC2 says the resource is gone; any other error propagates."""
    kind, _, identifier = resource.partition("/")
    if kind not in EC2_LOOKUPS:
        return True
    method, key, name = EC2_LOOKUPS[kind]
    items = getattr(ec2, method)(Filters=[{"Name": name, "Values": [identifier]}])[key]
    if kind == "vpc-endpoint":
        items = [i for i in items if str(i.get("State", "")).lower() != "deleted"]
    return bool(items)


def _classify(arn: str, factory: ClientFactory, region: str, name: str, env: str) -> str:
    """`left`, `expected` (pending deletion), `kept` or `stale` (gone or a tombstone) for one tagged resource.

    `name` is the value of the `Name` tag of the resource, when it has one.
    """
    service, resource = arn.split(":")[2], arn.split(":", 5)[5]
    try:
        if service == "kms" and resource.startswith("key/"):
            state = factory("kms", region).describe_key(KeyId=arn)["KeyMetadata"]["KeyState"]
            if state == "Enabled" and name == f"kms-{region.replace('-', '')}-oecalc-ecs-history-{env}":
                return "kept"
            return "expected" if state == "PendingDeletion" else "left"
        if service == "dynamodb" and resource == f"table/tb-{region.replace('-', '')}-oecalc-ecs-history-{env}":
            table = factory("dynamodb", region).describe_table(TableName=resource.partition("/")[2])["Table"]
            key = table.get("SSEDescription", {}).get("KMSMasterKeyArn", "")
            state = factory("kms", region).describe_key(KeyId=key)["KeyMetadata"]["KeyState"] if key else ""
            return "kept" if state == "Enabled" else "left"
        history_stack = f"stack/stk-{region.replace('-', '')}-oecalc-ecs-history-{env}/"
        if service == "cloudformation" and resource.startswith(history_stack):
            status = factory("cloudformation", region).describe_stacks(StackName=arn)["Stacks"][0]["StackStatus"]
            if status == "DELETE_COMPLETE":
                return "stale"
            return "kept" if status in HEALTHY_STACK_STATES else "left"
        if service == "secretsmanager":
            return (
                "expected"
                if factory("secretsmanager", region).describe_secret(SecretId=arn).get("DeletedDate")
                else "left"
            )
        if service == "ecs":
            return "stale" if _ecs_status(factory("ecs", region), arn, resource) else "left"
        if service == "ec2" and not _ec2_exists(factory("ec2", region), resource):
            return "stale"
    except ClientError as exc:
        if _absent(exc):
            return "stale"
        raise
    return "left"


def _tag_filters(repo_name: str, env: str) -> list[dict[str, Any]]:
    return [{"Key": "repo-name", "Values": [repo_name]}, {"Key": "env-type", "Values": [env]}]


def _tagged_arns(tagging: Any, repo_name: str, env: str) -> list[tuple[str, str]]:
    """(ARN, value of the `Name` tag or "") of every resource with the repository tags."""
    arns: list[tuple[str, str]] = []
    token = ""
    while True:
        page = tagging.get_resources(TagFilters=_tag_filters(repo_name, env), PaginationToken=token)
        for item in page.get("ResourceTagMappingList", []):
            name = next((str(tag["Value"]) for tag in item.get("Tags", []) if tag["Key"] == "Name"), "")
            arns.append((str(item["ResourceARN"]), name))
        token = page.get("PaginationToken", "")
        if not token:
            return arns


def collect(repo_name: str, env: str, region: str, factory: ClientFactory) -> Findings:
    """One read-only pass."""
    findings = Findings()
    ec2 = factory("ec2", region)
    tags = [{"Name": "tag:repo-name", "Values": [repo_name]}, {"Name": "tag:env-type", "Values": [env]}]
    gateways = ec2.describe_nat_gateways(Filter=[*tags, {"Name": "state", "Values": LIVE_NAT_STATES}])
    findings.left += [("nat gateway", f"{item['NatGatewayId']} ({item['State']})") for item in gateways["NatGateways"]]
    findings.left += [
        ("elastic ip", str(item["AllocationId"])) for item in ec2.describe_addresses(Filters=tags)["Addresses"]
    ]
    for arn, name in _tagged_arns(factory("resourcegroupstaggingapi", region), repo_name, env):
        if arn.split(":", 5)[5].partition("/")[0] in DIRECT_KINDS:
            continue
        outcome = _classify(arn, factory, region, name, env)
        if outcome == "stale":
            findings.stale += 1
        elif outcome == "kept":
            findings.kept.append(("kept", _short(arn)))
        else:
            (findings.left if outcome == "left" else findings.expected).append(
                ("tagged resource" if outcome == "left" else "pending deletion", _short(arn))
            )
    return findings


def _report(findings: Findings, repo_name: str, env: str, emit: Emit) -> None:
    emit(f"Post-destroy check: repo-name={repo_name} env={env} (read-only)")
    for title, rows in (
        ("LEFT OVER", findings.left),
        ("Pending deletion (labelled, not counted)", findings.expected),
        ("Kept on purpose (not counted)", findings.kept),
    ):
        emit(f"{title}: {len(rows)}")
        for category, item in rows[:MAX_LISTED]:
            emit(redact(f"  - {category}: {item}"))
    emit(f"Tombstones already gone (not counted): {findings.stale}")


def run(
    repo_name: str,
    env: str,
    region: str,
    *,
    factory: ClientFactory,
    retries: int,
    wait: float,
    sleep: Sleep,
    emit: Emit,
) -> int:
    """Up to `retries` passes while something is left; the last pass is reported."""
    findings = Findings()
    for attempt in range(1, max(retries, 1) + 1):
        findings = collect(repo_name, env, region, factory)
        if not findings.left or attempt == max(retries, 1):
            break
        emit(f"pass {attempt}: {len(findings.left)} left, waiting {wait:g}s")
        sleep(wait)
    _report(findings, repo_name, env, emit)
    return 1 if findings.left else 0


def main(
    argv: Sequence[str] | None = None,
    *,
    factory: ClientFactory | None = None,
    sleep: Sleep = time.sleep,
    emit: Emit = print_line,
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-name", required=True)
    parser.add_argument("--env", required=True)
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--retries", type=int, default=1, help="passes while something is left (deletes can lag)")
    parser.add_argument("--wait", type=float, default=60, help="seconds between passes")
    parser.add_argument("--profile")
    args = parser.parse_args(argv)
    try:
        return run(
            args.repo_name,
            args.env,
            args.region,
            factory=factory or make_client_factory(args.profile),
            retries=args.retries,
            wait=args.wait,
            sleep=sleep,
            emit=emit,
        )
    except (ClientError, BotoCoreError) as exc:
        emit(f"cannot complete the check: {aws_error(exc)}")
    except (ScriptError, KeyError) as exc:
        emit(f"cannot complete the check: {type(exc).__name__}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
