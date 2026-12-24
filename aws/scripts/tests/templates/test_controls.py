"""Control tests for the CloudFormation templates.

Each check is a small function that returns a list of violations. Every check is tested twice: on the real
templates (no violation) and on a seeded violation under ``fixtures/templates/controls`` (at least one
violation). Offline only.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

Template = dict[str, Any]
Loader = Callable[[str | Path], Template]

MANDATORY_TAGS = ("team-owner", "project-name", "app-name", "repo-name", "env-type")
TAG_PARAMETERS = {
    "TagTeamOwner": "team-owner",
    "TagProjectName": "project-name",
    "TagAppName": "app-name",
    "TagRepoName": "repo-name",
}
FORBIDDEN_TYPE_PATTERNS = (
    r"AWS::WAFv2::WebACL",
    r"AWS::WAFv2::LoggingConfiguration",
    r"AWS::Backup::.*",
    r"AWS::ApiGateway::Account",
    r"AWS::CloudTrail::.*",
    r"AWS::Config::.*",
    r"AWS::GuardDuty::.*",
    r"AWS::SecurityHub::.*",
    r"AWS::AccessAnalyzer::.*",
    r"AWS::Macie::.*",
    r"AWS::Budgets::.*",
    r"AWS::Route53::.*",
    r"AWS::CertificateManager::.*",
    r"AWS::Cognito::.*",
    r"AWS::IAM::OIDCProvider",
    r"AWS::IAM::ManagedPolicy",
    r"AWS::RAM::.*",
)
# The ingestion bucket is the only bucket this repository creates (one logical id per environment kind).
ALLOWED_BUCKET_IDS = frozenset({"IngestBucketDev", "IngestBucketProd"})
NAME_KEYS = frozenset(
    {
        "RoleName",
        "FunctionName",
        "QueueName",
        "TopicName",
        "AliasName",
        "LogGroupName",
        "AlarmName",
        "Name",
        "RepositoryName",
        "ClusterName",
        "ServiceName",
        "Family",
        "BucketName",
        "DBInstanceIdentifier",
        "ReplicationGroupId",
        "DBSubnetGroupName",
        "CacheSubnetGroupName",
        "DBParameterGroupName",
    }
)
# (development id, production id, development policy, production policy) per nested template.
RETAIN_PAIRS: dict[str, list[tuple[str, str, str, str]]] = {
    "security": [
        ("KeyDev", "KeyProd", "Delete", "Retain"),
        ("KeyAliasDev", "KeyAliasProd", "Delete", "Retain"),
    ],
    "storage": [("IngestBucketDev", "IngestBucketProd", "Delete", "Retain")],
    "rotation": [("AppSecretDev", "AppSecretProd", "Delete", "Retain")],
    "database": [("DbInstanceDev", "DbInstanceProd", "Delete", "Snapshot")],
}
FOUNDATION_PROTECTED = ("SecurityStack", "StorageStack", "KeyProd", "KeyAliasProd", "IngestBucketProd")
POSTGRES_PROTECTED = ("DatabaseStack", "RotationStack", "DbInstanceProd", "AppSecretProd")
APP_PROTECTED = ("EdgeStack", "LoadBalancer")
SERVICES = ("add", "sub", "mul", "div", "history")
USAGE_SERVICES = ("rds", "secretsmanager", "s3", "ecr", "sns", "sqs")
PRODUCER_SERVICES = ("cloudwatch.amazonaws.com", "events.amazonaws.com", "scheduler.amazonaws.com")
SECRET_NAME = re.compile(r"PASSWORD|TOKEN|SECRET_VALUE|CONNECTION_STRING|DATABASE_URL|SECRET_JSON", re.IGNORECASE)
SENSITIVE_WILDCARD = re.compile(r"^(\*|(kms|secretsmanager|iam|sts):\*)$")


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _resources(template: Template, resource_type: str | None = None) -> Iterator[tuple[str, dict[str, Any]]]:
    for logical_id, body in (template.get("Resources") or {}).items():
        if isinstance(body, dict) and (resource_type is None or body.get("Type") == resource_type):
            yield logical_id, body


def _props(body: dict[str, Any]) -> dict[str, Any]:
    return body.get("Properties") or {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _statements(policy: dict[str, Any]) -> list[dict[str, Any]]:
    """Statements of a policy; both branches of an Fn::If statement count."""
    found: list[dict[str, Any]] = []
    for item in _as_list(policy.get("Statement")):
        if isinstance(item, dict) and "Fn::If" in item:
            found += [b for b in item["Fn::If"][1:] if isinstance(b, dict) and "Effect" in b]
        elif isinstance(item, dict):
            found.append(item)
    return found


def _role_statements(role: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for policy in _as_list(_props(role).get("Policies")):
        found.extend(_statements((policy or {}).get("PolicyDocument") or {}))
    return found


def _ref(value: Any) -> str | None:
    if isinstance(value, dict) and set(value) == {"Ref"}:
        return str(value["Ref"])
    return None


def _is_ref(node: Any, name: str) -> bool:
    return isinstance(node, dict) and node == {"Ref": name}


def _text(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


# --------------------------------------------------------------------------
# Checks (each returns a list of violations)
# --------------------------------------------------------------------------


def role_violations(template: Template) -> list[str]:
    """Roles: boundary, one inline policy, 1 h sessions, trust with SourceAccount, no sensitive wildcard."""
    problems: list[str] = []
    for lid, body in _resources(template, "AWS::IAM::Role"):
        props = _props(body)
        if "PermissionsBoundaryName" not in _text(props.get("PermissionsBoundary")):
            problems.append(f"{lid}: role without the baseline PermissionsBoundary")
        if props.get("MaxSessionDuration") != 3600:
            problems.append(f"{lid}: MaxSessionDuration is not 3600")
        if props.get("ManagedPolicyArns"):
            problems.append(f"{lid}: managed policies are not allowed")
        if len(_as_list(props.get("Policies"))) != 1:
            problems.append(f"{lid}: not exactly one inline policy")
        for statement in _statements(props.get("AssumeRolePolicyDocument") or {}):
            service = (statement.get("Principal") or {}).get("Service")
            if service and "aws:SourceAccount" not in _text(statement.get("Condition")):
                problems.append(f"{lid}: trust of {service} without aws:SourceAccount")
        for statement in _role_statements(body):
            actions = [str(a) for a in _as_list(statement.get("Action"))]
            if statement.get("Effect") != "Allow":
                problems.append(f"{lid}: statement {statement.get('Sid')} is not an Allow")
            problems += [f"{lid}: wildcard action {a}" for a in actions if SENSITIVE_WILDCARD.match(a)]
            sensitive = [a for a in actions if a.split(":")[0] in {"kms", "secretsmanager", "iam", "sts"}]
            if (
                "*" in _as_list(statement.get("Resource"))
                and sensitive != ["secretsmanager:GetRandomPassword"]
                and sensitive
            ):
                problems.append(f"{lid}: {sensitive} on a wildcard resource")
    # With an explicit Role, SAM ignores PermissionsBoundary on the function: it must name its role.
    for lid, body in _resources(template, "AWS::Serverless::Function"):
        role = _props(body).get("Role")
        target = _as_list((role or {}).get("Fn::GetAtt"))[:1] if isinstance(role, dict) else []
        if not target or (template.get("Resources") or {}).get(target[0], {}).get("Type") != "AWS::IAM::Role":
            problems.append(f"{lid}: function without an explicit Role")
    return problems


def tag_violations(
    parameter_files: dict[str, dict[str, Any]], repo_name: str, tag_parameters: dict[str, str] = TAG_PARAMETERS
) -> list[str]:
    """Five tags per file, repo-name = repository, env-type = EnvironmentType, Tag* parameters = the tags."""
    problems: list[str] = []
    for env, content in sorted(parameter_files.items()):
        tags = content.get("Tags") or {}
        params = content.get("Parameters") or {}
        for tag in MANDATORY_TAGS:
            if not str(tags.get(tag, "")).strip():
                problems.append(f"{env}: tag {tag} missing or empty")
        if tags.get("repo-name") and tags["repo-name"] != repo_name:
            problems.append(f"{env}: repo-name is not the repository name")
        if tags.get("env-type") != params.get("EnvironmentType"):
            problems.append(f"{env}: env-type differs from EnvironmentType")
        for parameter, tag in tag_parameters.items():
            if parameter not in params:
                problems.append(f"{env}: parameter {parameter} is missing")
            elif params[parameter] != tags.get(tag):
                problems.append(f"{env}: parameter {parameter} differs from the tag {tag}")
        problems += [
            f"{env}: {n} is not a known Tag parameter"
            for n in params
            if n.startswith("Tag") and n not in tag_parameters
        ]
    return problems


def tag_declaration_violations(foundation: Template, app: Template) -> list[str]:
    """The foundation root declares the four Tag parameters (the NAT function tags its gateway); the app root one."""
    problems: list[str] = []
    for root_name, template, wanted in (
        ("root-foundation", foundation, tuple(TAG_PARAMETERS)),
        ("root-app", app, ("TagRepoName",)),
    ):
        for name in wanted:
            spec = (template.get("Parameters") or {}).get(name)
            if spec is None:
                problems.append(f"{root_name}: {name} is not declared")
            elif spec.get("Type") != "String" or spec.get("MinLength") != 1:
                problems.append(f"{root_name}: {name} is not a non-empty String")
    return problems


def forbidden_type_violations(templates: dict[str, Template]) -> list[str]:
    """No resource of a type that the account baseline or add-ons own; one bucket only."""
    patterns = [re.compile(f"^{p}$") for p in FORBIDDEN_TYPE_PATTERNS]
    problems: list[str] = []
    for name, template in sorted(templates.items()):
        for lid, body in _resources(template):
            resource_type = str(body.get("Type"))
            if any(p.match(resource_type) for p in patterns):
                problems.append(f"{name}: {lid} has forbidden type {resource_type}")
            if resource_type == "AWS::S3::Bucket" and lid not in ALLOWED_BUCKET_IDS:
                problems.append(f"{name}: bucket {lid} is not the ingestion bucket")
    return problems


def alert_email_violations(templates: dict[str, Template]) -> list[str]:
    """AlertEmail is NoEcho with an empty default in every template that declares it, and in both roots' chain."""
    problems: list[str] = []
    for name, template in sorted(templates.items()):
        spec = (template.get("Parameters") or {}).get("AlertEmail")
        if spec is None:
            problems.append(f"{name}: AlertEmail is not declared")
            continue
        if spec.get("NoEcho") is not True:
            problems.append(f"{name}: AlertEmail is not NoEcho")
        if spec.get("Default") != "":
            problems.append(f"{name}: AlertEmail does not default to empty (no subscription)")
    return problems


