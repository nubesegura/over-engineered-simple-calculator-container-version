"""Layout tests of the root stacks and their nested templates.

Each rule is a small check function that returns a list of violations. Every
test runs the check on the real tree (no violation) and on a seeded violation
under ``fixtures/templates/layout`` (at least one violation). Offline only.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

Template = dict[str, Any]
Loader = Callable[[str | Path], Template]

ROOTS = {"history": "root-history", "foundation": "root-foundation", "postgres": "root-postgres", "app": "root-app"}
ROOT_MAX_BYTES = 45_000
CHILD_MAX_BYTES = 1_000_000  # CloudFormation limit for a template stored in S3 is 1 MB
EXPECTED_NESTED: dict[str, list[str]] = {
    "history": [],
    "foundation": [
        "SecurityStack",
        "NetworkStack",
        "SchedulerStack",
        "RegistryStack",
        "StorageStack",
        "ClusterStack",
    ],
    "postgres": ["DatabaseStack", "RotationStack", "MigrationStack", "CacheStack"],
    "app": ["EdgeStack", "ServicesStack", "IngestionStack", "AlarmsStack", "NightStopStack"],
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


def child_key(template_url: Any) -> str | None:
    """Return the child name ("edge") for a TemplateURL such as nested/edge.yaml."""
    if not isinstance(template_url, str):
        return None
    return Path(template_url).stem


# --------------------------------------------------------------------------
# Check functions
# --------------------------------------------------------------------------


def check_parameters_supplied(
    roots: dict[str, Template],
    parameter_files: dict[str, dict[str, Any]],
    runtime: dict[str, list[str]],
    outputs: list[str],
) -> list[str]:
    """Every root parameter without a default has a source; no file key is unknown.

    Sources: the parameter files, the runtime parameters of the registry and, for the postgres and app roots,
    the outputs of earlier roots. One parameter file feeds every root: a key must be declared by at least one.
    """
    violations: list[str] = []
    declared_anywhere: set[str] = set()
    for root_name, template in sorted(roots.items()):
        params: Template = template.get("Parameters", {})
        declared_anywhere |= set(params)
        for name in sorted(set(runtime.get(root_name, [])) - set(params)):
            violations.append(f"{root_name}: runtime parameter {name} is not declared by the root")
        for name, spec in params.items():
            if "Default" in spec or name in runtime.get(root_name, []):
                continue
            if root_name in ("app", "postgres") and name in outputs:
                continue
            for env, content in sorted(parameter_files.items()):
                if name not in content.get("Parameters", {}):
                    violations.append(f"{root_name}: parameter {name} has no default and no source in {env}")
    for env, content in sorted(parameter_files.items()):
        supplied = set(content.get("Parameters", {}))
        for name in sorted(supplied - declared_anywhere):
            violations.append(f"{env}: parameter file holds {name}, which no root template declares")
        for name in sorted(supplied & {n for names in runtime.values() for n in names}):
            violations.append(f"{env}: parameter file holds the runtime parameter {name}")
    return violations


def check_child_parameters_passed(root: Template, nested: dict[str, Template]) -> list[str]:
    """Every child parameter without a default is passed; every passed name exists."""
    violations: list[str] = []
    for lid, res in nested_stack_resources(root).items():
        key = child_key(res.get("Properties", {}).get("TemplateURL"))
        child = nested.get(key) if key else None
        if child is None:
            violations.append(f"{lid}: no child template for {res.get('Properties', {}).get('TemplateURL')}")
            continue
        passed = set(res.get("Properties", {}).get("Parameters", {}) or {})
        declared: Template = child.get("Parameters", {})
        for name, spec in declared.items():
            if "Default" not in spec and name not in passed:
                violations.append(f"{lid}: child parameter {name} is not passed by the root")
        for name in sorted(passed - set(declared)):
            violations.append(f"{lid}: root passes {name}, which the child does not declare")
    return violations


def check_getatt_outputs(root: Template, nested: dict[str, Template]) -> list[str]:
    """Every GetAtt <NestedStack>.Outputs.<Key> points to an output of that child."""
    violations: list[str] = []
    stacks = nested_stack_resources(root)
    for node in walk(root):
        if not (isinstance(node, dict) and "Fn::GetAtt" in node):
            continue
        target = node["Fn::GetAtt"]
        if isinstance(target, str):
            target = target.split(".", 1)
        if len(target) != 2 or target[0] not in stacks:
            continue
        attribute = str(target[1])
        key = child_key(stacks[target[0]].get("Properties", {}).get("TemplateURL"))
        child = nested.get(key) if key else None
        if not attribute.startswith("Outputs."):
            violations.append(f"{target[0]}: GetAtt of {attribute} is not an Outputs.<Key> reference")
            continue
        output = attribute[len("Outputs.") :]
        if child is None or output not in child.get("Outputs", {}):
            violations.append(f"{target[0]}: output {output} does not exist in the child")
    return violations


def check_no_exports(templates: dict[str, Template]) -> list[str]:
    """No Export on an output and no ImportValue anywhere."""
    violations: list[str] = []
    for name, template in sorted(templates.items()):
        for out_name, out in (template.get("Outputs") or {}).items():
            if "Export" in out:
                violations.append(f"{name}: output {out_name} has an Export")
        if any(isinstance(n, dict) and "Fn::ImportValue" in n for n in walk(template)):
            violations.append(f"{name}: uses Fn::ImportValue")
    return violations


def check_no_foreach(templates: dict[str, Template]) -> list[str]:
    """No Fn::ForEach and no language extensions transform."""
    violations: list[str] = []
    for name, template in sorted(templates.items()):
        transform = template.get("Transform")
        if "AWS::LanguageExtensions" in json.dumps(transform):
            violations.append(f"{name}: uses the AWS::LanguageExtensions transform")
        for node in walk(template):
            if isinstance(node, dict):
                violations.extend(f"{name}: uses {key}" for key in node if str(key).startswith("Fn::ForEach"))
    return violations


def check_sizes(
    sizes: dict[str, int],
    root_names: frozenset[str] = frozenset(ROOTS.values()),
    root_max: int = ROOT_MAX_BYTES,
    child_max: int = CHILD_MAX_BYTES,
) -> list[str]:
    """Each root body is below its limit and every child is below the S3 template limit."""
    violations: list[str] = []
    for name, size in sorted(sizes.items()):
        limit = root_max if name in root_names else child_max
        if size >= limit:
            violations.append(f"{name}: {size} bytes is not below {limit}")
    return violations


def check_template_urls(root: Template, base_dir: Path) -> list[str]:
    """Every TemplateURL is a relative path of an existing file."""
    violations: list[str] = []
    for lid, res in nested_stack_resources(root).items():
        url = res.get("Properties", {}).get("TemplateURL")
        if not isinstance(url, str) or "://" in url or Path(url).is_absolute():
            violations.append(f"{lid}: TemplateURL {url!r} is not a relative local path")
        elif not (base_dir / url).is_file():
            violations.append(f"{lid}: TemplateURL {url} does not exist")
    return violations


def check_root_files(names: list[str], expected: list[str] | None = None) -> list[str]:
    """Exactly the registered root templates exist; there is no extra root or single-template layout."""
    wanted = expected or sorted(f"{name}.yaml" for name in ROOTS.values())
    violations = [f"{name}: unexpected root template" for name in sorted(set(names) - set(wanted))]
    return violations + [f"{name}: root template missing" for name in sorted(set(wanted) - set(names))]


def check_registry(
    stacks: dict[str, Any],
    templates: dict[str, Template],
    templates_dir: Path,
    expected_nested: dict[str, list[str]] = EXPECTED_NESTED,
) -> list[str]:
    """The stack registry matches the templates on disk, the root stack names and the prod policies."""
    violations: list[str] = []
    registered_children: set[str] = set()
    for root_name, spec in sorted(stacks.get("roots", {}).items()):
        template_path = templates_dir.parent / str(spec.get("template"))
        if not template_path.is_file():
            violations.append(f"{root_name}: template {spec.get('template')} does not exist")
            continue
        root = templates.get(template_path.stem)
        if root is None:
            violations.append(f"{root_name}: template {template_path.stem} is not part of the tree")
            continue
        listed = [entry["logicalId"] for entry in spec.get("nestedStacks", [])]
        in_root = list(nested_stack_resources(root))
        if listed != in_root:
            violations.append(f"{root_name}: registry nested stacks {listed} differ from the root {in_root}")
        if listed != expected_nested.get(root_name, listed):
            violations.append(f"{root_name}: nested stacks {listed} are not the designed units")
        for entry in spec.get("nestedStacks", []):
            registered_children.add(Path(entry["template"]).stem)
            child = templates.get(Path(entry["template"]).stem, {})
            serverless = "AWS::Serverless" in json.dumps(child.get("Transform"))
            if bool(entry.get("sam")) != serverless:
                violations.append(f"{entry['logicalId']}: sam flag differs from the Transform of the template")
        if root_name in ("foundation", "postgres"):
            missing = sorted(set(spec.get("outputs", [])) - set(root.get("Outputs", {})))
            extra = sorted(set(root.get("Outputs", {})) - set(spec.get("outputs", [])))
            violations += [f"{root_name}: registry output {name} is not an output of the root" for name in missing]
            violations += [f"{root_name}: root output {name} is not in the registry" for name in extra]
    on_disk = {path.stem for path in (templates_dir / "nested").glob("*.yaml")}
    violations += [f"nested template {name} is not registered" for name in sorted(on_disk - registered_children)]
    for env, spec in sorted(stacks.get("environments", {}).items()):
        for root_name, stack_name in sorted(spec.get("rootStacks", {}).items()):
            if stack_name != f"stk-useast2-oecalc-ecs-{root_name}-{env}":
                violations.append(f"{env}: root stack name {stack_name} does not follow the convention")
    for root_name, policies in sorted(stacks.get("prodStackPolicies", {}).items()):
        for target, file_name in sorted(policies.items()):
            if not (templates_dir / str(file_name)).is_file():
                violations.append(f"{root_name}: policy file {file_name} of {target} does not exist")
    return violations


# --------------------------------------------------------------------------
# Tests on the real tree
# --------------------------------------------------------------------------


def test_parameters_are_supplied(
    history_root: Template,
    foundation_root: Template,
    postgres_root: Template,
    app_root: Template,
    parameter_files: dict[str, Any],
    stacks: dict[str, Any],
) -> None:
    roots = {"history": history_root, "foundation": foundation_root, "postgres": postgres_root, "app": app_root}
    runtime = {name: spec["runtimeParameters"] for name, spec in stacks["roots"].items()}
    outputs = stacks["roots"]["foundation"]["outputs"] + stacks["roots"]["postgres"]["outputs"]
    assert check_parameters_supplied(roots, parameter_files, runtime, outputs) == []


def test_child_parameters_are_passed(
    foundation_root: Template,
    app_root: Template,
    foundation_nested: dict[str, Template],
    app_nested: dict[str, Template],
    postgres_root: Template,
    postgres_nested: dict[str, Template],
) -> None:
    assert check_child_parameters_passed(foundation_root, foundation_nested) == []
    assert check_child_parameters_passed(app_root, app_nested) == []
    assert check_child_parameters_passed(postgres_root, postgres_nested) == []


def test_getatt_outputs_exist(
    foundation_root: Template,
    app_root: Template,
    foundation_nested: dict[str, Template],
    app_nested: dict[str, Template],
    postgres_root: Template,
    postgres_nested: dict[str, Template],
) -> None:
    assert check_getatt_outputs(foundation_root, foundation_nested) == []
    assert check_getatt_outputs(app_root, app_nested) == []
    assert check_getatt_outputs(postgres_root, postgres_nested) == []
    # The wiring is real: the roots read outputs of their children.
    used = [n for r in (foundation_root, app_root) for n in walk(r) if isinstance(n, dict) and "Fn::GetAtt" in n]
    assert len(used) >= 40


def test_no_export_or_import(all_templates: dict[str, Template]) -> None:
    assert len(all_templates) == 19
    assert check_no_exports(all_templates) == []


def test_no_for_each(all_templates: dict[str, Template]) -> None:
    assert check_no_foreach(all_templates) == []


def test_template_sizes(templates_dir: Path) -> None:
    sizes = {path.stem: path.stat().st_size for path in templates_dir.glob("root-*.yaml")}
    sizes.update({path.stem: path.stat().st_size for path in (templates_dir / "nested").glob("*.yaml")})
    assert len(sizes) == 19
    assert check_sizes(sizes) == []


def test_template_urls_exist(foundation_root: Template, app_root: Template, templates_dir: Path) -> None:
    assert len(nested_stack_resources(foundation_root)) == 6
    assert len(nested_stack_resources(app_root)) == 5
    assert check_template_urls(foundation_root, templates_dir) == []
    assert check_template_urls(app_root, templates_dir) == []


def test_registry_matches_templates(
    stacks: dict[str, Any], all_templates: dict[str, Template], templates_dir: Path
) -> None:
    assert check_registry(stacks, all_templates, templates_dir) == []


def test_only_the_registered_roots_exist(templates_dir: Path) -> None:
    assert check_root_files([path.name for path in templates_dir.glob("root*.yaml")]) == []


def test_history_is_kept_and_exists_only_in_dev(history_root: Template, stacks: dict[str, Any]) -> None:
    # UpdateReplacePolicy has no RetainExceptOnCreate value.
    policies = [(r["DeletionPolicy"], r["UpdateReplacePolicy"]) for r in history_root["Resources"].values()]
    assert policies == [("RetainExceptOnCreate", "Retain")] * 3
    assert {env: "history" in spec["rootStacks"] for env, spec in stacks["environments"].items()} == {
        "dev": True,
        "prod": False,
    }


def test_loader_expands_short_tags(cfn_load: Loader, fixtures_dir: Path) -> None:
    data = cfn_load(fixtures_dir / "layout" / "tags_sample.yaml")
    props = data["Resources"]["Sample"]["Properties"]
    assert props["TopicName"] == {"Fn::Sub": "sns-${Name}"}
    assert props["DisplayName"] == {"Fn::GetAtt": ["Other", "Outputs.Key"]}
    assert props["KmsMasterKeyId"] == {"Fn::GetAtt": ["Other", "Arn"]}
    value = props["Tags"][0]["Value"]
    assert value["Fn::If"][0] == "IsProd"
    assert value["Fn::If"][1] == {"Ref": "Name"}
    assert value["Fn::If"][2]["Fn::Join"][1][1] == {"Fn::Select": [0, {"Fn::Split": [",", "a,b"]}]}


# --------------------------------------------------------------------------
# Seeded violations
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def layout(fixtures_dir: Path) -> Path:
    return fixtures_dir / "layout"


def test_defect_parameter_without_source_and_unknown_file_key(cfn_load: Loader, layout: Path) -> None:
    bad = cfn_load(layout / "bad_root.yaml")
    files = {"dev": {"Parameters": {"Provided": "x", "Unknown": "y", "Late": "z"}}}
    violations = check_parameters_supplied({"foundation": bad}, files, {"foundation": ["Ghost", "Late"]}, [])
    assert any("Needed" in v and "no source" in v for v in violations)
    assert any("FromFile" in v for v in violations)
    assert any("Unknown" in v and "no root template declares" in v for v in violations)
    assert any("Ghost" in v and "not declared" in v for v in violations)
    assert any("Late" in v and "runtime parameter" in v and "parameter file" in v for v in violations)


def test_defect_app_output_parameter_needs_a_foundation_output(cfn_load: Loader, layout: Path) -> None:
    bad = cfn_load(layout / "bad_root.yaml")
    files = {"dev": {"Parameters": {"Provided": "x"}}}
    assert check_parameters_supplied({"app": bad}, files, {"app": []}, ["Needed", "FromFile"]) == []
    assert any("Needed" in v for v in check_parameters_supplied({"app": bad}, files, {"app": []}, ["FromFile"]))


def test_defect_child_parameters(cfn_load: Loader, layout: Path) -> None:
    root = cfn_load(layout / "bad_root.yaml")
    nested = {"bad_child": cfn_load(layout / "nested" / "bad_child.yaml")}
    violations = check_child_parameters_passed(root, nested)
    assert any("Required" in v and "not passed" in v for v in violations)
    assert any("Ghost" in v for v in violations)
    assert any(v.startswith("MissingFileStack: no child template") for v in violations)


def test_defect_getatt_of_missing_output_or_plain_attribute(cfn_load: Loader, layout: Path) -> None:
    root = cfn_load(layout / "bad_root.yaml")
    nested = {"bad_child": cfn_load(layout / "nested" / "bad_child.yaml")}
    violations = check_getatt_outputs(root, nested)
    assert any("NoSuchKey" in v for v in violations)
    assert any("StackId" in v and "not an Outputs" in v for v in violations)
    assert any("Other" in v for v in violations)  # the string form is checked as well


def test_defect_export_and_import_in_child(cfn_load: Loader, layout: Path) -> None:
    violations = check_no_exports({"child": cfn_load(layout / "child_with_export.yaml")})
    assert any("Export" in v for v in violations)
    assert any("ImportValue" in v for v in violations)


def test_defect_for_each(cfn_load: Loader, layout: Path) -> None:
    violations = check_no_foreach({"loop": cfn_load(layout / "foreach.yaml")})
    assert any("LanguageExtensions" in v for v in violations)
    assert any("Fn::ForEach::Services" in v for v in violations)


def test_defect_oversized_templates() -> None:
    assert check_sizes({"root-app": 45_000, "edge": 10})
    assert check_sizes({"root-foundation": 10, "edge": 1_000_000})
    assert check_sizes({"root-app": 44_999, "edge": 999_999}) == []
    assert check_sizes({"edge": 45_001}) == []


def test_defect_template_urls(cfn_load: Loader, layout: Path) -> None:
    violations = check_template_urls(cfn_load(layout / "bad_root.yaml"), layout)
    assert any(v.startswith("MissingFileStack:") and "does not exist" in v for v in violations)
    assert any(v.startswith("RemoteStack:") and "not a relative local path" in v for v in violations)
    assert not any(v.startswith("ChildStack:") for v in violations)


def test_defect_registry_against_the_tree(
    layout: Path, all_templates: dict[str, Template], templates_dir: Path
) -> None:
    bad = json.loads((layout / "stacks_bad.json").read_text(encoding="utf-8"))
    violations = check_registry(bad, all_templates, templates_dir)
    assert any("root-missing.yaml does not exist" in v for v in violations)
    assert any(v.startswith("app:") and "differ from the root" in v for v in violations)
    assert any("not registered" in v for v in violations)
    assert any("does not follow the convention" in v for v in violations)
    assert any("missing-policy.json" in v for v in violations)


def test_defect_registry_each_drift_on_a_copy(
    stacks: dict[str, Any], all_templates: dict[str, Template], templates_dir: Path
) -> None:
    sam_flag = copy.deepcopy(stacks)
    sam_flag["roots"]["foundation"]["nestedStacks"][2]["sam"] = False
    assert any("sam flag" in v for v in check_registry(sam_flag, all_templates, templates_dir))
    order = copy.deepcopy(stacks)
    order["roots"]["app"]["nestedStacks"].reverse()
    assert any("differ from the root" in v for v in check_registry(order, all_templates, templates_dir))
    outputs = copy.deepcopy(stacks)
    outputs["roots"]["foundation"]["outputs"].append("Phantom")
    outputs["roots"]["foundation"]["outputs"].remove("VpcId")
    violations = check_registry(outputs, all_templates, templates_dir)
    assert any("Phantom" in v for v in violations)
    assert any("VpcId" in v for v in violations)
    wrong_units = {"foundation": EXPECTED_NESTED["foundation"], "app": ["EdgeStack"]}
    assert any("designed units" in v for v in check_registry(stacks, all_templates, templates_dir, wrong_units))


def test_defect_root_files() -> None:
    assert check_root_files(["root.yaml", "root-app.yaml", "root-history.yaml", "root-postgres.yaml"]) == [
        "root.yaml: unexpected root template",
        "root-foundation.yaml: root template missing",
    ]
    assert check_root_files(
        ["root-app.yaml", "root-foundation.yaml", "root-history.yaml", "root-postgres.yaml", "root-extra.yaml"]
    ) == ["root-extra.yaml: unexpected root template"]


def test_defect_loader_rejects_a_template_that_is_not_a_mapping(cfn_load: Loader, layout: Path) -> None:
    with pytest.raises(TypeError):
        cfn_load(layout / "not_a_mapping.yaml")
