"""Wiring tests between the parameter files, the foundation outputs, the app root and the nested stacks.

Each rule returns a list of violations. The real tree must give an empty list; a seeded violation under
``fixtures/templates/wiring`` (or a mutated copy of the real tree) must give the expected violation.
Offline only: nothing here calls AWS.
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

# Outputs that the app root does not declare: read by the deploy script or by the postgres root.
DEPLOY_SCRIPT_ONLY = frozenset(
    {
        "MigrateTaskDefinitionArn",
        "NatSchedulerFunctionName",
        "DefaultSecurityGroupId",
        "RepositoryUriMigrate",
        "RepositoryArnMigrate",
        "DbSecurityGroupId",
    }
)

# Type of the app root parameter fed by each foundation output (docs/architecture.md, values between the roots).
EXPECTED_TYPES = {
    "VpcId": "AWS::EC2::VPC::Id",
    "PublicSubnetIds": "List<AWS::EC2::Subnet::Id>",
    "PrivateSubnetIds": "List<AWS::EC2::Subnet::Id>",
    "AlbSecurityGroupId": "AWS::EC2::SecurityGroup::Id",
    "SvcSecurityGroupId": "AWS::EC2::SecurityGroup::Id",
    "JobSecurityGroupId": "AWS::EC2::SecurityGroup::Id",
}
SSM_STRING = "AWS::SSM::Parameter::Value<String>"

# Parameters that the deploy script or GitHub supplies: they are never in a parameter file.
RUNTIME_ONLY = (
    "AlertEmail",
    "MigrationImageTag",
    "ImageTag",
    "CognitoUserPoolId",
    "CognitoAppClientId",
    "WebAclArn",
    "AlbAccessLogsBucketSsmName",
)
IDENTIFIER_PATTERNS = {
    "12-digit account id": re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])"),
    "ARN": re.compile(r"arn:aws"),
    "e-mail address": re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+"),
    "EC2 resource id": re.compile(r"\b(vpc|subnet|sg|eip|eipalloc)-[0-9a-f]{8,}"),
    "Cognito id": re.compile(r"[a-z]{2}-[a-z]+-[0-9]_[A-Za-z0-9]{6,}"),
}


def walk(node: Any) -> Iterator[Any]:
    """Yield every node (dicts, lists and scalars) of a loaded template."""
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def nested_stack_resources(root: Template) -> dict[str, Template]:
    return {
        lid: res for lid, res in root.get("Resources", {}).items() if res.get("Type") == "AWS::CloudFormation::Stack"
    }


def render(value: Any, params: dict[str, Any]) -> str:
    """A name built with Fn::Sub or written plainly, with the parameters that the file holds filled in."""
    text = value["Fn::Sub"] if isinstance(value, dict) and "Fn::Sub" in value else value
    if not isinstance(text, str):
        return json.dumps(value)
    for name, known in params.items():
        text = text.replace("${" + name + "}", str(known))
    return text


# --------------------------------------------------------------------------
# Check functions
# --------------------------------------------------------------------------


def check_app_parameters(
    app_root: Template, stacks: dict[str, Any], parameter_files: dict[str, dict[str, Any]]
) -> list[str]:
    """Every app parameter has a source; those fed by a foundation or postgres output carry the stated type."""
    violations: list[str] = []
    outputs = {name for root in ("foundation", "postgres") for name in stacks["roots"].get(root, {}).get("outputs", [])}
    runtime = set(stacks["roots"]["app"]["runtimeParameters"])
    declared: Template = app_root.get("Parameters", {})
    in_files = {name for content in parameter_files.values() for name in content.get("Parameters", {})}
    for name, spec in sorted(declared.items()):
        if name in outputs:
            if name in in_files:
                violations.append(f"{name}: is a foundation output and also a parameter file key")
            expected = EXPECTED_TYPES.get(name, "String")
            if spec.get("Type") != expected:
                violations.append(f"{name}: type {spec.get('Type')} is not {expected}")
        elif name not in in_files and name not in runtime and "Default" not in spec:
            violations.append(f"{name}: no foundation output, parameter file key, runtime parameter or default")
    for name in sorted(outputs - DEPLOY_SCRIPT_ONLY - set(declared)):
        violations.append(f"{name}: foundation output that the app root does not declare")
    for name in sorted(DEPLOY_SCRIPT_ONLY - outputs):
        violations.append(f"{name}: deploy-script output missing from the foundation registry")
    for name in sorted(DEPLOY_SCRIPT_ONLY & set(declared)):
        violations.append(f"{name}: deploy-script output declared as an app parameter")
    return violations


def check_certificate_parameter(
    app_root: Template, stacks: dict[str, Any], parameter_files: dict[str, dict[str, Any]]
) -> list[str]:
    """The certificate parameter is SSM-typed and each file names the shared-resources SSM parameter."""
    violations: list[str] = []
    spec = app_root.get("Parameters", {}).get("ApiCertificateArn")
    if spec is None:
        return ["ApiCertificateArn is not declared"]
    if spec.get("Type") != SSM_STRING:
        violations.append(f"ApiCertificateArn: type {spec.get('Type')} is not {SSM_STRING}")
    for env, content in sorted(parameter_files.items()):
        value = content.get("Parameters", {}).get("ApiCertificateArn")
        if value != stacks["certificateParameter"][env] or value != f"/oecalc/{env}/api-certificate-arn":
            violations.append(f"{env}: ApiCertificateArn {value!r} is not the shared-resources parameter name")
    return violations


def check_contract_parameters(
    edge: Template, stacks: dict[str, Any], parameter_files: dict[str, dict[str, Any]]
) -> list[str]:
    """The edge publishes exactly the two SSM parameters of the alias contract, for each environment."""
    violations: list[str] = []
    names = {
        render(res.get("Properties", {}).get("Name"), {}): res
        for res in edge.get("Resources", {}).values()
        if res.get("Type") == "AWS::SSM::Parameter"
    }
    for env, content in sorted(parameter_files.items()):
        params = content.get("Parameters", {})
        built = sorted(render(name, params) for name in names)
        if built != sorted(stacks["apiContractParameters"][env]):
            violations.append(f"{env}: edge parameters {built} differ from the contract")
    for name, res in names.items():
        if res.get("Properties", {}).get("Type") != "String":
            violations.append(f"{name}: contract parameter is not a String")
    return violations


def check_boundary_wiring(root: Template, nested: dict[str, Template]) -> list[str]:
    """Every child that owns a role or a function declares the boundary parameter and gets it from the root."""
    violations: list[str] = []
    for lid, res in nested_stack_resources(root).items():
        key = Path(str(res.get("Properties", {}).get("TemplateURL"))).stem
        child = nested.get(key)
        if child is None:
            continue
        owns_role = any(
            body.get("Type") in {"AWS::IAM::Role", "AWS::Serverless::Function"}
            for body in child.get("Resources", {}).values()
        )
        if not owns_role:
            continue
        if "PermissionsBoundaryName" not in child.get("Parameters", {}):
            violations.append(f"{lid}: child owns a role but declares no PermissionsBoundaryName")
        passed = (res.get("Properties", {}).get("Parameters") or {}).get("PermissionsBoundaryName")
        if passed != {"Ref": "PermissionsBoundaryName"}:
            violations.append(f"{lid}: the root does not pass its PermissionsBoundaryName")
    return violations


def check_dependency_order(root: Template) -> list[str]:
    """Children read outputs only of children declared before them (no cycle, deploy order = declaration order)."""
    violations: list[str] = []
    order = list(nested_stack_resources(root))
    for index, lid in enumerate(order):
        for node in walk(root["Resources"][lid]):
            if isinstance(node, dict) and "Fn::GetAtt" in node:
                target = node["Fn::GetAtt"]
                source = (target.split(".", 1) if isinstance(target, str) else target)[0]
                if source == lid:
                    violations.append(f"{lid}: reads its own outputs")
                elif source in order and order.index(source) > index:
                    violations.append(f"{lid}: reads {source}, which is declared after it")
    return violations


def check_shared_parameters(first: Template, second: Template) -> list[str]:
    """A parameter that both roots declare has the same type and constraints, so one file feeds both."""
    violations: list[str] = []
    keys = ("Type", "AllowedValues", "AllowedPattern", "MinValue", "MaxValue")
    for name in sorted(set(first.get("Parameters", {})) & set(second.get("Parameters", {}))):
        left, right = first["Parameters"][name], second["Parameters"][name]
        violations.extend(f"{name}: {key} differs between the roots" for key in keys if left.get(key) != right.get(key))
    return violations


def check_list_parameters_joined(root: Template) -> list[str]:
    """A list parameter reaches a child only through Fn::Join (a raw Ref of a list is not accepted)."""
    violations: list[str] = []
    lists = {
        name
        for name, spec in root.get("Parameters", {}).items()
        if str(spec.get("Type", "")).startswith("List<") or spec.get("Type") == "CommaDelimitedList"
    }
    for lid, res in nested_stack_resources(root).items():
        for name, value in (res.get("Properties", {}).get("Parameters") or {}).items():
            if isinstance(value, dict) and value.get("Ref") in lists:
                violations.append(f"{lid}: parameter {name} passes the list {value['Ref']} without Fn::Join")
    return violations


def check_parameter_files(parameter_files: dict[str, dict[str, Any]]) -> list[str]:
    """Same keys in every file, no runtime value and no identifier in any value."""
    violations: list[str] = []
    key_sets = {env: set(content.get("Parameters", {})) for env, content in parameter_files.items()}
    reference = set().union(*key_sets.values()) if key_sets else set()
    for env, keys in sorted(key_sets.items()):
        violations += [f"{env}: parameter {name} is missing" for name in sorted(reference - keys)]
        violations += [
            f"{env}: {name} is supplied at deploy time, not by the file" for name in RUNTIME_ONLY if name in keys
        ]
    for env, content in sorted(parameter_files.items()):
        for node in walk(content):
            if isinstance(node, str):
                violations += [
                    f"{env}: value {node[:12]!r} looks like a {label}"
                    for label, pattern in IDENTIFIER_PATTERNS.items()
                    if pattern.search(node)
                ]
    return violations


def check_name_limits(templates: dict[str, Template], parameter_files: dict[str, dict[str, Any]]) -> list[str]:
    """Names with a service limit still fit once built: 32 for load balancers and target groups, 64 for roles."""
    limits = {
        "AWS::ElasticLoadBalancingV2::LoadBalancer": ("Name", 32),
        "AWS::ElasticLoadBalancingV2::TargetGroup": ("Name", 32),
        "AWS::IAM::Role": ("RoleName", 64),
    }
    violations: list[str] = []
    for env, content in sorted(parameter_files.items()):
        params = content.get("Parameters", {})
        for template_name, template in sorted(templates.items()):
            for lid, body in (template.get("Resources") or {}).items():
                limit = limits.get(str(body.get("Type")))
                value = (body.get("Properties") or {}).get(limit[0]) if limit else None
                if limit and value is not None:
                    built = render(value, params)
                    if len(built) > limit[1]:
                        violations.append(
                            f"{env}: {template_name}.{lid} name is {len(built)} characters (limit {limit[1]})"
                        )
    return violations


# --------------------------------------------------------------------------
# Tests on the real tree
# --------------------------------------------------------------------------


def test_app_parameters_match_the_foundation_outputs(
    app_root: Template,
    stacks: dict[str, Any],
    parameter_files: dict[str, Any],
    foundation_root: Template,
    postgres_root: Template,
) -> None:
    assert check_app_parameters(app_root, stacks, parameter_files) == []
    # The registry lists are the real output lists of the two roots that feed the others.
    foundation, postgres = (set(stacks["roots"][name]["outputs"]) for name in ("foundation", "postgres"))
    assert (foundation, postgres) == (set(foundation_root["Outputs"]), set(postgres_root["Outputs"]))
    assert (len(foundation), len(postgres), len(foundation | postgres)) == (23, 7, 30)
    assert len((foundation | postgres) - DEPLOY_SCRIPT_ONLY) == 24


def test_history_table_has_the_settings_of_the_terraform_unit(history_root: Template) -> None:
    table, key = (history_root["Resources"][name]["Properties"] for name in ("HistoryTable", "HistoryKey"))
    assert (
        table["TableName"]["Fn::Sub"],
        table["BillingMode"],
        [k["AttributeName"] for k in table["KeySchema"]],
        table["PointInTimeRecoverySpecification"]["RecoveryPeriodInDays"],
        table["DeletionProtectionEnabled"],
        table["SSESpecification"]["KMSMasterKeyId"],
        key["PendingWindowInDays"],
    ) == (
        "tb-${StrippedRegion}-${Context}-ecs-history-${EnvironmentType}",
        "PAY_PER_REQUEST",
        ["pk", "sk"],
        35,
        True,
        {"Fn::GetAtt": ["HistoryKey", "Arn"]},
        30,
    )


def test_no_parameter_with_an_empty_default_is_a_number(all_templates: dict[str, Template]) -> None:
    empty = {
        f"{name}.{key}": spec["Type"]
        for name, template in all_templates.items()
        for key, spec in template.get("Parameters", {}).items()
        if spec.get("Default") == ""
    }
    assert {"root-app.DbPort", "root-app.RedisPort", "services.DbPort", "ingestion.DbPort"} <= set(empty)
    assert "Number" not in empty.values()


def test_certificate_parameter_is_ssm_typed(
    app_root: Template, stacks: dict[str, Any], parameter_files: dict[str, Any]
) -> None:
    assert check_certificate_parameter(app_root, stacks, parameter_files) == []


def test_alias_contract_parameters(
    app_nested: dict[str, Template], stacks: dict[str, Any], parameter_files: dict[str, Any]
) -> None:
    assert check_contract_parameters(app_nested["edge"], stacks, parameter_files) == []


def test_boundary_is_passed_to_every_child_with_roles(
    foundation_root: Template,
    app_root: Template,
    foundation_nested: dict[str, Template],
    app_nested: dict[str, Template],
    postgres_root: Template,
    postgres_nested: dict[str, Template],
) -> None:
    assert check_boundary_wiring(foundation_root, foundation_nested) == []
    assert check_boundary_wiring(app_root, app_nested) == []
    assert check_boundary_wiring(postgres_root, postgres_nested) == []
    children = {**foundation_nested, **postgres_nested, **app_nested}
    owners = [n for n, t in children.items() if "PermissionsBoundaryName" in t["Parameters"]]
    assert sorted(owners) == ["ingestion", "migration", "network", "night-stop", "rotation", "scheduler", "services"]


def test_children_are_declared_in_dependency_order(
    foundation_root: Template, app_root: Template, postgres_root: Template
) -> None:
    assert check_dependency_order(foundation_root) == []
    assert check_dependency_order(app_root) == []
    assert check_dependency_order(postgres_root) == []


def test_shared_parameters_agree_between_the_roots(
    foundation_root: Template, app_root: Template, postgres_root: Template
) -> None:
    assert check_shared_parameters(foundation_root, app_root) == []
    assert check_shared_parameters(foundation_root, postgres_root) == []
    assert check_shared_parameters(postgres_root, app_root) == []
    shared = set(foundation_root["Parameters"]) & set(app_root["Parameters"])
    assert {"EnvironmentType", "Context", "StrippedRegion", "PermissionsBoundaryName", "LogRetentionDays"} <= shared


def test_list_parameters_are_joined(app_root: Template, foundation_root: Template, postgres_root: Template) -> None:
    assert check_list_parameters_joined(app_root) == []
    assert check_list_parameters_joined(foundation_root) == []
    assert check_list_parameters_joined(postgres_root) == []


def test_parameter_files_are_aligned_and_free_of_identifiers(parameter_files: dict[str, Any]) -> None:
    assert check_parameter_files(parameter_files) == []


def test_names_fit_the_service_limits(all_templates: dict[str, Template], parameter_files: dict[str, Any]) -> None:
    assert check_name_limits(all_templates, parameter_files) == []


# --------------------------------------------------------------------------
# Seeded violations
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def wiring(fixtures_dir: Path) -> Path:
    return fixtures_dir / "wiring"


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_defect_app_parameters(cfn_load: Loader, wiring: Path) -> None:
    violations = check_app_parameters(
        cfn_load(wiring / "app_root_bad.yaml"),
        _json(wiring / "stacks_wiring.json"),
        _json(wiring / "files_wiring.json"),
    )
    assert any(v.startswith("Phantom:") and "no foundation output" in v for v in violations)
    assert any(v.startswith("SvcSecurityGroupId:") and "AWS::EC2::SecurityGroup::Id" in v for v in violations)
    assert any(v.startswith("PrivateSubnetIds:") and "List<AWS::EC2::Subnet::Id>" in v for v in violations)
    assert any(v.startswith("VpcId:") and "parameter file key" in v for v in violations)
    assert any(v.startswith("Orphan:") and "does not declare" in v for v in violations)
    assert any(v.startswith("MigrateTaskDefinitionArn:") for v in violations)
    assert not any(v.startswith("ImageTag:") or v.startswith("WebAclArn:") for v in violations)


def test_defect_app_declares_a_deploy_script_output(
    app_root: Template, stacks: dict[str, Any], parameter_files: dict[str, Any]
) -> None:
    bad = copy.deepcopy(app_root)
    bad["Parameters"]["DefaultSecurityGroupId"] = {"Type": "String"}
    del bad["Parameters"]["JobSecurityGroupId"]
    violations = check_app_parameters(bad, stacks, parameter_files)
    assert any(v.startswith("DefaultSecurityGroupId:") for v in violations)
    assert any(v.startswith("JobSecurityGroupId:") for v in violations)


def test_defect_certificate_parameter(cfn_load: Loader, wiring: Path) -> None:
    violations = check_certificate_parameter(
        cfn_load(wiring / "app_root_bad.yaml"),
        _json(wiring / "stacks_wiring.json"),
        _json(wiring / "files_wiring.json"),
    )
    assert any("is not AWS::SSM::Parameter::Value<String>" in v for v in violations)
    assert any(v.startswith("dev:") and "/oecalc/dev/other" in v for v in violations)
    assert not any(v.startswith("prod:") for v in violations)
    assert check_certificate_parameter({"Parameters": {}}, _json(wiring / "stacks_wiring.json"), {}) != []


def test_defect_contract_parameters(cfn_load: Loader, wiring: Path) -> None:
    violations = check_contract_parameters(
        cfn_load(wiring / "edge_bad_contract.yaml"),
        _json(wiring / "stacks_wiring.json"),
        _json(wiring / "files_wiring.json"),
    )
    assert any(v.startswith("dev:") and "api-backends/container" in v for v in violations)
    assert any(v.startswith("prod:") for v in violations)


def test_defect_contract_parameter_type(
    app_nested: dict[str, Template], stacks: dict[str, Any], parameter_files: dict[str, Any]
) -> None:
    bad = copy.deepcopy(app_nested["edge"])
    bad["Resources"]["DnsNameParameter"]["Properties"]["Type"] = "StringList"
    assert any("not a String" in v for v in check_contract_parameters(bad, stacks, parameter_files))


def test_defect_boundary_not_wired(cfn_load: Loader, wiring: Path) -> None:
    root = cfn_load(wiring / "root_boundary_missing.yaml")
    nested = {
        "role_child": cfn_load(wiring / "nested" / "role_child.yaml"),
        "plain_child": cfn_load(wiring / "nested" / "plain_child.yaml"),
    }
    violations = check_boundary_wiring(root, nested)
    assert any(v.startswith("RoleStack:") and "declares no" in v for v in violations)
    assert any(v.startswith("RoleStack:") and "does not pass" in v for v in violations)
    assert not any(v.startswith("NoRoleStack:") for v in violations)


def test_defect_boundary_not_passed_on_a_copy(app_root: Template, app_nested: dict[str, Template]) -> None:
    bad = copy.deepcopy(app_root)
    del bad["Resources"]["ServicesStack"]["Properties"]["Parameters"]["PermissionsBoundaryName"]
    assert any(v.startswith("ServicesStack:") for v in check_boundary_wiring(bad, app_nested))


def test_defect_dependency_cycle_and_order(cfn_load: Loader, wiring: Path) -> None:
    violations = check_dependency_order(cfn_load(wiring / "root_cycle.yaml"))
    assert any(v.startswith("FirstStack:") and "SecondStack" in v for v in violations)
    assert any(v.startswith("EarlyStack:") and "LateStack" in v for v in violations)
    assert not any(v.startswith("SecondStack:") for v in violations)


def test_defect_dependency_on_a_later_stack_in_the_tree(foundation_root: Template) -> None:
    bad = copy.deepcopy(foundation_root)
    bad["Resources"]["SecurityStack"]["Properties"]["Parameters"]["Ghost"] = {
        "Fn::GetAtt": ["NetworkStack", "Outputs.VpcId"]
    }
    bad["Resources"]["NetworkStack"]["Properties"]["Parameters"]["Self"] = {"Fn::GetAtt": "NetworkStack.Outputs.VpcId"}
    violations = check_dependency_order(bad)
    assert any("SecurityStack: reads NetworkStack" in v for v in violations)
    assert any("NetworkStack: reads its own outputs" in v for v in violations)


def test_defect_shared_parameters_differ(cfn_load: Loader, wiring: Path, foundation_root: Template) -> None:
    violations = check_shared_parameters(foundation_root, cfn_load(wiring / "root_shared_mismatch.yaml"))
    assert any(v.startswith("EnvironmentType: AllowedValues") for v in violations)
    assert any(v.startswith("LogRetentionDays: Type") for v in violations)
    assert not any("OnlyHere" in v for v in violations)


def test_defect_list_parameter_passed_raw(cfn_load: Loader, wiring: Path) -> None:
    violations = check_list_parameters_joined(cfn_load(wiring / "root_list_raw.yaml"))
    assert violations == ["ChildStack: parameter Subnets passes the list PrivateSubnetIds without Fn::Join"]


def test_defect_parameter_file_with_identifiers_and_drift(wiring: Path, parameter_files: dict[str, Any]) -> None:
    violations = check_parameter_files(
        {"dev": _json(wiring / "parameters_with_ids.json"), "prod": parameter_files["prod"]}
    )
    for label in ("12-digit account id", "ARN", "e-mail address", "EC2 resource id", "Cognito id"):
        assert any(label in v for v in violations), label
    assert any("ImageTag is supplied at deploy time" in v for v in violations)
    assert any(v.startswith("dev: parameter Context is missing") for v in violations)
    assert any(v.startswith("prod: parameter AccountNumber is missing") for v in violations)


def test_defect_name_limits(cfn_load: Loader, wiring: Path, parameter_files: dict[str, Any]) -> None:
    violations = check_name_limits({"names": cfn_load(wiring / "names_too_long.yaml")}, parameter_files)
    assert any("names.Alb" in v and "limit 32" in v for v in violations)
    assert any("names.Role" in v and "limit 64" in v for v in violations)