def alert_email_wiring_violations(root: Template, parameter_files: dict[str, dict[str, Any]]) -> list[str]:
    """The root hands AlertEmail to the security stack as received; no parameter file holds it."""
    problems: list[str] = []
    stack = (root.get("Resources") or {}).get("SecurityStack") or {}
    if (_props(stack).get("Parameters") or {}).get("AlertEmail") != {"Ref": "AlertEmail"}:
        problems.append("SecurityStack: the root does not pass AlertEmail as received")
    problems += [
        f"{env}: AlertEmail is in the parameter file"
        for env, f in sorted(parameter_files.items())
        if "AlertEmail" in (f.get("Parameters") or {})
    ]
    return problems


def name_violations(templates: dict[str, Template]) -> list[str]:
    """Every built name has the ecs segment (the backend name of the family)."""
    problems: list[str] = []
    for name, template in sorted(templates.items()):
        for lid, body in _resources(template):
            props = _props(body)
            names = [
                (key, props[key])
                for key in NAME_KEYS
                if key in props
                and not (
                    isinstance(props[key], dict) and set(props[key]) <= {"Ref", "Fn::GetAtt"}
                )  # a reference, not a name
                and (key != "Family" or body.get("Type") == "AWS::ECS::TaskDefinition")
                and (key != "ServiceName" or body.get("Type") == "AWS::ECS::Service")
            ]
            for policy in _as_list(props.get("Policies")) if body.get("Type") == "AWS::IAM::Role" else []:
                names.append(("PolicyName", policy.get("PolicyName")))
            names += [
                ("Tag Name", t.get("Value"))
                for t in _as_list(props.get("Tags"))
                if isinstance(t, dict) and t.get("Key") == "Name"
            ]
            for key, value in names:
                if not re.search(r"-ecs-|/ecs/", _text(value)):
                    problems.append(f"{name}: {lid}.{key} has no ecs segment")
    return problems


def retain_violations(template: Template, pairs: list[tuple[str, str, str, str]]) -> list[str]:
    """Twin logical ids: Delete in dev, Retain (Snapshot for the database) in prod, by condition."""
    problems: list[str] = []
    resources = template.get("Resources") or {}
    for dev_id, prod_id, dev_policy, prod_policy in pairs:
        for lid, condition, policy in ((dev_id, "IsDev", dev_policy), (prod_id, "IsProd", prod_policy)):
            body = resources.get(lid)
            if body is None:
                problems.append(f"{lid}: twin resource missing")
                continue
            if body.get("Condition") != condition:
                problems.append(f"{lid}: Condition is not {condition}")
            for key in ("DeletionPolicy", "UpdateReplacePolicy"):
                if body.get(key) != policy:
                    problems.append(f"{lid}: {key} is not {policy}")
        if resources.get(dev_id, {}).get("Type") != resources.get(prod_id, {}).get("Type"):
            problems.append(f"{dev_id}/{prod_id}: twins have different types")
    return problems


def nested_policy_violations(root: Template) -> list[str]:
    """Nested stacks of a root state Delete explicitly (the data resources keep their own policy inside)."""
    return [
        f"{lid}: {key} is not Delete"
        for lid, body in _resources(root, "AWS::CloudFormation::Stack")
        for key in ("DeletionPolicy", "UpdateReplacePolicy")
        if body.get(key) != "Delete"
    ]


def stack_policy_violations(
    policy: dict[str, Any], protected: tuple[str, ...], actions: tuple[str, ...] = ("Update:Replace", "Update:Delete")
) -> list[str]:
    """Stack policy allows updates and denies the given actions on the protected logical ids."""
    problems: list[str] = []
    statements = _statements(policy)
    if not any(
        s.get("Effect") == "Allow" and "Update:*" in _as_list(s.get("Action")) and _as_list(s.get("Resource")) == ["*"]
        for s in statements
    ):
        problems.append("no statement allows Update:* on *")
    denied: set[str] = set()
    for statement in statements:
        if statement.get("Effect") == "Deny" and set(actions) <= set(_as_list(statement.get("Action"))):
            denied |= {str(r).removeprefix("LogicalResourceId/") for r in _as_list(statement.get("Resource"))}
    problems += [f"{name}: {' and '.join(actions)} not denied" for name in protected if name not in denied]
    for statement in statements:
        if statement.get("Effect") == "Deny" and "Update:Modify" in _as_list(statement.get("Action")):
            problems.append("a deny statement blocks Update:Modify (the stack could not be updated)")
    return problems


def policy_target_violations(
    stacks: dict[str, Any], templates: dict[str, Template], root_name: str, protected: tuple[str, ...]
) -> list[str]:
    """The registry applies the policy to the root and to each nested stack that holds a protected id."""
    problems: list[str] = []
    spec = stacks["roots"][root_name]
    applied = set(stacks.get("prodStackPolicies", {}).get(root_name, {}))
    if "root" not in applied:
        problems.append(f"{root_name}: the root has no prod stack policy")
    root = templates[Path(spec["template"]).stem]
    for entry in spec["nestedStacks"]:
        child = templates[Path(entry["template"]).stem]
        holds = [p for p in protected if p in (child.get("Resources") or {})]
        if holds and entry["logicalId"] not in applied:
            problems.append(f"{root_name}: {entry['logicalId']} holds {holds} but gets no stack policy")
    ids = set(root.get("Resources") or {}) | {
        lid
        for entry in spec["nestedStacks"]
        for lid in (templates[Path(entry["template"]).stem].get("Resources") or {})
    }
    problems += [f"{root_name}: protected id {p} exists in no template" for p in protected if p not in ids]
    return problems


def key_policy_violations(template: Template) -> list[str]:
    """Key policy: administration without kms:*, usage bounded by ViaService, bounded grants, producer statement."""
    keys = list(_resources(template, "AWS::KMS::Key"))
    if not keys:
        return ["no AWS::KMS::Key"]
    problems: list[str] = []
    for lid, body in keys:
        statements = _statements(_props(body).get("KeyPolicy") or {})
        usage = False
        producers: set[str] = set()
        for statement in statements:
            actions = [str(a) for a in _as_list(statement.get("Action"))]
            principal = statement.get("Principal") or {}
            condition = statement.get("Condition") or {}
            equals = condition.get("StringEquals") or {}
            if "kms:*" in actions:
                problems.append(f"{lid}: statement uses kms:*")
            if "AWS" in principal and "kms:Decrypt" in actions:
                via = {
                    re.sub(r"\..*", "", str(v["Fn::Sub"]))
                    for v in _as_list(equals.get("kms:ViaService"))
                    if "Fn::Sub" in v
                }
                if via == set(USAGE_SERVICES):
                    usage = True
                else:
                    problems.append(f"{lid}: usage statement ViaService is {sorted(via)}")
            if "AWS" in principal and "kms:CreateGrant" in actions:
                if (condition.get("Bool") or {}).get("kms:GrantIsForAWSResource") != "true":
                    problems.append(f"{lid}: CreateGrant without kms:GrantIsForAWSResource")
                if not equals.get("kms:ViaService"):
                    problems.append(f"{lid}: CreateGrant without kms:ViaService")
            services = [str(s) for s in _as_list(principal.get("Service"))]
            if services:
                # EventBridge supports no source condition on an encrypted topic: accepted for the dev key only.
                if "aws:SourceAccount" not in equals and (lid, services) != ("KeyDev", ["events.amazonaws.com"]):
                    problems.append(f"{lid}: service statement without aws:SourceAccount")
                if any(s.split(".")[0] in {"sns", "sqs", "logs"} for s in services):
                    problems.append(f"{lid}: service principal {services} not allowed")
                if {"kms:GenerateDataKey*", "kms:Decrypt"} <= set(actions):
                    producers |= set(services)
        if not usage:
            problems.append(f"{lid}: no usage statement for the account principal")
        if producers != set(PRODUCER_SERVICES):
            problems.append(f"{lid}: no producer statement for cloudwatch, events and scheduler")
    return problems


