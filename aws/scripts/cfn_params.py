"""Assembly of the parameters and stack tags of one root stack.

Static values and tags come from `cloudformation/parameters/<env>-us-east-2.json`, one file for every root:
each root receives only the keys its template declares (CloudFormation refuses an undeclared key). Run-time
values come from the environment (`SUPPORT_EMAIL`, `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID`,
`DATA_STORE`) or from the caller (image tags). The app root also receives the outputs of the other roots as typed
parameters (same names; those of the data store not in use arrive empty), the
regional web ACL ARN of prod (SSM name in the registry) and the SSM name of the ALB access-logs bucket. The
history and postgres roots receive the file values and the outputs they declare; the root that declares
`MigrationImageTag` also receives that tag.

Every value that holds an id or an address is masked before it is used. Every refusal names a variable, a
parameter or an error code, never a value.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from iac_common import (
    AWS_ROOT,
    ClientFactory,
    ScriptError,
    environment_entry,
    error_code,
    load_template,
    read_json_object,
    read_registry,
    root_names,
)
from mask import Masker

COGNITO_VALUES = {"COGNITO_USER_POOL_ID": "CognitoUserPoolId", "COGNITO_APP_CLIENT_ID": "CognitoAppClientId"}
EXAMPLE_ALERT_ADDRESS = "alerts-dev@example.com"
REQUIRED_TAGS = ("team-owner", "project-name", "app-name", "repo-name", "env-type")
WEB_ACL_ARN = re.compile(r"^arn:aws:wafv2:us-east-2:[0-9]{12}:regional/webacl/.+$")
IMAGE_TAG = re.compile(r"^[A-Za-z0-9._-]+$")
MIGRATION_TAG = re.compile(r"^migrate-[A-Za-z0-9._-]+$")
DATA_STORES = ("postgres", "dynamodb")
# App parameters that only one data store fills. The table name is not here: dev passes it in both modes.
STORE_PARAMETERS = {
    "postgres": (
        "DbEndpointAddress",
        "DbPort",
        "DbName",
        "AppSecretArn",
        "RedisEndpointAddress",
        "RedisPort",
    ),
    "dynamodb": ("HistoryTableArn", "HistoryKmsKeyArn"),
}
NO_WAF_SUMMARY = "prod without WAF (ALB-WAF-PROD)"
NO_ALERTS_SUMMARY = "SUPPORT_EMAIL is empty: no alert subscription"
ALB_LOGS_OFF_SUMMARY = "ALB access logs off (ALB-LOGS-OFF)"


@dataclass(frozen=True)
class Assembly:
    """Parameters and tags for a root change set, and lines for the job summary (never values)."""

    parameters: dict[str, str]
    tags: dict[str, str]
    summary: list[str]


def data_store(environ: Mapping[str, str], env: str) -> str:
    """The data store of `DATA_STORE` (postgres when unset); dynamodb exists in dev only."""
    store = environ.get("DATA_STORE", "").strip() or "postgres"
    if store not in DATA_STORES:
        raise ScriptError(f"DATA_STORE must be one of {', '.join(DATA_STORES)}")
    if store == "dynamodb" and env != "dev":
        raise ScriptError("DATA_STORE=dynamodb is only available for dev")
    return store


def declared_parameters(template: Path) -> dict[str, bool]:
    """Parameter name -> True when the template gives it a default, for every parameter the root declares."""
    parameters = load_template(template).get("Parameters") or {}
    return {str(name): isinstance(spec, dict) and "Default" in spec for name, spec in parameters.items()}


def _samconfig_region(root: Path, env: str) -> str:
    try:
        data = tomllib.loads((root / "samconfig.toml").read_text(encoding="utf-8"))
        return str(data[env]["global"]["parameters"]["region"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ScriptError(f"cannot read the region of {env} from samconfig.toml") from exc


def _check_region(environ: Mapping[str, str], root: Path, env: str, stripped: str) -> None:
    runner_region = environ.get("AWS_REGION", "").strip()
    if not runner_region:
        raise ScriptError("AWS_REGION is empty")
    if runner_region != _samconfig_region(root, env):
        raise ScriptError("region mismatch: AWS_REGION differs from the samconfig.toml region")
    if runner_region.replace("-", "") != stripped:
        raise ScriptError("region mismatch: AWS_REGION differs from StrippedRegion")


def _tags(parameter_file: Mapping[str, Any], env: str) -> dict[str, str]:
    tags = parameter_file.get("Tags")
    if not isinstance(tags, dict):
        raise ScriptError("the parameter file has no Tags object")
    missing = [name for name in REQUIRED_TAGS if not tags.get(name)]
    if missing:
        raise ScriptError(f"missing tags: {', '.join(missing)}")
    if tags["env-type"] != env:
        raise ScriptError(f"tag env-type must be {env}")
    return {name: str(value) for name, value in tags.items()}


def _web_acl_arn(
    env: str, registry: Mapping[str, Any], factory: ClientFactory, masker: Masker, region: str
) -> tuple[str, list[str]]:
    """The regional web ACL ARN of prod, or empty (with a summary line) when none is published."""
    if env != "prod":
        return "", []
    name = (registry.get("webAclArnParameter") or {}).get("prod") or ""
    if not name:
        return "", [NO_WAF_SUMMARY]
    try:
        value = str(factory("ssm", region).get_parameter(Name=name)["Parameter"]["Value"])
    except ClientError as exc:
        if error_code(exc) == "ParameterNotFound":
            return "", [NO_WAF_SUMMARY]
        raise ScriptError(f"cannot read WebAclArn: {error_code(exc) or 'ClientError'}") from exc
    except (BotoCoreError, KeyError) as exc:
        raise ScriptError(f"cannot read WebAclArn: {type(exc).__name__}") from exc
    masker.mask(value, always=True)
    if not WEB_ACL_ARN.match(value):
        raise ScriptError("WebAclArn is not a regional web ACL ARN of us-east-2")
    return value, []


def _foundation_runtime(env: str, environ: Mapping[str, str], masker: Masker) -> tuple[dict[str, str], list[str]]:
    email = environ.get("SUPPORT_EMAIL", "").strip()
    masker.mask(email, always=True)
    if not email and env == "prod":
        # Fail closed: prod must never be deployed with an alerts topic nobody receives.
        raise ScriptError("SUPPORT_EMAIL is empty: prod requires an alert subscriber")
    if email.casefold() == EXAMPLE_ALERT_ADDRESS:
        raise ScriptError("SUPPORT_EMAIL is the example alert address of the template")
    return {"AlertEmail": email}, ([] if email else [NO_ALERTS_SUMMARY])


def _app_runtime(
    env: str,
    *,
    environ: Mapping[str, str],
    registry: Mapping[str, Any],
    factory: ClientFactory,
    masker: Masker,
    region: str,
    image_tag: str,
    outputs: Mapping[str, str] | None,
) -> tuple[dict[str, str], list[str]]:
    if not IMAGE_TAG.match(image_tag):
        raise ScriptError("IMAGE_TAG is empty or malformed")
    if not outputs:
        raise ScriptError("the foundation outputs are not available: the foundation stack does not exist yet")
    values = {parameter: environ.get(variable, "").strip() for variable, parameter in COGNITO_VALUES.items()}
    masker.mask_many(values.values(), always=True)
    missing = [variable for variable, parameter in COGNITO_VALUES.items() if not values[parameter]]
    if missing:
        raise ScriptError(f"empty or missing: {', '.join(missing)}")
    web_acl, summary = _web_acl_arn(env, registry, factory, masker, region)
    logs_name = str(registry.get("albAccessLogsBucketParameter") or "")
    if not logs_name:
        summary = [*summary, ALB_LOGS_OFF_SUMMARY]
    runtime = {
        "ImageTag": image_tag,
        **values,
        "WebAclArn": web_acl,
        "AlbAccessLogsBucketSsmName": logs_name,
    }
    return runtime, summary


def assemble(
    env: str,
    root: str,
    *,
    environ: Mapping[str, str],
    factory: ClientFactory,
    masker: Masker,
    image_tag: str = "",
    migration_tag: str = "",
    outputs: Mapping[str, str] | None = None,
    aws_root: Path = AWS_ROOT,
) -> Assembly:
    """Validate the run-time inputs and return the parameters and tags of one root of one environment."""
    # Masks first: whatever happens next, no later line can leak these values.
    masker.mask_many((environ.get(variable, "") for variable in (*COGNITO_VALUES, "SUPPORT_EMAIL")), always=True)
    registry = read_registry(aws_root)
    entry = environment_entry(registry, env)
    if root not in root_names(entry):
        raise ScriptError(f"unknown root '{root}' (expected one of {', '.join(root_names(entry))})")
    cloudformation = aws_root / "cloudformation"
    parameter_file = read_json_object(cloudformation / str(entry["parameters"]), "parameter file")
    file_parameters = parameter_file.get("Parameters")
    if not isinstance(file_parameters, dict):
        raise ScriptError("the parameter file has no Parameters object")
    _check_region(environ, cloudformation, env, str(file_parameters.get("StrippedRegion")))
    tags = _tags(parameter_file, env)
    template = cloudformation / str((registry.get("roots") or {}).get(root, {}).get("template", ""))
    declared = declared_parameters(template)

    handed = {name: value for name, value in (outputs or {}).items() if name in declared}
    if root == "foundation":
        runtime, summary = _foundation_runtime(env, environ, masker)
        handed = {}
    elif root == "app":
        store = data_store(environ, env)
        runtime, summary = _app_runtime(
            env,
            environ=environ,
            registry=registry,
            factory=factory,
            masker=masker,
            region=str(entry["region"]),
            image_tag=image_tag,
            outputs=outputs,
        )
        unused = (name for other, names in STORE_PARAMETERS.items() if other != store for name in names)
        runtime |= dict.fromkeys(unused, "") | {"DataStore": store}
    else:
        runtime, summary = {}, []
    if "MigrationImageTag" in declared:
        if not MIGRATION_TAG.match(migration_tag):
            raise ScriptError("the migration image tag is empty or malformed")
        runtime["MigrationImageTag"] = migration_tag
    masker.mask_outputs(handed)

    parameters = {name: str(value) for name, value in file_parameters.items() if name in declared}
    parameters.update(handed)
    parameters.update({name: value for name, value in runtime.items() if name in declared})
    absent = sorted(name for name, has_default in declared.items() if name not in parameters and not has_default)
    if absent:
        raise ScriptError(f"parameters without a value for {root}: {', '.join(absent)}")
    return Assembly(parameters=parameters, tags=tags, summary=summary)
