#!/usr/bin/env python3
"""Destroy of the dev environment, two root stacks, plan by default (design annex A4).

`--mode plan` (the default) only reads: it runs the weight check and prints what `destroy` would do.
`--mode destroy` runs, in this order:

1. read-only check that shared-resources gives the `ecs` backend no weight in dev (A14: a weighted alias would
   point to a deleted load balancer); no record for `ecs` is fine;
2. NAT off (the scheduler function is invoked), wait until the gateway is deleted and the NAT Elastic IP is
   released;
3. the ingestion bucket is emptied, every version and delete marker;
4. delete the app root and wait; the foundation root is refused while the app root still exists;
5. report a GuardDuty-added VPC endpoint or security group as blocking (they keep the VPC from being deleted);
6. delete the foundation root and wait (ECR repositories empty on delete in dev);
7. dev secrets left pending deletion are deleted without recovery, so the next window can reuse the names.

Only dev can be destroyed. The typed repository name is checked by the workflow. The baseline log bucket is
never read or changed, and `IAC_TOOL` is not read. Identifiers are masked before use and never printed.

Exit codes: 0 done; 1 refused or failed (the message names the cause, never a value).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from cfn_deploy import NAT_MAX_POLLS, NAT_POLL_SECONDS, _Root, read_outputs, stack_status, wait_stack
from iac_common import (
    AWS_ROOT,
    ClientFactory,
    Emit,
    ScriptError,
    Sleep,
    append_lines,
    aws_error,
    environment_entry,
    error_code,
    make_client_factory,
    print_line,
    read_json_object,
    read_registry,
    redact,
)
from mask import Masker

DESTROYABLE_ENV = "dev"
MODES = ("plan", "destroy")
BACKEND = "ecs"
LIVE_NAT_STATES = ["pending", "available", "deleting"]
BUCKET_BATCH = 1000
MAX_EMPTY_PASSES = 500
DELETED = frozenset({"DELETE_COMPLETE"})


@dataclass
class DestroyResult:
    """What the workflow summary needs: lines without identifiers and whether anything was changed."""

    summary: list[str] = field(default_factory=list)
    executed: bool = False


@dataclass(frozen=True)
class Foundation:
    """The foundation outputs the destroy needs; an empty value means the output is missing."""

    vpc_id: str
    scheduler: str
    bucket: str


@contextmanager
def _aws(action: str) -> Iterator[None]:
    """Turn an AWS failure into a ScriptError that names the action and the error code only."""
    try:
        yield
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot {action}: {aws_error(exc)}") from exc


# --------------------------------------------------------------------------------------------------
# Front check: the ecs weight in shared-resources
# --------------------------------------------------------------------------------------------------


def api_host(env: str, aws_root: Path, registry: Mapping[str, Any]) -> str:
    """The shared API host name: `api.` plus the host of the web origin of the environment."""
    entry = environment_entry(registry, env)
    parameters = read_json_object(aws_root / "cloudformation" / str(entry["parameters"]), "parameter file")
    origin = str((parameters.get("Parameters") or {}).get("WebOrigin", ""))
    host = origin.removeprefix("https://").strip("/")
    if not host or "/" in host:
        raise ScriptError("WebOrigin is missing in the parameter file")
    return f"api.{host}"


def _hosted_zone_id(route53: Any, host: str) -> str | None:
    """The public hosted zone with the longest name that ends the host name, or None."""
    best: tuple[int, str] | None = None
    marker: str | None = None
    while True:
        page = route53.list_hosted_zones(**({"Marker": marker} if marker else {}))
        for zone in page.get("HostedZones", []):
            name = str(zone["Name"]).rstrip(".")
            covers = host == name or host.endswith(f".{name}")
            if covers and not zone.get("Config", {}).get("PrivateZone") and (best is None or len(name) > best[0]):
                best = (len(name), str(zone["Id"]).rsplit("/", 1)[-1])
        marker = page.get("NextMarker") if page.get("IsTruncated") else None
        if not marker:
            return best[1] if best else None


def _ecs_weight(route53: Any, zone_id: str, host: str) -> int | None:
    """The weight of the ecs record of the API host name, or None when there is no such record."""
    arguments: dict[str, Any] = {"HostedZoneId": zone_id, "StartRecordName": host}
    while True:
        page = route53.list_resource_record_sets(**arguments)
        for record in page.get("ResourceRecordSets", []):
            if str(record.get("Name", "")).rstrip(".") == host and record.get("SetIdentifier") == BACKEND:
                return int(record.get("Weight", 0))
        if not page.get("IsTruncated"):
            return None
        arguments["StartRecordName"] = page["NextRecordName"]
        arguments["StartRecordType"] = page["NextRecordType"]


def check_backend_weight(
    env: str, factory: ClientFactory, region: str, masker: Masker, aws_root: Path, registry: Mapping[str, Any]
) -> str:
    """Refuse while shared-resources gives the ecs backend a weight above 0; returns a line for the plan."""
    host = api_host(env, aws_root, registry)
    with _aws("read the shared API records"):
        route53 = factory("route53", region)
        zone_id = _hosted_zone_id(route53, host)
        if zone_id is None:
            return "front check: no hosted zone for the shared API host, so no ecs record"
        masker.mask(zone_id, always=True)
        weight = _ecs_weight(route53, zone_id, host)
    if weight is None:
        return "front check: no ecs record in shared-resources (weight is not an issue)"
    if weight > 0:
        raise ScriptError(
            f"refusing: shared-resources still gives the ecs backend weight {weight} in {env}. "
            "Set API_WEIGHT_ECS to 0, deploy shared-resources and run this again"
        )
    return "front check: shared-resources gives the ecs backend weight 0"


# --------------------------------------------------------------------------------------------------
# Foundation outputs, NAT and bucket
# --------------------------------------------------------------------------------------------------


def read_foundation(cfn: Any, root: _Root, masker: Masker) -> Foundation | None:
    """The outputs the destroy needs, masked on reading; None when the foundation root does not exist."""
    if stack_status(cfn, root.stack_name) is None:
        return None
    outputs = read_outputs(cfn, root, (), masker)
    return Foundation(
        vpc_id=outputs.get("VpcId", ""),
        scheduler=outputs.get("NatSchedulerFunctionName", ""),
        bucket=outputs.get("IngestBucketName", ""),
    )


def live_nat_count(ec2: Any, vpc_id: str) -> int:
    with _aws("read the NAT gateways"):
        gateways = ec2.describe_nat_gateways(
            Filter=[{"Name": "vpc-id", "Values": [vpc_id]}, {"Name": "state", "Values": LIVE_NAT_STATES}]
        )
    return len(gateways.get("NatGateways", []))


def associated_addresses(ec2: Any, repository: str, env: str) -> int:
    """How many Elastic IPs of this repository and environment are still associated with something."""
    with _aws("read the Elastic IPs"):
        page = ec2.describe_addresses(
            Filters=[{"Name": "tag:repo-name", "Values": [repository]}, {"Name": "tag:env-type", "Values": [env]}]
        )
    return sum(1 for address in page.get("Addresses", []) if address.get("AssociationId"))


def _poll(done: Callable[[], bool], sleep: Sleep, failure: str) -> None:
    for _ in range(NAT_MAX_POLLS):
        if done():
            return
        sleep(NAT_POLL_SECONDS)
    raise ScriptError(failure)


def nat_off(
    lambda_client: Any, ec2: Any, found: Foundation, repository: str, env: str, sleep: Sleep, emit: Emit
) -> None:
    """Turn the NAT off, wait until the gateway is deleted and check that its Elastic IP is released."""
    with _aws("invoke the NAT scheduler"):
        response = lambda_client.invoke(
            FunctionName=found.scheduler,
            InvocationType="RequestResponse",
            Payload=json.dumps({"action": "off"}).encode("utf-8"),
        )
    if response.get("FunctionError"):
        raise ScriptError(f"the NAT scheduler returned an error ({response['FunctionError']})")
    emit("NAT scheduler invoked with action 'off'")
    _poll(lambda: live_nat_count(ec2, found.vpc_id) == 0, sleep, "timed out waiting for the NAT gateway to be deleted")
    emit("NAT gateway deleted")
    _poll(
        lambda: associated_addresses(ec2, repository, env) == 0,
        sleep,
        "the NAT Elastic IP is still associated: it was not released",
    )
    emit("NAT Elastic IP released")


def empty_bucket(s3: Any, bucket: str, emit: Emit) -> None:
    """Delete every object version and delete marker of the bucket; a bucket that is gone is fine."""
    removed = 0
    for _ in range(MAX_EMPTY_PASSES):
        try:
            page = s3.list_object_versions(Bucket=bucket, MaxKeys=BUCKET_BATCH)
            items = [
                {"Key": item["Key"], "VersionId": item["VersionId"]}
                for item in (*page.get("Versions", []), *page.get("DeleteMarkers", []))
            ]
            if not items:
                emit(f"ingestion bucket empty ({removed} versions and markers removed)")
                return
            result = s3.delete_objects(Bucket=bucket, Delete={"Objects": items, "Quiet": True})
        except ClientError as exc:
            if error_code(exc) == "NoSuchBucket":
                emit("ingestion bucket does not exist")
                return
            raise ScriptError(f"cannot empty the ingestion bucket: {aws_error(exc)}") from exc
        except BotoCoreError as exc:
            raise ScriptError(f"cannot empty the ingestion bucket: {aws_error(exc)}") from exc
        if result.get("Errors"):
            raise ScriptError(f"{len(result['Errors'])} object versions could not be deleted from the ingestion bucket")
        removed += len(items)
    raise ScriptError("the ingestion bucket still holds objects after the maximum number of passes")


# --------------------------------------------------------------------------------------------------
# Stacks, GuardDuty blockers and secrets
# --------------------------------------------------------------------------------------------------


def delete_root(cfn: Any, name: str, kind: str, sleep: Sleep, emit: Emit) -> None:
    """Delete one root stack and wait; a root that does not exist is skipped."""
    if stack_status(cfn, name) is None:
        emit(f"{kind} root does not exist, nothing to delete")
        return
    with _aws(f"delete the {kind} root"):
        cfn.delete_stack(StackName=name)
    try:
        wait_stack(cfn, name, sleep, DELETED)
    except ScriptError as exc:
        raise ScriptError(f"the {kind} root was not deleted: {exc}") from exc
    emit(f"{kind} root deleted")


def guardduty_blockers(ec2: Any, vpc_id: str) -> str:
    """A sentence naming the GuardDuty-managed endpoints and groups of the VPC, or an empty string."""
    guard_filters = [{"Name": "vpc-id", "Values": [vpc_id]}, {"Name": "tag:GuardDutyManaged", "Values": ["true"]}]
    with _aws("read the GuardDuty-managed network resources"):
        endpoints = ec2.describe_vpc_endpoints(Filters=guard_filters).get("VpcEndpoints", [])
        groups = ec2.describe_security_groups(Filters=guard_filters).get("SecurityGroups", [])
    if not endpoints and not groups:
        return ""
    return (
        f"blocking: GuardDuty added {len(endpoints)} VPC endpoint(s) and {len(groups)} security group(s) to the VPC; "
        "they keep the VPC from being deleted. Remove them (or turn off GuardDuty runtime monitoring "
        "automated agent management) and run the destroy again"
    )


def delete_foundation_if_app_gone(cfn: Any, *, app_name: str, foundation_name: str, sleep: Sleep, emit: Emit) -> None:
    """Refuse to delete the foundation root while the app root exists (design A1)."""
    if stack_status(cfn, app_name) is not None:
        raise ScriptError("refusing to delete the foundation root: the app root still exists")
    delete_root(cfn, foundation_name, "foundation", sleep, emit)


def force_delete_pending_secrets(secrets: Any, names: Sequence[str], emit: Emit) -> None:
    """Delete without recovery the named secrets that are pending deletion; report live ones, never delete them."""
    deleted = live = 0
    with _aws("list the secrets"):
        for name in names:
            page = secrets.list_secrets(IncludePlannedDeletion=True, Filters=[{"Key": "name", "Values": [name]}])
            for item in page.get("SecretList", []):
                if item.get("Name") != name:
                    continue
                if item.get("DeletedDate"):
                    secrets.delete_secret(SecretId=name, ForceDeleteWithoutRecovery=True)
                    deleted += 1
                else:
                    live += 1
    emit(f"{deleted} secret(s) pending deletion were deleted without recovery")
    if live:
        emit(f"{live} dev secret(s) still exists and was not deleted: the leftover check will list it")


# --------------------------------------------------------------------------------------------------
# Plan and destroy
# --------------------------------------------------------------------------------------------------


def _plan(
    env: str,
    registry: Mapping[str, Any],
    names: tuple[str, str],
    found: Foundation | None,
    factory: ClientFactory,
    region: str,
    emit: Emit,
) -> list[str]:
    lines = [f"Destroy plan for {env}: nothing is changed in this mode"]
    cfn = factory("cloudformation", region)
    for kind, name in zip(("app", "foundation"), names, strict=True):
        lines.append(f"{kind} root: {'exists, would be deleted' if stack_status(cfn, name) else 'does not exist'}")
    if found and found.vpc_id:
        ec2 = factory("ec2", region)
        lines.append(f"NAT gateways live (would be turned off and awaited): {live_nat_count(ec2, found.vpc_id)}")
        blockers = guardduty_blockers(ec2, found.vpc_id)
        lines.append(blockers or "no GuardDuty-managed endpoint or security group in the VPC")
    if found and found.bucket:
        lines.append("the ingestion bucket would be emptied, every version")
    secrets = ((registry.get("mustNotExist") or {}).get(env) or {}).get("secrets", [])
    lines.append(f"{len(secrets)} dev secret name(s) would be force-deleted if pending deletion")
    for line in lines:
        emit(line)
    return lines


def destroy(
    env: str,
    *,
    mode: str,
    region: str,
    factory: ClientFactory,
    emit: Emit,
    sleep: Sleep,
    masker: Masker,
    aws_root: Path = AWS_ROOT,
) -> DestroyResult:
    """Plan or run the destroy of the dev environment."""
    if env != DESTROYABLE_ENV:
        raise ScriptError(f"refusing: only {DESTROYABLE_ENV} can be destroyed")
    if mode not in MODES:
        raise ScriptError(f"unknown mode '{mode}' (expected one of {', '.join(MODES)})")
    registry = read_registry(aws_root)
    entry = environment_entry(registry, env)
    app_name, foundation_name = (str(entry["rootStacks"][kind]) for kind in ("app", "foundation"))
    repository = str(registry["repository"])
    emit(check_backend_weight(env, factory, region, masker, aws_root, registry))
    cfn = factory("cloudformation", region)
    found = read_foundation(cfn, _Root(env, "foundation", foundation_name, region), masker)
    if mode == "plan":
        return DestroyResult(_plan(env, registry, (app_name, foundation_name), found, factory, region, emit))
    ec2 = factory("ec2", region)
    if found and found.scheduler and found.vpc_id:
        nat_off(factory("lambda", region), ec2, found, repository, env, sleep, emit)
    else:
        emit("NAT step skipped: the foundation root has no VPC or scheduler output")
    if found and found.bucket:
        empty_bucket(factory("s3", region), found.bucket, emit)
    delete_root(cfn, app_name, "app", sleep, emit)
    if found and found.vpc_id:
        blockers = guardduty_blockers(ec2, found.vpc_id)
        if blockers:
            raise ScriptError(blockers)
    delete_foundation_if_app_gone(cfn, app_name=app_name, foundation_name=foundation_name, sleep=sleep, emit=emit)
    names = ((registry.get("mustNotExist") or {}).get(env) or {}).get("secrets", [])
    force_delete_pending_secrets(factory("secretsmanager", region), names, emit)
    return DestroyResult(["Destroy of dev finished; run the leftover check next"], executed=True)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    factory: ClientFactory | None = None,
    sleep: Sleep = time.sleep,
    aws_root: Path = AWS_ROOT,
    emit: Emit = print_line,
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--env", required=True)
    parser.add_argument("--mode", choices=MODES, default="plan")
    parser.add_argument("--profile")
    args = parser.parse_args(argv)
    variables = os.environ if environ is None else environ
    masker = Masker(emit)
    try:
        entry = environment_entry(read_registry(aws_root), args.env) if args.env == DESTROYABLE_ENV else {}
        region = variables.get("AWS_REGION", "").strip()
        if entry and region != entry["region"]:
            raise ScriptError("region mismatch: AWS_REGION differs from the registry region")
        result = destroy(
            args.env,
            mode=args.mode,
            region=region,
            factory=factory or make_client_factory(args.profile),
            emit=emit,
            sleep=sleep,
            masker=masker,
            aws_root=aws_root,
        )
        append_lines(variables.get("GITHUB_STEP_SUMMARY"), [redact(masker.scrub(line)) for line in result.summary])
    except ScriptError as exc:
        print(f"refused: {redact(masker.scrub(str(exc)))}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        # Safety net: the message and arguments of these errors can hold ARNs, account ids or bucket names.
        print(f"failed: unexpected {type(exc).__name__} in the destroy", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