def nat_role_violations(template: Template) -> list[str]:
    """The NAT function creates and deletes only tagged gateways; its async paths have a dead-letter queue."""
    problems: list[str] = []
    statements = [s for _, role in _resources(template, "AWS::IAM::Role") for s in _role_statements(role)]

    def condition_keys(action: str, operator: str) -> set[str]:
        keys: set[str] = set()
        for statement in statements:
            if action in _as_list(statement.get("Action")):
                keys |= set((statement.get("Condition") or {}).get(operator) or {})
        return keys

    required_create = {f"aws:RequestTag/{tag}" for tag in ("Name", *MANDATORY_TAGS)}
    problems += [
        f"create: condition {k} missing"
        for k in sorted(required_create - condition_keys("ec2:CreateNatGateway", "StringEquals"))
    ]
    required_delete = {f"aws:ResourceTag/{tag}" for tag in ("Name", "env-type", "repo-name")}
    problems += [
        f"delete: condition {k} missing"
        for k in sorted(required_delete - condition_keys("ec2:DeleteNatGateway", "StringEquals"))
    ]
    if "ec2:CreateAction" not in condition_keys("ec2:CreateTags", "StringEquals"):
        problems.append("create tags: not bound to ec2:CreateAction")
    functions = list(_resources(template, "AWS::Serverless::Function"))
    if not functions:
        problems.append("no NAT function")
    for lid, body in functions:
        if (_props(body).get("DeadLetterQueue") or {}).get("Type") != "SQS":
            problems.append(f"{lid}: no DeadLetterQueue")
    schedules = list(_resources(template, "AWS::Scheduler::Schedule"))
    if len(schedules) != 2:
        problems.append("expected an off and an on schedule")
    for lid, body in schedules:
        target = _props(body).get("Target") or {}
        if not target.get("RetryPolicy") or not target.get("DeadLetterConfig"):
            problems.append(f"{lid}: no retry policy or dead-letter queue")
        if "ScheduleEnabled" not in _text(_props(body).get("State")):
            problems.append(f"{lid}: State does not follow NatScheduleEnabled")
    return problems


def nat_parameter_violations(parameter_files: dict[str, dict[str, Any]]) -> list[str]:
    """NatScheduleEnabled is false in prod (the NAT stays on) and true in dev."""
    expected = {"dev": "true", "prod": "false"}
    return [
        f"{env}: NatScheduleEnabled is not {value}"
        for env, value in expected.items()
        if (parameter_files.get(env, {}).get("Parameters") or {}).get("NatScheduleEnabled") != value
    ]


def _evaluate(node: Any, values: dict[str, str]) -> Any:
    if isinstance(node, list):
        return [_evaluate(n, values) for n in node]
    if isinstance(node, dict) and len(node) == 1:
        key, arg = next(iter(node.items()))
        if key == "Ref":
            return values[arg]
        args = _evaluate(arg, values)
        if key == "Fn::Equals":
            return args[0] == args[1]
        if key == "Fn::Not":
            return not args[0]
        if key == "Fn::Contains":
            return args[1] in args[0]
    return node


def rule_failures(template: Template, parameters: dict[str, Any], env: str) -> list[str]:
    """Evaluate every Rule of a root template against one parameter file."""
    values = {
        name: str(spec["Default"]) for name, spec in (template.get("Parameters") or {}).items() if "Default" in spec
    }
    values.update({k: str(v) for k, v in parameters.items() if k in (template.get("Parameters") or {})})
    failures: list[str] = []
    for rule, body in (template.get("Rules") or {}).items():
        condition = body.get("RuleCondition")
        if condition is not None and not _evaluate(condition, values):
            continue
        for assertion in body.get("Assertions") or []:
            if not _evaluate(assertion["Assert"], values):
                failures.append(f"{env}: {rule}: {assertion.get('AssertDescription')}")
    return failures


def resolve_store(node: Any, store: str) -> Any:
    """The template as CloudFormation reads it for one data store (the IsPostgres choices applied)."""
    if node == {"Ref": "AWS::NoValue"}:
        return None
    if isinstance(node, dict):
        if "Fn::If" in node and node["Fn::If"][0] == "IsPostgres":
            return resolve_store(node["Fn::If"][1 if store == "postgres" else 2], store)
        return {k: v for k, v in ((k, resolve_store(v, store)) for k, v in node.items()) if v is not None}
    if isinstance(node, list):
        return [v for v in (resolve_store(item, store) for item in node) if v is not None]
    return node


def rules_exist_violations(template: Template) -> list[str]:
    """Both roots keep ProdInvariants and DevInvariants conditioned on EnvironmentType."""
    problems: list[str] = []
    for rule, env in (("ProdInvariants", "prod"), ("DevInvariants", "dev")):
        body = (template.get("Rules") or {}).get(rule)
        condition = (body or {}).get("RuleCondition")
        if not body or condition != {"Fn::Equals": [{"Ref": "EnvironmentType"}, env]} or not body.get("Assertions"):
            problems.append(f"{rule}: missing, not conditioned on {env}, or without assertions")
    return problems


def _task_definitions(template: Template) -> list[tuple[str, dict[str, Any]]]:
    return list(_resources(template, "AWS::ECS::TaskDefinition"))


def task_definition_violations(template: Template) -> list[str]:
    """Fargate ARM64 tasks: read-only root, no privilege, non-blocking awslogs, no secret in the environment."""
    problems: list[str] = []
    for lid, body in _task_definitions(template):
        props = _props(body)
        if props.get("RequiresCompatibilities") != ["FARGATE"] or props.get("NetworkMode") != "awsvpc":
            problems.append(f"{lid}: not a Fargate awsvpc task")
        if (props.get("RuntimePlatform") or {}).get("CpuArchitecture") != "ARM64":
            problems.append(f"{lid}: not ARM64")
        for key in ("ExecutionRoleArn", "TaskRoleArn"):
            if key not in props:
                problems.append(f"{lid}: {key} missing")
        for container in _as_list(props.get("ContainerDefinitions")):
            where = f"{lid}/{container.get('Name')}"
            if container.get("Privileged") is not False:
                problems.append(f"{where}: Privileged is not false")
            if container.get("ReadonlyRootFilesystem") is not True:
                problems.append(f"{where}: root filesystem is not read-only")
            logs = container.get("LogConfiguration") or {}
            options = logs.get("Options") or {}
            if logs.get("LogDriver") != "awslogs":
                problems.append(f"{where}: log driver is not awslogs")
            if options.get("mode") != "non-blocking" or options.get("max-buffer-size") != "25m":
                problems.append(f"{where}: awslogs is not non-blocking with max-buffer-size 25m")
            problems += [
                f"{where}: environment variable {env.get('Name')} looks like a secret"
                for env in _as_list(container.get("Environment"))
                if SECRET_NAME.search(str(env.get("Name")))
            ]
            if container.get("Secrets"):
                problems.append(f"{where}: secrets are read by the task at run time, not injected")
    return problems


