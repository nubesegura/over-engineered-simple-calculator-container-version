"""Change set guard: the closed allow-list and the protected network types (L7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import cfn_guard
from fakes import client_error

STACK = "AWS::CloudFormation::Stack"
POLICY = "AWS::SecretsManager::ResourcePolicy"
TASK = "AWS::ECS::TaskDefinition"


def change(action: str, logical: str, rtype: str, replacement: str | None = "False", child: str | None = None) -> Any:
    detail: dict[str, Any] = {"Action": action, "LogicalResourceId": logical, "ResourceType": rtype}
    if replacement is not None:
        detail["Replacement"] = replacement
    if child:
        detail["ChangeSetId"] = child
    return {"Type": "Resource", "ResourceChange": detail}


class GuardCfn:
    """Change sets by name (or id); every call is recorded."""

    def __init__(self) -> None:
        self.sets: dict[str, dict[str, Any]] = {}
        self.deleted: list[dict[str, Any]] = []
        self.delete_error: str | None = None
        self.pages: dict[str, list[list[Any]]] = {}

    def add(self, name: str, changes: list[Any], status: str = "CREATE_COMPLETE") -> None:
        self.sets[name] = {"Status": status, "Changes": changes}

    def describe_change_set(self, **kwargs: Any) -> dict[str, Any]:
        name = kwargs["ChangeSetName"]
        if name not in self.sets:
            raise client_error("ChangeSetNotFound", operation="DescribeChangeSet")
        data = self.sets[name]
        pages = self.pages.get(name)
        if pages:
            index = int(kwargs.get("NextToken", 0))
            page: dict[str, Any] = {"Status": data["Status"], "Changes": pages[index]}
            if index + 1 < len(pages):
                page["NextToken"] = str(index + 1)
            return page
        return dict(data)

    def delete_change_set(self, **kwargs: Any) -> dict[str, Any]:
        self.deleted.append(kwargs)
        if self.delete_error:
            raise client_error(self.delete_error, operation="DeleteChangeSet")
        return {}


def check(cfn: GuardCfn) -> list[dict[str, Any]]:
    return cfn_guard.check_root_change_set(cfn, "root-stack", "root-set", sleep=lambda _: None)


def refused(cfn: GuardCfn) -> list[str]:
    with pytest.raises(cfn_guard.GuardRefusedError) as raised:
        check(cfn)
    return raised.value.violations


def nested(cfn: GuardCfn, children: dict[str, list[Any]]) -> None:
    cfn.add(
        "root-set",
        [change("Modify", logical, STACK, "False", child=f"child-{logical}") for logical in children],
    )
    for logical, changes in children.items():
        cfn.add(f"child-{logical}", changes)


def test_adds_and_in_place_modifications_pass() -> None:
    cfn = GuardCfn()
    nested(
        cfn, {"NetworkStack": [change("Add", "NewThing", "AWS::SQS::Queue"), change("Modify", "Vpc", "AWS::EC2::VPC")]}
    )
    assert len(check(cfn)) == 1
    assert cfn.deleted == []


def test_a_task_definition_replacement_is_allowed() -> None:
    cfn = GuardCfn()
    nested(cfn, {"ServicesStack": [change("Modify", "TaskDefinitionAdd", TASK, "True")]})
    check(cfn)
    assert cfn.deleted == []


def test_the_task_definition_allow_list_does_not_cover_a_remove_or_another_type() -> None:
    cfn = GuardCfn()
    nested(
        cfn,
        {
            "ServicesStack": [
                change("Remove", "TaskDefinitionAdd", TASK, None),
                change("Modify", "ServiceAdd", "AWS::ECS::Service", "True"),
            ]
        },
    )
    violations = refused(cfn)
    assert any("Remove is not allowed: ServicesStack/TaskDefinitionAdd" in v for v in violations)
    assert any("Replacement=True: ServicesStack/ServiceAdd" in v for v in violations)
    assert cfn.deleted == [{"ChangeSetName": "root-set", "StackName": "root-stack"}]


@pytest.mark.parametrize("rtype", ["AWS::EC2::VPC", "AWS::EC2::Subnet", "AWS::EC2::SecurityGroup"])
@pytest.mark.parametrize(("action", "replacement"), [("Remove", None), ("Modify", "True"), ("Modify", "Conditional")])
def test_the_network_is_never_removed_or_replaced(rtype: str, action: str, replacement: str | None) -> None:
    cfn = GuardCfn()
    nested(cfn, {"NetworkStack": [change(action, "SomeNetworkThing", rtype, replacement)]})
    violations = refused(cfn)
    assert len(violations) == 1
    assert "protected resource (L7)" in violations[0]
    assert "NetworkStack/SomeNetworkThing" in violations[0]


def test_a_protected_type_in_the_root_change_set_is_refused_too() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [change("Remove", "Vpc", "AWS::EC2::VPC", None)])
    assert "protected resource (L7)" in refused(cfn)[0]


@pytest.mark.parametrize(
    ("action", "replacement"),
    [
        ("Remove", None),
        ("Import", None),
        ("Dynamic", None),
        ("Modify", "Conditional"),
        ("Modify", "True"),
        ("Modify", None),
    ],
)
def test_everything_else_is_refused(action: str, replacement: str | None) -> None:
    cfn = GuardCfn()
    nested(cfn, {"DataStack": [change(action, "Thing", "AWS::SQS::Queue", replacement)]})
    assert len(refused(cfn)) == 1


def test_a_refused_replacement_names_its_causes() -> None:
    cfn = GuardCfn()
    entry = change("Modify", "Thing", "AWS::SQS::Queue", "True")
    entry["ResourceChange"]["Details"] = [
        {
            "Target": {"Attribute": "Properties", "Name": "QueueName", "RequiresRecreation": "Always"},
            "Evaluation": "Dynamic",
            "ChangeSource": "ParameterReference",
            "CausingEntity": "SomeParameter",
        }
    ]
    nested(cfn, {"DataStack": [entry]})
    message = " ".join(refused(cfn))
    assert "Properties/QueueName/recreate=Always/eval=Dynamic/ParameterReference/SomeParameter" in message


def policy_change(*extra: dict[str, Any], name: str = "MasterSecretPolicy") -> dict[str, Any]:
    entry: Any = change("Modify", name, POLICY, "True")
    entry["ResourceChange"]["Details"] = [
        {"Target": {"Attribute": "Properties", "Name": "ResourcePolicy", "RequiresRecreation": "Never"}},
        {
            "Target": {"Attribute": "Properties", "Name": "SecretId", "RequiresRecreation": "Always"},
            "Evaluation": "Static",
            "ChangeSource": "ParameterReference",
            "CausingEntity": "MasterSecretArn",
        },
        {
            "Target": {"Attribute": "Properties", "Name": "SecretId", "RequiresRecreation": "Always"},
            "Evaluation": "Dynamic",
            "ChangeSource": "DirectModification",
        },
        *extra,
    ]
    result: dict[str, Any] = entry
    return result


def test_the_master_secret_policy_replacement_is_allowed_only_for_the_secret_arn_parameter() -> None:
    cfn = GuardCfn()
    nested(cfn, {"MigrationStack": [policy_change()]})
    check(cfn)
    assert cfn.deleted == []


@pytest.mark.parametrize(
    "extra",
    [
        {
            "Target": {"Attribute": "Properties", "Name": "SecretId", "RequiresRecreation": "Always"},
            "ChangeSource": "ParameterReference",
            "CausingEntity": "OtherParameter",
        },
        {"Target": {"Attribute": "Properties", "Name": "Other", "RequiresRecreation": "Conditional"}},
    ],
)
def test_the_master_secret_policy_replacement_with_another_cause_is_refused(extra: dict[str, Any]) -> None:
    cfn = GuardCfn()
    nested(cfn, {"MigrationStack": [policy_change(extra)]})
    assert len(refused(cfn)) == 1


def test_the_master_secret_policy_replacement_without_details_is_refused() -> None:
    cfn = GuardCfn()
    entry = change("Modify", "MasterSecretPolicy", POLICY, "True")
    nested(cfn, {"MigrationStack": [entry]})
    assert len(refused(cfn)) == 1


@pytest.mark.parametrize(("stack", "name"), [("OtherStack", "MasterSecretPolicy"), ("MigrationStack", "AnotherPolicy")])
def test_the_master_secret_policy_rule_does_not_cover_another_stack_or_resource(stack: str, name: str) -> None:
    cfn = GuardCfn()
    nested(cfn, {stack: [policy_change(name=name)]})
    assert len(refused(cfn)) == 1


def test_a_nested_stack_change_without_a_change_set_id_is_refused() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [change("Modify", "NetworkStack", STACK, "False")])
    assert "without ChangeSetId" in refused(cfn)[0]


def test_a_stack_inside_a_stack_is_refused() -> None:
    cfn = GuardCfn()
    nested(cfn, {"NetworkStack": [change("Add", "Inner", STACK, None, child="deeper")]})
    cfn.add("deeper", [])
    assert any("nested stack inside a nested stack" in v for v in refused(cfn))


def test_a_change_that_is_not_a_resource_is_refused() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [{"Type": "Other"}])
    assert "unexpected change entry" in refused(cfn)[0]


def test_a_failed_describe_refuses_with_the_code_only() -> None:
    cfn = GuardCfn()
    nested(cfn, {"NetworkStack": []})
    del cfn.sets["child-NetworkStack"]
    assert "ChangeSetNotFound" in refused(cfn)[0]


def test_a_change_set_that_never_settles_is_refused() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [], status="CREATE_IN_PROGRESS")
    sleeps: list[float] = []
    with pytest.raises(cfn_guard.GuardRefusedError, match="CREATE_IN_PROGRESS"):
        cfn_guard.check_root_change_set(cfn, "root-stack", "root-set", sleep=sleeps.append)
    assert len(sleeps) == cfn_guard.TIMEOUT_SECONDS // cfn_guard.POLL_SECONDS


def test_a_failed_change_set_is_refused() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [], status="FAILED")
    assert "FAILED" in refused(cfn)[0]


def test_every_page_is_read() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [])
    cfn.pages["root-set"] = [
        [change("Add", "A", "AWS::SQS::Queue", None)],
        [change("Remove", "B", "AWS::SQS::Queue", None)],
    ]
    assert any("Remove is not allowed: B" in v for v in refused(cfn))


def test_too_many_pages_are_refused() -> None:
    cfn = GuardCfn()
    cfn.add("root-set", [])
    cfn.pages["root-set"] = [[] for _ in range(cfn_guard.MAX_PAGES + 2)]
    assert "too many pages" in refused(cfn)[0]


def test_a_refusal_stands_when_the_delete_fails() -> None:
    cfn = GuardCfn()
    cfn.delete_error = "AccessDenied"
    nested(cfn, {"DataStack": [change("Remove", "Thing", "AWS::SQS::Queue", None)]})
    violations = refused(cfn)
    assert any("AccessDenied" in v and "delete it by hand" in v for v in violations)


def write_allowlist(path: Path, **overrides: Any) -> Path:
    data: dict[str, Any] = {
        "protectedTypes": sorted(cfn_guard.PROTECTED_TYPES),
        "replacements": [{"type": TASK, "idPattern": "^.+$"}],
    }
    data.update(overrides)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_the_shipped_allow_list_loads_and_allows_only_task_definitions_and_the_master_secret_policy() -> None:
    allowlist = cfn_guard.load_allowlist()
    assert [rule.type for rule in allowlist.replacements] == [TASK, POLICY]


def test_an_allow_list_naming_a_protected_type_is_refused(tmp_path: Path) -> None:
    path = write_allowlist(tmp_path / "a.json", replacements=[{"type": "AWS::EC2::Subnet", "idPattern": "^.+$"}])
    with pytest.raises(cfn_guard.GuardRefusedError, match="protected type"):
        cfn_guard.load_allowlist(path)


def test_an_allow_list_that_drops_a_protected_type_is_refused(tmp_path: Path) -> None:
    path = write_allowlist(tmp_path / "a.json", protectedTypes=["AWS::EC2::VPC"])
    with pytest.raises(cfn_guard.GuardRefusedError, match="changes the protected types"):
        cfn_guard.load_allowlist(path)


@pytest.mark.parametrize("content", ["not json", "[]", '{"protectedTypes": []}'])
def test_a_malformed_allow_list_allows_nothing(tmp_path: Path, content: str) -> None:
    path = tmp_path / "a.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(cfn_guard.GuardRefusedError, match="cannot be read"):
        cfn_guard.load_allowlist(path)


def test_a_malformed_allow_list_refuses_the_change_set(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text("nope", encoding="utf-8")
    cfn = GuardCfn()
    cfn.add("root-set", [])
    real = cfn_guard.load_allowlist
    monkeypatch.setattr(cfn_guard, "load_allowlist", lambda: real(path))
    assert "cannot be read" in refused(cfn)[0]
    assert len(cfn.deleted) == 1


CHANGE_SETS = Path(__file__).resolve().parent / "fixtures" / "changesets"


def load_fixture(name: str) -> GuardCfn:
    data = json.loads((CHANGE_SETS / name).read_text(encoding="utf-8"))
    cfn = GuardCfn()
    cfn.add("root-set", data["root"])
    for child, changes in data["nested"].items():
        cfn.add(child, changes)
    return cfn


def test_the_app_change_set_of_a_new_image_tag_passes() -> None:
    cfn = load_fixture("app-task-definition-replacement.json")
    assert len(check(cfn)) == 1
    assert cfn.deleted == []


def test_the_foundation_change_set_that_replaces_a_subnet_and_removes_a_group_is_refused() -> None:
    cfn = load_fixture("foundation-subnet-replacement.json")
    violations = refused(cfn)
    assert len(violations) == 2
    assert all("protected resource (L7)" in v for v in violations)
    assert cfn.deleted == [{"ChangeSetName": "root-set", "StackName": "root-stack"}]