def service_violations(template: Template) -> list[str]:
    """Five explicit services behind their target groups, private, with circuit breaker and propagated tags."""
    problems: list[str] = []
    services = list(_resources(template, "AWS::ECS::Service"))
    names = sorted(_text(_props(b).get("ServiceName")).split("-ecs-")[-1].split("-${")[0] for _, b in services)
    if names != sorted(SERVICES):
        problems.append(f"services are {names}, expected {sorted(SERVICES)}")
    if len(list(_task_definitions(template))) != len(services):
        problems.append("not one task definition per service")
    if any(key.startswith("Fn::ForEach") for key in template.get("Resources", {})):
        problems.append("Fn::ForEach is not allowed")
    for lid, body in services:
        props = _props(body)
        breaker = (props.get("DeploymentConfiguration") or {}).get("DeploymentCircuitBreaker") or {}
        if breaker.get("Enable") is not True or breaker.get("Rollback") is not True:
            problems.append(f"{lid}: circuit breaker without rollback")
        if props.get("PropagateTags") not in {"SERVICE", "TASK_DEFINITION"}:
            problems.append(f"{lid}: PropagateTags missing")
        if ((props.get("NetworkConfiguration") or {}).get("AwsvpcConfiguration") or {}).get(
            "AssignPublicIp"
        ) != "DISABLED":
            problems.append(f"{lid}: AssignPublicIp is not DISABLED")
        if not props.get("LoadBalancers"):
            problems.append(f"{lid}: no load balancer target")
    for lid, body in _resources(template, "AWS::Logs::LogGroup"):
        if "KmsKeyId" in _props(body):
            problems.append(f"{lid}: log groups use the default CloudWatch encryption")
    return problems


def edge_violations(template: Template) -> list[str]:
    """Load balancer, listeners, target groups and the JWT rules of the five services."""
    problems: list[str] = []
    resources = template.get("Resources") or {}
    balancers = list(_resources(template, "AWS::ElasticLoadBalancingV2::LoadBalancer"))
    if len(balancers) != 1:
        return ["expected exactly one load balancer"]
    props = _props(balancers[0][1])
    if (
        props.get("Scheme") != "internet-facing"
        or props.get("Type") != "application"
        or props.get("IpAddressType") != "ipv4"
    ):
        problems.append("load balancer is not an internet-facing IPv4 application balancer")
    if not props.get("SecurityGroups"):
        problems.append("load balancer has no security group")
    attributes = {a["Key"]: a["Value"] for a in _as_list(props.get("LoadBalancerAttributes")) if "Key" in a}
    if attributes.get("routing.http.drop_invalid_header_fields.enabled") != "true":
        problems.append("invalid header fields are not dropped")
    if "deletion_protection.enabled" not in attributes:
        problems.append("deletion protection is not a parameter")
    conditional = [a for a in _as_list(props.get("LoadBalancerAttributes")) if "Fn::If" in a]
    logs = {
        a["Fn::If"][1].get("Key")
        for a in conditional
        if a["Fn::If"][0] == "HasAlbAccessLogs" and isinstance(a["Fn::If"][1], dict)
    }
    if logs != {"access_logs.s3.enabled", "access_logs.s3.bucket", "access_logs.s3.prefix"}:
        problems.append("access log attributes are not conditional on HasAlbAccessLogs")
    if "resolve:ssm" not in _text(conditional):
        problems.append("access log bucket is not an SSM dynamic reference")
    parameters = template.get("Parameters") or {}
    for name in ("WebAclArn", "AlbAccessLogsBucketSsmName"):
        if (parameters.get(name) or {}).get("Default") != "":
            problems.append(f"{name} does not default to empty")
    if resources.get("WebAclAssociation", {}).get("Condition") != "HasWebAcl":
        problems.append("the web ACL association is not conditional on HasWebAcl")

    listeners = {
        _props(b).get("Port"): _props(b) for _, b in _resources(template, "AWS::ElasticLoadBalancingV2::Listener")
    }
    https = listeners.get(443) or {}
    if https.get("Protocol") != "HTTPS" or not re.match(
        r"^ELBSecurityPolicy-TLS13-1-[23]-", str(https.get("SslPolicy"))
    ):
        problems.append("the 443 listener is not HTTPS with a TLS 1.3 policy")
    if not https.get("Certificates"):
        problems.append("the 443 listener has no certificate")
    default = (_as_list(https.get("DefaultActions")) or [{}])[0]
    if default.get("Type") != "fixed-response" or (default.get("FixedResponseConfig") or {}).get("StatusCode") != "404":
        problems.append("the default action of the 443 listener is not a fixed 404")
    redirect = (_as_list((listeners.get(80) or {}).get("DefaultActions")) or [{}])[0]
    if redirect.get("Type") != "redirect" or (redirect.get("RedirectConfig") or {}).get("StatusCode") != "HTTP_301":
        problems.append("the 80 listener does not redirect with HTTP_301")

    groups = list(_resources(template, "AWS::ElasticLoadBalancingV2::TargetGroup"))
    if len(groups) != len(SERVICES):
        problems.append(f"{len(groups)} target groups, expected {len(SERVICES)}")
    for lid, body in groups:
        group = _props(body)
        if (
            group.get("Protocol") != "HTTPS"
            or group.get("HealthCheckProtocol") != "HTTPS"
            or group.get("HealthCheckPath") != "/health"
        ):
            problems.append(f"{lid}: target group is not HTTPS with an HTTPS /health check")

    preflight: dict[str, int] = {}
    token: dict[str, int] = {}
    priorities: list[int] = []
    for lid, body in _resources(template, "AWS::ElasticLoadBalancingV2::ListenerRule"):
        rule = _props(body)
        priority = int(rule.get("Priority") or 0)
        priorities.append(priority)
        actions = _as_list(rule.get("Actions"))
        conditions = {c.get("Field"): c for c in _as_list(rule.get("Conditions"))}
        paths = _as_list((conditions.get("path-pattern") or {}).get("PathPatternConfig", {}).get("Values"))
        methods = _as_list(
            (conditions.get("http-request-method") or {}).get("HttpRequestMethodConfig", {}).get("Values")
        )
        kinds = [a.get("Type") for a in actions]
        if "jwt-validation" in kinds:
            jwt = actions[kinds.index("jwt-validation")]
            forward = actions[kinds.index("forward")] if "forward" in kinds else {}
            if methods:
                problems.append(f"{lid}: token rule is limited to methods {methods}")
            if kinds != ["jwt-validation", "forward"] or jwt.get("Order", 0) >= forward.get("Order", 0):
                problems.append(f"{lid}: jwt-validation must come before forward")
            config = jwt.get("JwtValidationConfig") or {}
            if "CognitoUserPoolId" not in _text(config.get("Issuer")) or "jwks.json" not in _text(
                config.get("JwksEndpoint")
            ):
                problems.append(f"{lid}: issuer or JWKS endpoint not built from the Cognito pool")
            claims = {c.get("Name"): c.get("Values") for c in _as_list(config.get("AdditionalClaims"))}
            if claims.get("aud") != [{"Ref": "CognitoAppClientId"}] or claims.get("token_use") != ["id"]:
                problems.append(f"{lid}: aud and token_use claims are not checked")
            token[_text(sorted(paths))] = priority
        else:
            if methods != ["OPTIONS"] or kinds != ["forward"]:
                problems.append(f"{lid}: a rule without jwt-validation must forward OPTIONS only")
            preflight[_text(sorted(paths))] = priority
        if not any(re.fullmatch(r"/api/(ecs/)?v1/(add|sub|mul|div|history)", str(p)) for p in paths) or len(paths) != 2:
            problems.append(f"{lid}: paths are not the two API paths of a service")
    if len(priorities) != len(set(priorities)) or len(token) != len(SERVICES) or len(preflight) != len(SERVICES):
        problems.append("expected one preflight and one token rule per service, with distinct priorities")
    for paths_key, value in token.items():
        if preflight.get(paths_key, 10**6) >= value:
            problems.append(f"{paths_key}: the preflight rule does not come before the token rule")
    if preflight and token and max(preflight.values()) >= min(token.values()):
        problems.append("a preflight rule has a higher number than a token rule")
    return problems


def ingestion_violations(template: Template) -> list[str]:
    """The ingest rule retries and has a dead-letter queue; its role can run, pass and tag; no wildcard resources."""
    problems: list[str] = []
    rules = {lid: _props(body) for lid, body in _resources(template, "AWS::Events::Rule")}
    for lid, rule in rules.items():
        for target in _as_list(rule.get("Targets")):
            retry = target.get("RetryPolicy") or {}
            if retry.get("MaximumRetryAttempts") != 3 or retry.get("MaximumEventAgeInSeconds") != 3600:
                problems.append(f"{lid}: target retry policy is not 3 attempts within 1 hour")
            if not (target.get("DeadLetterConfig") or {}).get("Arn"):
                problems.append(f"{lid}: target without a dead-letter queue")
    ingest = rules.get("IngestRule")
    if ingest is None:
        return [*problems, "IngestRule missing"]
    ecs = (_as_list(ingest.get("Targets")) or [{}])[0].get("EcsParameters") or {}
    if ecs.get("PropagateTags") != "TASK_DEFINITION":
        problems.append("IngestRule: PropagateTags is not TASK_DEFINITION")
    if ((ecs.get("NetworkConfiguration") or {}).get("AwsVpcConfiguration") or {}).get("AssignPublicIp") != "DISABLED":
        problems.append("IngestRule: the task gets a public address")
    role = (template.get("Resources") or {}).get("EventsRole") or {}
    actions = {a for s in _role_statements(role) for a in _as_list(s.get("Action"))}
    problems += [
        f"EventsRole: {a} missing"
        for a in ("ecs:RunTask", "iam:PassRole", "ecs:TagResource", "sqs:SendMessage")
        if a not in actions
    ]
    for statement in _role_statements(role):
        if "*" in _as_list(statement.get("Resource")):
            problems.append(f"EventsRole: {statement.get('Sid')} on a wildcard resource")
        if "iam:PassRole" in _as_list(statement.get("Action")) and "iam:PassedToService" not in _text(
            statement.get("Condition")
        ):
            problems.append("EventsRole: PassRole is not bound to ecs-tasks")
    task = (template.get("Resources") or {}).get("TaskRole") or {}
    problems += [
        f"TaskRole: {s.get('Sid')} allows ListBucket"
        for s in _role_statements(task)
        if "s3:ListBucket" in _as_list(s.get("Action"))
    ]
    failed = rules.get("TaskFailedRule")
    if failed is None or "AlertTopicArn" not in _text(failed.get("Targets")):
        problems.append("TaskFailedRule does not notify the alerts topic")
    return problems


ALARM_METRICS = {
    ("AWS/ECS", "CPUUtilization"): 5,
    ("AWS/ECS", "MemoryUtilization"): 5,
    ("AWS/ApplicationELB", "HealthyHostCount"): 5,
    ("AWS/ApplicationELB", "HTTPCode_ELB_5XX_Count"): 1,
    ("AWS/ApplicationELB", "HTTPCode_Target_5XX_Count"): 1,
    ("AWS/RDS", "FreeStorageSpace"): 1,
    ("AWS/RDS", "DatabaseConnections"): 1,
    ("AWS/RDS", "CPUUtilization"): 1,
    ("AWS/Events", "FailedInvocations"): 1,
}


def alarm_violations(template: Template) -> list[str]:
    """About 20 alarms, each with the alerts topic as action and an explicit missing-data treatment."""
    problems: list[str] = []
    alarms = list(_resources(template, "AWS::CloudWatch::Alarm"))
    if len(alarms) < 20:
        problems.append(f"{len(alarms)} alarms, expected about 20")
    counts: dict[tuple[str, str], int] = {}
    for lid, body in alarms:
        props = _props(body)
        if _as_list(props.get("AlarmActions")) != [{"Ref": "AlertTopicArn"}]:
            problems.append(f"{lid}: the only alarm action is not the alerts topic")
        if props.get("TreatMissingData") not in {"breaching", "notBreaching", "ignore", "missing"}:
            problems.append(f"{lid}: TreatMissingData is not explicit")
        if props.get("MetricName") == "HealthyHostCount" and props.get("TreatMissingData") != "breaching":
            problems.append(f"{lid}: a missing healthy host count must breach")
        key = (str(props.get("Namespace")), str(props.get("MetricName")))
        counts[key] = counts.get(key, 0) + 1
    problems += [
        f"{k}: {counts.get(k, 0)} alarms, expected {n}" for k, n in ALARM_METRICS.items() if counts.get(k, 0) != n
    ]
    return problems


def log_group_violations(templates: dict[str, Template]) -> list[str]:
    """Log groups: lg- names (Lambda and RDS groups keep their prefix), retention, default encryption."""
    problems: list[str] = []
    for name, template in sorted(templates.items()):
        for lid, body in _resources(template, "AWS::Logs::LogGroup"):
            props = _props(body)
            raw = props.get("LogGroupName")
            text = str(raw.get("Fn::Sub") if isinstance(raw, dict) else raw)
            if not re.match(r"^(lg-|/aws/lambda/|/aws/rds/)", text):
                problems.append(f"{name}: {lid} name does not start with lg-")
            if "RetentionInDays" not in props:
                problems.append(f"{name}: {lid} has no retention")
            if "KmsKeyId" in props:
                problems.append(f"{name}: {lid} uses a key; log groups keep the default encryption")
    return problems


# --------------------------------------------------------------------------
# Tests on the real tree and on seeded violations
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def controls(fixtures_dir: Path) -> Path:
    return fixtures_dir / "controls"


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_roles_on_tree(all_templates: dict[str, Template]) -> None:
    assert sum(len(list(_resources(t, "AWS::IAM::Role"))) for t in all_templates.values()) == 20
    for name, template in all_templates.items():
        assert role_violations(template) == [], name


def test_roles_planted(cfn_load: Loader, controls: Path) -> None:
    violations = role_violations(cfn_load(controls / "boundary_missing.yaml"))
    assert any(v.startswith("PlainRole:") and "PermissionsBoundary" in v for v in violations)
    assert any(v.startswith("PlainRole:") and "MaxSessionDuration" in v for v in violations)
    assert any(v.startswith("PlainRole:") and "not exactly one inline policy" in v for v in violations)
    assert any(v.startswith("ManagedRole:") and "managed policies" in v for v in violations)
    assert any(v.startswith("ManagedRole:") and "without aws:SourceAccount" in v for v in violations)
    assert any(v.startswith("ManagedRole:") and "wildcard action kms:*" in v for v in violations)
    assert any(v.startswith("ManagedRole:") and "wildcard resource" in v for v in violations)
    assert any(v.startswith("BareFunction:") and "explicit Role" in v for v in violations)


@pytest.mark.parametrize("plant", ["boundary", "session", "trust", "managed", "star", "second_policy"])
def test_role_single_defects_on_a_tree_copy(plant: str, app_nested: dict[str, Template]) -> None:
    bad = copy.deepcopy(app_nested["services"])
    role = bad["Resources"]["TaskRoleAdd"]
    if plant == "boundary":
        del role["Properties"]["PermissionsBoundary"]
    elif plant == "session":
        role["Properties"]["MaxSessionDuration"] = 43200
    elif plant == "trust":
        del role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]
    elif plant == "managed":
        role["Properties"]["ManagedPolicyArns"] = ["arn:aws:iam::aws:policy/AdministratorAccess"]
    elif plant == "star":
        role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][-1]["Action"] = "secretsmanager:*"
    else:
        role["Properties"]["Policies"].append(copy.deepcopy(role["Properties"]["Policies"][0]))
    assert role_violations(bad)


def test_tags_on_tree(parameter_files: dict[str, dict[str, Any]], repo_name: str) -> None:
    assert tag_violations(parameter_files, repo_name) == []


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("tags_missing.json", "tag app-name missing"),
        ("tags_wrong_env.json", "env-type differs"),
        ("tags_wrong_repo.json", "repo-name is not the repository name"),
        ("tags_param_mismatch.json", "TagAppName differs from the tag app-name"),
        ("tags_param_missing.json", "parameter TagTeamOwner is missing"),
    ],
)
def test_tags_planted(controls: Path, repo_name: str, fixture: str, expected: str) -> None:
    violations = tag_violations({"dev": _json(controls / fixture)}, repo_name)
    assert any(expected in v for v in violations), violations


def test_tags_unknown_tag_parameter(parameter_files: dict[str, dict[str, Any]], repo_name: str) -> None:
    bad = copy.deepcopy(parameter_files)
    bad["prod"]["Parameters"]["TagCostCenter"] = "x"
    assert any("TagCostCenter is not a known Tag parameter" in v for v in tag_violations(bad, repo_name))


def test_tag_parameters_of_the_roots_exist(foundation_root: Template, app_root: Template) -> None:
    assert tag_declaration_violations(foundation_root, app_root) == []


def test_tag_parameters_planted(cfn_load: Loader, controls: Path, foundation_root: Template) -> None:
    violations = tag_declaration_violations(
        cfn_load(controls / "alert_email_plain.yaml"), cfn_load(controls / "names_without_ecs.yaml")
    )
    assert any("root-foundation: TagTeamOwner is not declared" in v for v in violations)
    assert any("root-app: TagRepoName is not declared" in v for v in violations)
    assert tag_declaration_violations(foundation_root, {"Parameters": {"TagRepoName": {"Type": "Number"}}}) == [
        "root-app: TagRepoName is not a non-empty String"
    ]


def test_forbidden_types_on_tree(all_templates: dict[str, Template]) -> None:
    assert forbidden_type_violations(all_templates) == []
    buckets = [lid for t in all_templates.values() for lid, _ in _resources(t, "AWS::S3::Bucket")]
    assert sorted(buckets) == ["IngestBucketDev", "IngestBucketProd"]


_FORBIDDEN_TYPES_TEMPLATE: dict[str, Any] = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Resources": {
        "OtherBucket": {"Type": "AWS::S3::Bucket"},
        "IngestBucketDev": {"Type": "AWS::S3::Bucket"},
        "Zone": {"Type": "AWS::Route53::HostedZone"},
        "Pool": {"Type": "AWS::Cognito::UserPool"},
        "Acl": {"Type": "AWS::WAFv2::WebACL"},
        "Vault": {"Type": "AWS::Backup::BackupVault"},
        "Budget": {"Type": "AWS::Budgets::Budget"},
        "Certificate": {"Type": "AWS::CertificateManager::Certificate"},
        "Trail": {"Type": "AWS::CloudTrail::Trail"},
        "Oidc": {"Type": "AWS::IAM::OIDCProvider"},
        "Managed": {"Type": "AWS::IAM::ManagedPolicy"},
        "WebAclAssociation": {"Type": "AWS::WAFv2::WebACLAssociation"},
    },
}


def test_forbidden_types_planted() -> None:
    # Built in memory: a template file with bare buckets under aws/ would be flagged by the rules scan.
    violations = forbidden_type_violations({"planted": _FORBIDDEN_TYPES_TEMPLATE})
    for expected in (
        "Route53::HostedZone",
        "Cognito::UserPool",
        "WAFv2::WebACL ",
        "Backup::BackupVault",
        "Budgets::Budget",
        "CertificateManager::Certificate",
        "CloudTrail::Trail",
        "IAM::OIDCProvider",
        "IAM::ManagedPolicy",
    ):
        assert any(expected.strip() in v for v in violations), expected
    assert any("bucket OtherBucket is not the ingestion bucket" in v for v in violations)
    assert not any("IngestBucketDev" in v for v in violations)
    assert not any("WebAclAssociation" in v for v in violations)


@pytest.mark.parametrize("pattern", FORBIDDEN_TYPE_PATTERNS)
def test_every_forbidden_type_pattern_fires(pattern: str) -> None:
    sample = pattern.replace(".*", "Thing")
    assert forbidden_type_violations({"x": {"Resources": {"R": {"Type": sample}}}})


def test_forbidden_type_pattern_is_anchored() -> None:
    assert forbidden_type_violations({"x": {"Resources": {"A": {"Type": "AWS::WAFv2::WebACLAssociation"}}}}) == []


def test_alert_email_is_no_echo_in_root_and_nested(
    foundation_root: Template, foundation_nested: dict[str, Template]
) -> None:
    both = {"root-foundation": foundation_root, "security": foundation_nested["security"]}
    assert alert_email_violations(both) == []


def test_alert_email_planted(cfn_load: Loader, controls: Path) -> None:
    violations = alert_email_violations({"plain": cfn_load(controls / "alert_email_plain.yaml"), "absent": {}})
    assert any("plain: AlertEmail is not NoEcho" in v for v in violations)
    assert any("plain: AlertEmail does not default to empty" in v for v in violations)
    assert any("absent: AlertEmail is not declared" in v for v in violations)


def test_alert_email_is_passed_and_not_in_files(foundation_root: Template, parameter_files: dict[str, Any]) -> None:
    assert alert_email_wiring_violations(foundation_root, parameter_files) == []


def test_alert_email_wiring_planted(cfn_load: Loader, controls: Path, parameter_files: dict[str, Any]) -> None:
    violations = alert_email_wiring_violations(
        cfn_load(controls / "retain_weak.yaml"), {"dev": {"Parameters": {"AlertEmail": "someone@example.com"}}}
    )
    assert any("does not pass AlertEmail" in v for v in violations)
    assert any("dev: AlertEmail is in the parameter file" in v for v in violations)
    bad = copy.deepcopy(parameter_files)
    bad["prod"]["Parameters"]["AlertEmail"] = ""
    assert any("prod: AlertEmail is in the parameter file" in v for v in alert_email_wiring_violations({}, bad))


def test_names_have_the_ecs_segment(all_templates: dict[str, Template]) -> None:
    assert name_violations(all_templates) == []


def test_names_planted(cfn_load: Loader, controls: Path) -> None:
    violations = name_violations({"planted": cfn_load(controls / "names_without_ecs.yaml")})
    for expected in ("Queue.QueueName", "Role.RoleName", "Role.PolicyName", "Group.LogGroupName", "Vpc.Tag Name"):
        assert any(expected in v for v in violations), expected
    assert not any(v.startswith("planted: Good.") for v in violations)


@pytest.mark.parametrize("template_name", sorted(RETAIN_PAIRS))
def test_retain_pairs_on_tree(
    template_name: str, foundation_nested: dict[str, Template], postgres_nested: dict[str, Template]
) -> None:
    assert retain_violations({**foundation_nested, **postgres_nested}[template_name], RETAIN_PAIRS[template_name]) == []


def test_retain_planted(cfn_load: Loader, controls: Path) -> None:
    pairs = [("KeyDev", "KeyProd", "Delete", "Retain"), ("KeyAliasDev", "KeyAliasProd", "Delete", "Retain")]
    violations = retain_violations(cfn_load(controls / "retain_weak.yaml"), pairs)
    assert any("KeyProd: DeletionPolicy is not Retain" in v for v in violations)
    assert any("KeyProd: UpdateReplacePolicy is not Retain" in v for v in violations)
    assert any("KeyDev: Condition is not IsDev" in v for v in violations)
    assert any("KeyAliasProd: twin resource missing" in v for v in violations)
    assert any("different types" in v for v in violations)


def test_nested_stacks_of_the_roots_keep_explicit_policies(
    foundation_root: Template, app_root: Template, postgres_root: Template
) -> None:
    assert nested_policy_violations(foundation_root) == []
    assert nested_policy_violations(app_root) == []
    assert nested_policy_violations(postgres_root) == []


def test_nested_stack_policies_planted(cfn_load: Loader, app_root: Template) -> None:
    violations = nested_policy_violations(
        cfn_load(Path(__file__).parents[1] / "fixtures" / "templates" / "layout" / "bad_root.yaml")
    )
    assert any("ChildStack: DeletionPolicy is not Delete" in v for v in violations)
    bad = copy.deepcopy(app_root)
    bad["Resources"]["EdgeStack"]["UpdateReplacePolicy"] = "Retain"
    assert nested_policy_violations(bad) == ["EdgeStack: UpdateReplacePolicy is not Delete"]


def test_prod_stack_policies_on_tree(
    templates_dir: Path, stacks: dict[str, Any], all_templates: dict[str, Template]
) -> None:
    foundation = _json(templates_dir / "stack-policy-foundation-prod.json")
    app = _json(templates_dir / "stack-policy-app-prod.json")
    postgres = _json(templates_dir / "stack-policy-postgres-prod.json")
    assert stack_policy_violations(foundation, FOUNDATION_PROTECTED) == []
    assert stack_policy_violations(postgres, POSTGRES_PROTECTED) == []
    assert stack_policy_violations(app, APP_PROTECTED, ("Update:Replace",)) == []
    assert policy_target_violations(stacks, all_templates, "foundation", FOUNDATION_PROTECTED) == []
    assert policy_target_violations(stacks, all_templates, "app", APP_PROTECTED) == []
    assert policy_target_violations(stacks, all_templates, "postgres", POSTGRES_PROTECTED) == []


def test_stack_policy_planted(controls: Path) -> None:
    weak = _json(controls / "stack_policy_weak.json")
    violations = stack_policy_violations(weak, (*FOUNDATION_PROTECTED, *POSTGRES_PROTECTED))
    assert any("no statement allows Update:*" in v for v in violations)
    assert any(v.startswith("KeyProd:") for v in violations)
    assert any(v.startswith("SecurityStack:") for v in violations)  # only Replace is denied there, not Delete
    assert any("blocks Update:Modify" in v for v in violations)
    assert not any(v.startswith("StorageStack:") for v in violations)
    assert stack_policy_violations(weak, APP_PROTECTED, ("Update:Replace",))


def test_stack_policy_targets_planted(stacks: dict[str, Any], all_templates: dict[str, Template]) -> None:
    missing_edge = copy.deepcopy(stacks)
    del missing_edge["prodStackPolicies"]["app"]["EdgeStack"]
    assert any(
        "EdgeStack holds" in v for v in policy_target_violations(missing_edge, all_templates, "app", APP_PROTECTED)
    )
    missing_root = copy.deepcopy(stacks)
    del missing_root["prodStackPolicies"]["foundation"]["root"]
    assert any(
        "no prod stack policy" in v
        for v in policy_target_violations(missing_root, all_templates, "foundation", FOUNDATION_PROTECTED)
    )
    unknown = policy_target_violations(stacks, all_templates, "app", (*APP_PROTECTED, "NoSuchResource"))
    assert any("NoSuchResource exists in no template" in v for v in unknown)


def test_key_policy_on_tree(foundation_nested: dict[str, Template]) -> None:
    template = foundation_nested["security"]
    assert len(list(_resources(template, "AWS::KMS::Key"))) == 2
    assert key_policy_violations(template) == []
    dev_key = template["Resources"]["KeyDev"]["Properties"]["KeyPolicy"]["Statement"]
    assert [s["Principal"]["Service"] for s in dev_key if "Service" in s["Principal"] and "Condition" not in s] == [
        ["events.amazonaws.com"]
    ]


def test_dynamodb_endpoint_uses_only_the_private_route_table(foundation_nested: dict[str, Template]) -> None:
    endpoint = _props(foundation_nested["network"]["Resources"]["DynamoDbEndpoint"])
    assert (endpoint["VpcEndpointType"], endpoint["RouteTableIds"]) == ("Gateway", [{"Ref": "PrivateRouteTable"}])


def test_key_policy_planted(cfn_load: Loader, controls: Path) -> None:
    violations = key_policy_violations(cfn_load(controls / "key_policy_weak.yaml"))
    assert any("statement uses kms:*" in v for v in violations)
    assert any("usage statement ViaService is" in v for v in violations)
    assert any("CreateGrant without kms:GrantIsForAWSResource" in v for v in violations)
    assert any("CreateGrant without kms:ViaService" in v for v in violations)
    assert any("service statement without aws:SourceAccount" in v for v in violations)
    assert any("service principal" in v and "not allowed" in v for v in violations)
    assert any("no producer statement" in v for v in violations)
    assert key_policy_violations({"Resources": {}}) == ["no AWS::KMS::Key"]


@pytest.mark.parametrize("service", PRODUCER_SERVICES)
def test_key_policy_each_producer_is_required(service: str, foundation_nested: dict[str, Template]) -> None:
    bad = copy.deepcopy(foundation_nested["security"])
    for _, key in _resources(bad, "AWS::KMS::Key"):
        for statement in _props(key)["KeyPolicy"]["Statement"]:
            principal = statement["Principal"].get("Service")
            if principal and service in principal:
                principal.remove(service)
    assert any("no producer statement" in v for v in key_policy_violations(bad))


def test_nat_role_on_tree(foundation_nested: dict[str, Template]) -> None:
    assert nat_role_violations(foundation_nested["scheduler"]) == []


def test_nat_role_planted(cfn_load: Loader, controls: Path) -> None:
    violations = nat_role_violations(cfn_load(controls / "nat_role_weak.yaml"))
    assert any("create: condition aws:RequestTag/repo-name missing" in v for v in violations)
    assert any("create: condition aws:RequestTag/Name missing" in v for v in violations)
    assert any("delete: condition aws:ResourceTag/env-type missing" in v for v in violations)
    assert any("create tags: not bound to ec2:CreateAction" in v for v in violations)
    assert any("no DeadLetterQueue" in v for v in violations)
    assert any("no retry policy or dead-letter queue" in v for v in violations)
    assert any("State does not follow NatScheduleEnabled" in v for v in violations)


def test_nat_schedule_parameter(parameter_files: dict[str, dict[str, Any]], controls: Path) -> None:
    assert nat_parameter_violations(parameter_files) == []
    weak = {"dev": parameter_files["dev"], "prod": _json(controls / "prod_params_weak.json")}
    assert nat_parameter_violations(weak) == ["prod: NatScheduleEnabled is not false"]


def test_rules_exist_in_both_roots(
    foundation_root: Template,
    app_root: Template,
    postgres_root: Template,
) -> None:
    assert rules_exist_violations(foundation_root) == []
    assert rules_exist_violations(app_root) == []
    assert rules_exist_violations(postgres_root) == []
    assert len(rules_exist_violations({"Rules": {}})) == 2


def test_rules_exist_planted(foundation_root: Template) -> None:
    bad = copy.deepcopy(foundation_root)
    bad["Rules"]["ProdInvariants"]["RuleCondition"] = {"Fn::Equals": [{"Ref": "EnvironmentType"}, "dev"]}
    del bad["Rules"]["DevInvariants"]
    assert len(rules_exist_violations(bad)) == 2


# What the deploy script supplies to the app root at run time, per data store.
STORE_INPUTS = dict.fromkeys(
    ("AppSecretArn", "DbEndpointAddress", "DbPort", "DbName", "RedisEndpointAddress", "RedisPort"), "x"
)
TABLE_INPUTS = dict.fromkeys(("HistoryTableName", "HistoryTableArn", "HistoryKmsKeyArn"), "x")


def test_dynamodb_tasks_get_only_their_table_action(app_nested: dict[str, Template]) -> None:
    actions: dict[str, list[str]] = {}
    for name in ("services", "ingestion"):
        template = resolve_store(app_nested[name], "dynamodb")
        for lid, body in _resources(template, "AWS::ECS::TaskDefinition"):
            variables = {e["Name"] for c in _props(body)["ContainerDefinitions"] for e in c["Environment"]}
            assert {"DATA_STORE", "HISTORY_TABLE_NAME", "AWS_ACCOUNT_ID_ENDPOINT_MODE"} <= variables, lid
            assert not [v for v in variables if v.startswith(("DB_", "REDIS_", "APP_SECRET"))], lid
        for lid, body in _resources(template, "AWS::IAM::Role"):
            found = [str(a) for s in _role_statements(body) for a in _as_list(s.get("Action"))]
            assert not [a for a in found if a.startswith("secretsmanager:")], lid
            if table := [a for a in found if a.startswith("dynamodb:")]:
                actions[lid] = table
    write = ["dynamodb:PutItem"]
    assert actions == {
        **{f"TaskRole{name}": write for name in ("Add", "Sub", "Mul", "Div")},
        "TaskRoleHistory": ["dynamodb:Query"],
        "TaskRole": write,
    }


def test_night_stop_has_ten_schedules_and_exists_only_in_dev(
    app_root: Template, app_nested: dict[str, Template], stacks: dict[str, Any]
) -> None:
    schedules = list(_resources(app_nested["night-stop"], "AWS::Scheduler::Schedule"))
    entry = next(e for e in stacks["roots"]["app"]["nestedStacks"] if e["logicalId"] == "NightStopStack")
    assert (len(schedules), app_root["Resources"]["NightStopStack"]["Condition"], entry["environments"]) == (
        10,
        "IsDev",
        ["dev"],
    )


def test_night_mute_and_failed_task_pattern_leave_the_night_quiet(app_nested: dict[str, Template]) -> None:
    mute = app_nested["night-stop"]["Resources"]["NightMuteRule"]["Properties"]
    pattern = app_nested["ingestion"]["Resources"]["TaskFailedRule"]["Properties"]["EventPattern"]
    assert (len(mute["MuteTargets"]["AlarmNames"]), pattern["detail"]["$or"]) == (
        6,
        [
            {"containers": {"exitCode": [{"anything-but": 0}]}, "stopCode": ["EssentialContainerExited"]},
            {"stopCode": ["TaskFailedToStart"]},
        ],
    )


def test_parameter_files_satisfy_the_rules(
    foundation_root: Template,
    app_root: Template,
    parameter_files: dict[str, dict[str, Any]],
    postgres_root: Template,
) -> None:
    for env, content in parameter_files.items():
        assert rule_failures(foundation_root, content["Parameters"], env) == []
        assert rule_failures(postgres_root, content["Parameters"], env) == []
        supplied = {**content["Parameters"], **STORE_INPUTS, **TABLE_INPUTS, "WebAclArn": ""}
        assert rule_failures(app_root, supplied, env) == []


def test_rules_reject_the_weak_prod_file(foundation_root: Template, app_root: Template, controls: Path) -> None:
    weak = _json(controls / "prod_params_weak.json")["Parameters"]
    assert any("NatScheduleEnabled" in v for v in rule_failures(foundation_root, weak, "prod"))
    assert any("wildcard CORS origin" in v for v in rule_failures(app_root, weak, "prod"))


FOUNDATION_WEAKENINGS = [
    ("prod", "KmsDeletionWindowDays", "7"),
    ("prod", "LogRetentionDays", "14"),
    ("prod", "EnableFlowLogs", "false"),
    ("prod", "NatScheduleEnabled", "true"),
    ("prod", "EnableContainerInsights", "false"),
    ("prod", "EnableXRay", "false"),
    ("prod", "ForceDestroyData", "true"),
    ("dev", "ForceDestroyData", "false"),
]
POSTGRES_WEAKENINGS = [
    ("prod", "DbDeletionProtection", "false"),
    ("prod", "DbBackupRetentionDays", "1"),
    ("prod", "EnableDbLogExports", "false"),
    ("prod", "LogRetentionDays", "14"),
    ("prod", "EnableXRay", "false"),
    ("dev", "DbDeletionProtection", "true"),
]
APP_WEAKENINGS = [
    ("prod", "WebOrigin", "*"),
    ("prod", "AlbDeletionProtection", "false"),
    ("prod", "LogRetentionDays", "14"),
    ("prod", "DataStore", "dynamodb"),
    ("dev", "AlbDeletionProtection", "true"),
    ("dev", "WebAclArn", "arn:aws:wafv2:us-east-2:123456789012:regional/webacl/x/y"),
]


@pytest.mark.parametrize(("env", "name", "value"), FOUNDATION_WEAKENINGS)
def test_foundation_rules_reject_each_weakened_value(
    env: str, name: str, value: str, foundation_root: Template, parameter_files: dict[str, dict[str, Any]]
) -> None:
    params = {**parameter_files[env]["Parameters"], name: value}
    assert rule_failures(foundation_root, params, env)


@pytest.mark.parametrize(("env", "name", "value"), POSTGRES_WEAKENINGS)
def test_postgres_rules_reject_each_weakened_value(
    env: str, name: str, value: str, postgres_root: Template, parameter_files: dict[str, dict[str, Any]]
) -> None:
    params = {**parameter_files[env]["Parameters"], name: value}
    assert rule_failures(postgres_root, params, env)


@pytest.mark.parametrize(("env", "name", "value"), APP_WEAKENINGS)
def test_app_rules_reject_each_weakened_value(
    env: str, name: str, value: str, app_root: Template, parameter_files: dict[str, dict[str, Any]]
) -> None:
    params = {**parameter_files[env]["Parameters"], **STORE_INPUTS, **TABLE_INPUTS, name: value}
    assert rule_failures(app_root, params, env)


def test_task_definitions_on_tree(
    app_nested: dict[str, Template],
    foundation_nested: dict[str, Template],
    postgres_nested: dict[str, Template],
) -> None:
    assert len(_task_definitions(app_nested["services"])) == 5
    assert len(_task_definitions(app_nested["ingestion"])) == 1
    # Resolved per data store: a variable inside an Fn::If choice has no Name to check.
    for store in ("postgres", "dynamodb"):
        for template in (app_nested["services"], app_nested["ingestion"], postgres_nested["migration"]):
            assert task_definition_violations(resolve_store(template, store)) == []


def test_task_definitions_planted(cfn_load: Loader, controls: Path) -> None:
    violations = task_definition_violations(cfn_load(controls / "services_weak.yaml"))
    for expected in (
        "not ARM64",
        "Privileged is not false",
        "root filesystem is not read-only",
        "log driver is not awslogs",
        "not non-blocking with max-buffer-size 25m",
        "looks like a secret",
        "secrets are read by the task",
        "TaskRoleArn missing",
        "not a Fargate awsvpc task",
    ):
        assert any(expected in v for v in violations), expected


def test_services_on_tree(app_nested: dict[str, Template]) -> None:
    assert service_violations(app_nested["services"]) == []


def test_services_planted(cfn_load: Loader, controls: Path) -> None:
    violations = service_violations(cfn_load(controls / "services_weak.yaml"))
    assert any("services are" in v for v in violations)
    assert any("not one task definition per service" in v for v in violations)
    assert any("Fn::ForEach is not allowed" in v for v in violations)
    assert any("circuit breaker without rollback" in v for v in violations)
    assert any("PropagateTags missing" in v for v in violations)
    assert any("AssignPublicIp is not DISABLED" in v for v in violations)
    assert any("no load balancer target" in v for v in violations)
    assert any("default CloudWatch encryption" in v for v in violations)


def test_edge_on_tree(app_nested: dict[str, Template]) -> None:
    assert edge_violations(app_nested["edge"]) == []


def test_edge_planted(cfn_load: Loader, controls: Path) -> None:
    violations = edge_violations(cfn_load(controls / "edge_weak.yaml"))
    for expected in (
        "not an internet-facing IPv4 application balancer",
        "invalid header fields are not dropped",
        "access log attributes are not conditional",
        "WebAclArn does not default to empty",
        "the 443 listener is not HTTPS with a TLS 1.3 policy",
        "the default action of the 443 listener is not a fixed 404",
        "the 80 listener does not redirect with HTTP_301",
        "target group is not HTTPS",
        "expected 5",
        "must forward OPTIONS only",
        "jwt-validation must come before forward",
        "token rule is limited to methods",
        "aud and token_use claims are not checked",
        "issuer or JWKS endpoint not built from the Cognito pool",
        "paths are not the two API paths",
        "expected one preflight and one token rule per service",
        "does not come before the token rule",
    ):
        assert any(expected in v for v in violations), expected


def test_edge_single_defects_on_a_tree_copy(app_nested: dict[str, Template]) -> None:
    bad = copy.deepcopy(app_nested["edge"])
    bad["Resources"]["TokenRuleAdd"]["Properties"]["Priority"] = 5
    assert any("does not come before" in v or "higher number" in v for v in edge_violations(bad))
    bad = copy.deepcopy(app_nested["edge"])
    bad["Resources"]["TokenRuleSub"]["Properties"]["Actions"].pop(0)
    assert any("must forward OPTIONS only" in v for v in edge_violations(bad))
    bad = copy.deepcopy(app_nested["edge"])
    bad["Resources"]["HttpListener"]["Properties"]["DefaultActions"][0]["RedirectConfig"]["StatusCode"] = "HTTP_302"
    assert any("HTTP_301" in v for v in edge_violations(bad))
    bad = copy.deepcopy(app_nested["edge"])
    bad["Resources"]["TargetGroupMul"]["Properties"]["Protocol"] = "HTTP"
    assert any("target group is not HTTPS" in v for v in edge_violations(bad))
    bad = copy.deepcopy(app_nested["edge"])
    del bad["Resources"]["WebAclAssociation"]["Condition"]
    assert any("web ACL association" in v for v in edge_violations(bad))
    bad = copy.deepcopy(app_nested["edge"])
    bad["Parameters"]["AlbAccessLogsBucketSsmName"]["Default"] = "/some/name"
    assert any("AlbAccessLogsBucketSsmName does not default to empty" in v for v in edge_violations(bad))


def test_ingestion_on_tree(app_nested: dict[str, Template]) -> None:
    assert ingestion_violations(app_nested["ingestion"]) == []


def test_ingestion_planted(cfn_load: Loader, controls: Path) -> None:
    violations = ingestion_violations(cfn_load(controls / "ingestion_weak.yaml"))
    assert any("target retry policy is not 3 attempts within 1 hour" in v for v in violations)
    assert any("target without a dead-letter queue" in v for v in violations)
    assert any("PropagateTags is not TASK_DEFINITION" in v for v in violations)
    assert any("the task gets a public address" in v for v in violations)
    assert any("EventsRole: ecs:TagResource missing" in v for v in violations)
    assert any("EventsRole: sqs:SendMessage missing" in v for v in violations)
    assert any("on a wildcard resource" in v for v in violations)
    assert any("PassRole is not bound to ecs-tasks" in v for v in violations)
    assert any("allows ListBucket" in v for v in violations)
    assert any("TaskFailedRule does not notify" in v for v in violations)
    assert ingestion_violations({"Resources": {}}) == ["IngestRule missing"]


def test_alarms_on_tree(
    app_nested: dict[str, Template],
    postgres_nested: dict[str, Template],
) -> None:
    assert len(list(_resources(app_nested["alarms"], "AWS::CloudWatch::Alarm"))) == 20
    database = dict(_resources(postgres_nested["database"], "AWS::CloudWatch::Alarm"))
    assert len(database) == 3
    assert alarm_violations({"Resources": {**app_nested["alarms"]["Resources"], **database}}) == []


def test_alarms_planted(cfn_load: Loader, controls: Path) -> None:
    violations = alarm_violations(cfn_load(controls / "alarms_weak.yaml"))
    assert any("alarms, expected about 20" in v for v in violations)
    assert any("the only alarm action is not the alerts topic" in v for v in violations)
    assert any("TreatMissingData is not explicit" in v for v in violations)
    assert any("a missing healthy host count must breach" in v for v in violations)
    assert any("('AWS/ECS', 'CPUUtilization'): 1 alarms, expected 5" in v for v in violations)


def test_log_groups_on_tree(all_templates: dict[str, Template]) -> None:
    groups = [lid for t in all_templates.values() for lid, _ in _resources(t, "AWS::Logs::LogGroup")]
    assert len(groups) >= 12
    assert log_group_violations(all_templates) == []


def test_log_groups_planted(cfn_load: Loader, controls: Path) -> None:
    violations = log_group_violations({"planted": cfn_load(controls / "log_group_weak.yaml")})
    assert any("BadName name does not start with lg-" in v for v in violations)
    assert any("NoRetention has no retention" in v for v in violations)
    assert any("Encrypted uses a key" in v for v in violations)
    assert not any("Good " in v for v in violations)
