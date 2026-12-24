"""Builds docs/security-groups-flow.html from data.py, the CloudFormation templates, icons/ and engine.html.

Usage (from the repository root):
    python scripts/diagrams/security-groups/build.py            write the page
    python scripts/diagrams/security-groups/build.py --check    exit 1 when the committed page is not what the sources give
    python scripts/diagrams/security-groups/build.py --out FILE write the page somewhere else

Every protocol, port, peer, rule description, group name and source line on the page is read from
aws/cloudformation/templates/nested/network.yaml and cache.yaml (and the attachments from the templates that use
the groups, plus aws/scripts/cfn_deploy.py). The build fails, and writes nothing, when a security group rule of
those templates has no entry in data.py or an entry names a rule that does not exist, when an arrow names an
unknown rule or a rule has no arrow, when a scene passes 14 nodes or 9 steps, when a box text does not fit, when
an icon is missing or unused, or when the data holds a 12-digit number, an e-mail address or an ARN with an
account. Needs PyYAML (scripts/requirements-dev.txt).
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml
from data import (
    EDGES,
    GROUPS,
    KINDS,
    NO_TRAFFIC,
    NODE,
    NODES,
    RULES,
    SCENES,
    SIZE,
    STACK_NOTES,
    ZONES,
)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CFN = REPO / "aws" / "cloudformation"
NESTED = CFN / "templates" / "nested"
DEPLOY = REPO / "aws" / "scripts" / "cfn_deploy.py"
PAGE = REPO / "docs" / "security-groups-flow.html"
AS_OF = "2026-12-24"
TEMPLATES = {"network": NESTED / "network.yaml", "cache": NESTED / "cache.yaml"}
STACK_OF = {"network": "NetworkStack", "cache": "CacheStack"}
SOURCES = (
    "aws/cloudformation/templates/nested (network, cache, edge, services, ingestion, rotation, database, cluster), "
    "aws/cloudformation/templates/stacks.json, root-foundation.yaml and root-postgres.yaml, "
    "aws/cloudformation/parameters (dev, prod), "
    "aws/scripts/cfn_deploy.py, docs/architecture.md, docs/technical.md, docs/adr"
)
LIMITS = {"nodes": 14, "steps": 9}
PRIVACY = (
    (r"(?<!\d)\d{12}(?!\d)", "12-digit number"),
    (r"[\w.+-]+@[\w-]+\.\w{2,}", "email"),
    (r"arn:aws[\w-]*:[\w-]*:[\w-]*:\d+", "ARN with an account"),
    (r"\bsg-[0-9a-f]{8,}\b", "security group id"),
)
RULE_TYPES = {"AWS::EC2::SecurityGroupIngress": "in", "AWS::EC2::SecurityGroupEgress": "out"}
EMBEDDED = {"SecurityGroupIngress": "in", "SecurityGroupEgress": "out"}


class BuildError(Exception):
    """The sources and the data disagree; nothing is written."""


# ---------------------------------------------------------------- templates
class CfnLoader(yaml.SafeLoader):
    """Safe loader that keeps the CloudFormation short tags as {"Fn::X": value}."""


def _tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
        if suffix == "GetAtt":
            value = str(value).split(".", 1)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)  # type: ignore[arg-type]
    return {name: value}


CfnLoader.add_multi_constructor("!", _tag)


class Source:
    """One YAML file: parsed values and the composed node tree (for line numbers)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.rel = path.relative_to(REPO).as_posix()
        self.text = path.read_text(encoding="utf-8")
        self.lines = self.text.split("\n")
        self.data: dict[str, Any] = yaml.load(self.text, Loader=CfnLoader)  # noqa: S506 - SafeLoader subclass
        self.tree = yaml.compose(self.text, Loader=CfnLoader)  # noqa: S506 - SafeLoader subclass

    def node(self, path: list[Any]) -> tuple[yaml.Node, yaml.Node | None]:
        """The node at a path of mapping keys and sequence indexes, and its key node (None for an index)."""
        node: yaml.Node = self.tree
        key_node = None
        for part in path:
            if isinstance(part, int) and isinstance(node, yaml.SequenceNode):
                node, key_node = node.value[part], None
                continue
            if not isinstance(node, yaml.MappingNode):
                raise BuildError(f"{self.rel}: {'/'.join(map(str, path))} not found")
            for k, v in node.value:
                if k.value == part:
                    node, key_node = v, k
                    break
            else:
                raise BuildError(f"{self.rel}: {'/'.join(map(str, path))} not found")
        return node, key_node

    def lines_of(self, path: list[Any], with_key: bool = True) -> list[int]:
        """First and last line (1-based) of the node at path, blank and comment lines at the end dropped."""
        node, key = self.node(path)
        first = (key if with_key and key is not None else node).start_mark.line + 1
        # end_mark sits on the first token after the node: that line belongs to the node only when the node
        # ends inside it (a flow value); a block node ends on the line before.
        mark = node.end_mark
        end = (
            mark.line + (1 if self.lines[mark.line][: mark.column].strip() else 0)
            if mark.line < len(self.lines)
            else len(self.lines)
        )
        while end > first and (
            not self.lines[end - 1].strip() or self.lines[end - 1].lstrip().startswith("#")
        ):
            end -= 1
        return [first, end]


def read_parameters() -> dict[str, dict[str, str]]:
    out = {}
    for env in ("dev", "prod"):
        data = json.loads(
            (CFN / "parameters" / f"{env}-us-east-2.json").read_text(encoding="utf-8")
        )
        out[env] = {k: str(v) for k, v in data["Parameters"].items()}
    return out


def naming(params: dict[str, dict[str, str]]) -> dict[str, str]:
    values = {k: params["dev"][k] for k in ("StrippedRegion", "Context")}
    for k, v in values.items():
        if params["prod"][k] != v:
            raise BuildError(f"{k} differs between dev and prod; the page assumes one value")
    return values


def resolve_name(value: Any, names: dict[str, str]) -> str:
    text = value["Fn::Sub"] if isinstance(value, dict) else str(value)
    for k, v in names.items():
        text = text.replace("${" + k + "}", v)
    return text.replace("${EnvironmentType}", "<env>")


def env_tokens(params: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Values the page shows per environment, all read from the parameter files."""
    tokens = {}
    for env, p in params.items():
        vpc = ipaddress.ip_network(p["VpcCidr"])
        slices = list(
            vpc.subnets(new_prefix=24)
        )  # !Cidr [VpcCidr, 13, 8] in network.yaml: /24 slices
        hour = lambda cron: re.search(r"cron\(0 (\d+) ", cron).group(1).zfill(2) + ":00"  # noqa: E731
        scheduled = p["NatScheduleEnabled"] == "true"
        off, on, tz = hour(p["NatOffSchedule"]), hour(p["NatOnSchedule"]), p["NatTimeZone"]
        tokens[env] = {
            "<env>": env,
            "<vpc-cidr>": str(vpc),
            "<pub-a>": str(slices[1]),
            "<pub-b>": str(slices[2]),
            "<priv-a>": str(slices[11]),
            "<priv-b>": str(slices[12]),
            "<nat-badge>": f"OFF {off}-{on}" if scheduled else "ALWAYS ON",
            "<nat-text>": (
                f"In {env} the scheduler removes the NAT gateway every night from {off} to {on} ({tz})."
                if scheduled
                else f"In {env} the NAT schedule is disabled and the NAT gateway stays on."
            ),
            "<flow-text>": (
                f"In {env} the VPC flow log lg-{p['StrippedRegion']}-{p['Context']}-ecs-vpc-flow-{env} records every "
                f"dropped packet as REJECT (kept {p['LogRetentionDays']} days)."
                if p["EnableFlowLogs"] == "true"
                else f"{env.capitalize()} has no VPC flow log, so the timeout is the only clue."
            ),
        }
    return tokens


def subnet_check(src: Source) -> None:
    """The page states the /24 slices 1, 2, 11 and 12: make sure the template still uses them."""
    expected = {"PublicSubnetA": 1, "PublicSubnetB": 2, "PrivateSubnetA": 11, "PrivateSubnetB": 12}
    for logical, index in expected.items():
        cidr = src.data["Resources"][logical]["Properties"]["CidrBlock"]["Fn::Select"]
        if cidr[0] != index or cidr[1] != {"Fn::Cidr": [{"Ref": "VpcCidr"}, 13, 8]}:
            raise BuildError(
                f"network.yaml {logical}: CidrBlock is no longer slice {index} of !Cidr [VpcCidr, 13, 8]"
            )


# ---------------------------------------------------------------- rules
def port_value(src: Source, value: Any, roots: dict[str, Source], stack: str) -> int:
    if isinstance(value, dict) and "Ref" in value:
        name = value["Ref"]
        root = roots[stack]
        passed = root.data["Resources"][stack]["Properties"].get("Parameters", {})
        if name in passed:
            raise BuildError(f"{root.rel} passes {name} to {stack}: teach build.py to resolve it")
        return int(src.data["Parameters"][name]["Default"])
    return int(value)


def group_refs(template: str, src: Source) -> dict[str, str]:
    """Logical id or parameter name of each group in a template -> group id of the page."""
    by_logical = {g["logical"]: g["id"] for g in GROUPS if g["logical"]}
    refs = {k: v for k, v in by_logical.items() if k in src.data["Resources"]}
    if template == "cache":
        refs["SvcSecurityGroupId"] = "svc"  # parameter, checked in check_cache_wiring
    return refs


def check_cache_wiring(foundation: Source, postgres: Source) -> None:
    """The services group goes from NetworkStack to CacheStack through an output of the foundation root."""
    output = foundation.data["Outputs"].get("SvcSecurityGroupId", {}).get("Value")
    if output != {"Fn::GetAtt": ["NetworkStack", "Outputs.SvcSecurityGroupId"]}:
        raise BuildError(
            "root-foundation.yaml no longer outputs the services group of NetworkStack"
        )
    params = postgres.data["Resources"]["CacheStack"]["Properties"]["Parameters"]
    if params.get("SvcSecurityGroupId") != {"Ref": "SvcSecurityGroupId"}:
        raise BuildError(
            "root-postgres.yaml no longer passes its SvcSecurityGroupId parameter to CacheStack"
        )


def describe_peer(
    rule: dict[str, Any], refs: dict[str, str], names: dict[str, str]
) -> dict[str, Any]:
    for key in ("SourceSecurityGroupId", "DestinationSecurityGroupId"):
        if key in rule:
            ref = rule[key]["Ref"]
            if ref not in refs:
                raise BuildError(f"rule peer {ref} is not a known group")
            return {"group": refs[ref], "text": names[refs[ref]]}
    cidr = rule.get("CidrIp")
    if cidr is None:
        raise BuildError(f"rule without a peer: {rule}")
    note = {"0.0.0.0/0": "anywhere", "127.0.0.1/32": "loopback, carries no traffic"}.get(cidr, "")
    return {"cidr": cidr, "text": f"{cidr} ({note})" if note else cidr}


def read_rules(
    sources: dict[str, Source], roots: dict[str, Source], names: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Every rule of the templates, matched one to one with RULES."""
    found: dict[tuple[str, ...], dict[str, Any]] = {}
    for template, src in sources.items():
        refs = group_refs(template, src)
        for logical, res in src.data["Resources"].items():
            props = res.get("Properties", {})
            if res["Type"] == "AWS::EC2::SecurityGroup":
                for prop, direction in EMBEDDED.items():
                    for i, rule in enumerate(props.get(prop, [])):
                        found[(template, logical, prop, str(i))] = {
                            "dir": direction,
                            "group": refs[logical],
                            "raw": rule,
                            "lines": src.lines_of(
                                ["Resources", logical, "Properties", prop, i], with_key=False
                            ),
                            "logical": f"{logical}.{prop}[{i}]",
                            "refs": refs,
                            "template": template,
                        }
            elif res["Type"] in RULE_TYPES:
                found[(template, logical)] = {
                    "dir": RULE_TYPES[res["Type"]],
                    "group": refs[props["GroupId"]["Ref"]],
                    "raw": props,
                    "lines": src.lines_of(["Resources", logical]),
                    "logical": logical,
                    "refs": refs,
                    "template": template,
                }
    out: dict[str, dict[str, Any]] = {}
    used: set[tuple[str, ...]] = set()
    for rid, spec in RULES.items():
        key = (
            (spec["template"], *map(str, spec["embedded"]))
            if "embedded" in spec
            else (spec["template"], spec["logical"])
        )
        if key not in found:
            raise BuildError(
                f"data.py rule {rid}: {key} is not a security group rule of the templates"
            )
        used.add(key)
        f = found[key]
        raw, src = f["raw"], sources[f["template"]]
        proto = str(raw["IpProtocol"])
        stack = STACK_OF[f["template"]]
        if proto == "-1":
            ports = "all"
        else:
            lo, hi = (port_value(src, raw[k], roots, stack) for k in ("FromPort", "ToPort"))
            ports = str(lo) if lo == hi else f"{lo}-{hi}"
        out[rid] = {
            "id": rid,
            "group": f["group"],
            "dir": f["dir"],
            "proto": "All" if proto == "-1" else proto.upper(),
            "ports": ports,
            "peer": describe_peer(raw, f["refs"], names),
            "desc": raw.get("Description", ""),
            "file": src.rel,
            "lines": f["lines"],
            "logical": f["logical"],
            "stack": stack,
            "purpose": spec["purpose"],
            "breaks": spec["breaks"],
            "edges": [],
            "seen": [],
        }
    missing = sorted("/".join(k) for k in set(found) - used)
    if missing:
        raise BuildError(
            "security group rules of the templates without an entry in data.py RULES: "
            + ", ".join(missing)
        )
    return out


# ---------------------------------------------------------------- groups and attachments
def read_groups(
    sources: dict[str, Source], names_in: dict[str, str]
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    deploy = DEPLOY.read_text(encoding="utf-8")
    deploy_lines = deploy.split("\n")
    rel_deploy = DEPLOY.relative_to(REPO).as_posix()
    groups, names = [], {}
    cache_ymls: dict[str, Source] = {}
    for g in GROUPS:
        entry = {k: g[k] for k in ("id", "zone", "title", "stack", "why")}
        if g["logical"]:
            src = sources[g["template"]]
            props = src.data["Resources"][g["logical"]]["Properties"]
            entry["name"] = resolve_name(props["GroupName"], names_in)
            entry["desc"] = props["GroupDescription"]
            entry["logical"] = g["logical"]
            entry["file"] = src.rel
            entry["lines"] = src.lines_of(["Resources", g["logical"]])
        else:
            m = re.search(
                r'return f"sgp-\{parameters\[\'StrippedRegion\'\]\}-\{parameters\[\'Context\'\]\}-ecs-default-\{env\}"',
                deploy,
            )
            start = next(
                (
                    i
                    for i, line in enumerate(deploy_lines)
                    if line.startswith("def lock_default_security_group(")
                ),
                None,
            )
            if not m or start is None:
                raise BuildError(
                    "cfn_deploy.py: the default group name or lock_default_security_group changed"
                )
            end = next(
                i for i in range(start + 1, len(deploy_lines)) if deploy_lines[i].startswith("def ")
            )
            while not deploy_lines[end - 1].strip():
                end -= 1
            out_lines = sources["network"].lines_of(["Outputs", "DefaultSecurityGroupId"])
            entry["name"] = (
                f"sgp-{names_in['StrippedRegion']}-{names_in['Context']}-ecs-default-<env>"
            )
            entry["desc"] = (
                "Created by AWS with the VPC; all rules removed and tagged by the deploy step"
            )
            entry["logical"] = "Vpc.DefaultSecurityGroup (output DefaultSecurityGroupId)"
            entry["file"] = sources["network"].rel
            entry["lines"] = out_lines
            entry["lock"] = {"file": rel_deploy, "lines": [start + 1, end]}
        members = []
        for m in g["members"]:
            item = {"label": m["label"], "node": m["node"], "file": m["file"]}
            if "path" in m:
                src = cache_ymls.setdefault(m["file"], Source(REPO / m["file"]))
                item["lines"] = src.lines_of(m["path"])
                text = "\n".join(src.lines[item["lines"][0] - 1 : item["lines"][1]])
                param = {
                    "alb": "AlbSecurityGroupId",
                    "svc": "SvcSecurityGroupId",
                    "job": "JobSecurityGroupId",
                    "db": "DbSecurityGroupId",
                    "cache": "CacheSecurityGroup",
                }[g["id"]]
                if param not in text:
                    raise BuildError(f"{m['file']} {m['path']}: does not reference {param}")
            else:
                hits = [i + 1 for i, line in enumerate(deploy_lines) if re.search(m["regex"], line)]
                if len(hits) != 1:
                    raise BuildError(f"{m['file']}: pattern {m['regex']} found {len(hits)} times")
                item["lines"] = [hits[0], hits[0]]
            members.append(item)
        entry["members"] = members
        names[g["id"]] = entry["name"]
        groups.append(entry)
    return groups, names


# ---------------------------------------------------------------- scenes
def split_flow(flow: list[Any]) -> list[str]:
    out = []
    for item in flow:
        out.extend(item if isinstance(item, list) else [item])
    return out


def build_scenes(rules: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    scenes = []
    errors = []
    for si, sc in enumerate(SCENES):
        cast = sc["cast"]
        if len(cast) > LIMITS["nodes"]:
            errors.append(f"scene {sc['id']}: {len(cast)} nodes (limit {LIMITS['nodes']})")
        if len(sc["steps"]) > LIMITS["steps"]:
            errors.append(f"scene {sc['id']}: {len(sc['steps'])} steps (limit {LIMITS['steps']})")
        steps = []
        for ti, st in enumerate(sc["steps"]):
            flow = split_flow(st.get("flow", []))
            ids = [f.lstrip("~!") for f in flow]
            involved = (
                set(st.get("focus", []))
                | set(st.get("pulse", []))
                | set(st.get("alarm", []))
                | set(st.get("nodes", {}))
            )
            for e in ids:
                if e not in EDGES:
                    errors.append(f"scene {sc['id']} step {ti + 1}: unknown edge {e}")
                    continue
                involved |= {EDGES[e]["from"], EDGES[e]["to"]}
            outside = involved - set(cast)
            if outside:
                errors.append(
                    f"scene {sc['id']} step {ti + 1}: nodes outside the cast: {sorted(outside)}"
                )
            nodes: dict[str, dict[str, Any]] = {}
            for nid in NODES:
                mode = "hidden" if nid not in cast else ("normal" if nid in involved else "standby")
                nodes[nid] = {"mode": mode, **st.get("nodes", {}).get(nid, {})}
            edges = {}
            for eid, e in EDGES.items():
                if eid in ids:
                    edges[eid] = "on"
                elif e.get("state") == "off" or e["from"] not in cast or e["to"] not in cast:
                    edges[eid] = "off"
                else:
                    edges[eid] = "idle"
            step_rules = list(st.get("rules", []))
            for f in flow:
                if f.startswith("~"):
                    continue  # replies need no rule: groups are stateful
                for r in EDGES[f.lstrip("!")].get("rules", []):
                    if r not in step_rules:
                        step_rules.append(r)
            for r in step_rules:
                if r not in rules:
                    errors.append(f"scene {sc['id']} step {ti + 1}: unknown rule {r}")
                elif [si, ti] not in rules[r]["seen"]:
                    rules[r]["seen"].append([si, ti])
            step = {
                "title": st["title"],
                "text": st["text"],
                "nodes": nodes,
                "edges": edges,
                "rules": step_rules,
            }
            for key in ("flow", "pulse", "alarm", "zones", "hold"):
                if key in st:
                    step[key] = st[key]
            for z in st.get("zones", []):
                if z not in {zone["id"] for zone in ZONES}:
                    errors.append(f"scene {sc['id']} step {ti + 1}: unknown zone {z}")
            steps.append(step)
        scenes.append(
            {"id": sc["id"], "tab": sc["tab"], "desc": sc["desc"], "start": "base", "steps": steps}
        )
    if errors:
        raise BuildError("scene data:\n  " + "\n  ".join(errors))
    return scenes, {"base": {"nodes": {}, "edges": {}, "labels": {}}}


def check_edges(rules: dict[str, dict[str, Any]]) -> None:
    errors = []
    for eid, e in EDGES.items():
        for end in ("from", "to"):
            if e[end] not in NODES:
                errors.append(f"edge {eid}: {end} {e[end]} is not a node")
        for r in e.get("rules", []):
            if r not in rules:
                errors.append(f"edge {eid}: unknown rule {r}")
            else:
                rules[r]["edges"].append(eid)
    for rid, r in rules.items():
        if rid in NO_TRAFFIC and r["edges"]:
            errors.append(f"rule {rid} carries no traffic but arrows name it")
        if rid not in NO_TRAFFIC and not r["edges"]:
            errors.append(f"rule {rid}: no arrow depends on it")
        if not r["seen"]:
            errors.append(f"rule {rid}: no step of any scene shows it")
    if errors:
        raise BuildError("edges and rules:\n  " + "\n  ".join(errors))


def check_text_fit() -> None:
    errors = []
    for nid, n in NODES.items():
        w = n.get("w", NODE[0])
        room = w - (52 if n.get("icon") else 12) - 6
        if len(n["title"]) * 7.8 > room:  # widths of a monospace fallback font: the worst case
            errors.append(f"node {nid}: title '{n['title']}' does not fit in {w}")
        if len(n.get("sub", "")) * 6.6 > room:
            errors.append(f"node {nid}: sub '{n['sub']}' does not fit in {w}")
    for z in ZONES:
        if z.get("sg") and len(z["label"]) * 6.0 > z["w"] - 14:  # 10 px monospace
            errors.append(f"zone {z['id']}: label does not fit")
    if errors:
        raise BuildError("text fit:\n  " + "\n  ".join(errors))


def load_icons() -> dict[str, str]:
    used = {n["icon"] for n in NODES.values() if n.get("icon")} | {
        z["icon"] for z in ZONES if z.get("icon")
    }
    used |= {"firewall-light", "cfn-stack"}  # rule table and stacks table
    files = {p.stem: p for p in sorted((HERE / "icons").glob("*.svg"))}
    missing, unused = used - set(files), set(files) - used
    if missing or unused:
        raise BuildError(f"icons: missing {sorted(missing)}, unused {sorted(unused)}")
    return {
        k: "data:image/svg+xml;base64," + base64.b64encode(files[k].read_bytes()).decode("ascii")
        for k in sorted(used)
    }


def stacks_table(
    groups: list[dict[str, Any]], rules: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Which stack creates which group and rule, and which stack or script attaches a group."""
    rows: dict[str, dict[str, Any]] = {}
    registry = json.loads((CFN / "templates" / "stacks.json").read_text(encoding="utf-8"))
    dev = registry["environments"]["dev"]["rootStacks"]
    root = {"cfn_deploy.py": "deploy script (aws/scripts)"}
    for kind, spec in registry["roots"].items():
        for nested in spec["nestedStacks"]:
            root[nested["logicalId"]] = dev[kind].removesuffix("-dev") + "-<env>"
    for name, note in STACK_NOTES.items():
        # A note may name a nested stack with a remark after it, such as "NetworkStack (...)".
        where = root[name.split(" ", 1)[0]]
        rows[name] = {"stack": name, "root": where, "note": note, "creates": [], "attaches": []}
    for g in groups:
        if g["id"] != "default":
            rows[g["stack"]]["creates"].append(g["name"])
        for m in g["members"]:
            owner = (
                "cfn_deploy.py"
                if m["file"].endswith("cfn_deploy.py")
                else {
                    "edge.yaml": "EdgeStack",
                    "services.yaml": "ServicesStack",
                    "ingestion.yaml": "IngestionStack",
                    "rotation.yaml": "RotationStack",
                    "database.yaml": "DatabaseStack",
                    "cache.yaml": "CacheStack",
                }[m["file"].rsplit("/", 1)[1]]
            )
            text = f"{g['name']} on {m['label']}"
            if text not in rows[owner]["attaches"]:
                rows[owner]["attaches"].append(text)
    rows["cfn_deploy.py"]["attaches"].append(
        "removes every rule of sgp-useast2-oecalc-ecs-default-<env>"
    )
    for r in rules.values():
        rows[r["stack"]]["creates"].append(f"rule {r['logical']}")
    return list(rows.values())


def privacy(text: str) -> None:
    hits = [label for pattern, label in PRIVACY if re.search(pattern, text)]
    if hits:
        raise BuildError("private data in the page data: " + ", ".join(hits))


# ---------------------------------------------------------------- page
def render() -> str:
    params = read_parameters()
    names_in = naming(params)
    foundation = Source(CFN / "templates" / "root-foundation.yaml")
    postgres = Source(CFN / "templates" / "root-postgres.yaml")
    roots = {"NetworkStack": foundation, "CacheStack": postgres}
    sources = {k: Source(p) for k, p in TEMPLATES.items()}
    subnet_check(sources["network"])
    check_cache_wiring(foundation, postgres)
    groups, names = read_groups(sources, names_in)
    for z in ZONES:
        if z.get("sg"):
            gid = z["id"].removeprefix("sg-")
            if names.get(gid) != z["label"]:
                raise BuildError(
                    f"zone {z['id']}: label {z['label']} is not the group name {names.get(gid)}"
                )
    rules = read_rules(sources, roots, names)
    scenes, states = build_scenes(rules)
    check_edges(rules)
    check_text_fit()
    icons = load_icons()
    meta = {
        "title": "Security groups: who may talk to whom",
        "subtitle": f"The network rules of the container calculator (ECS on Fargate), drawn from the CloudFormation templates: {len(groups)} security groups, {len(rules)} rules, and the traffic each rule lets through.",
        "asOf": AS_OF,
        "source": SOURCES,
        "size": SIZE,
        "node": NODE,
        "envs": env_tokens(params),
    }
    data = {
        "META": meta,
        "KINDS": KINDS,
        "ZONES": ZONES,
        "NODES": NODES,
        "EDGES": {
            k: {x: y for x, y in v.items() if x != "rules"} | {"rules": v.get("rules", [])}
            for k, v in EDGES.items()
        },
        "STATES": states,
        "SCENES": scenes,
        "GROUPS": groups,
        "RULES": rules,
        "STACKTABLE": stacks_table(groups, rules),
    }
    body = "\n".join(
        f"const {k} = {json.dumps(v, ensure_ascii=False, separators=(',', ':'))};"
        for k, v in data.items()
    )
    privacy(body)
    icon_js = (
        "const ICONS = {\n"
        + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in icons.items())
        + "\n};"
    )
    block = (body + "\n" + icon_js).replace("</", "<\\/")
    engine = (HERE / "engine.html").read_text(encoding="utf-8")
    if engine.count("/*@DATA@*/") != 1:
        raise BuildError("engine.html must hold exactly one /*@DATA@*/ marker")
    return engine.replace("/*@DATA@*/", block)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--check", action="store_true", help="exit 1 when the committed page is stale"
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=PAGE,
        help="output file (default docs/security-groups-flow.html)",
    )
    args = parser.parse_args()
    try:
        page = render()
    except BuildError as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        return 1
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.is_file() else ""
        if current != page:
            print(
                f"{args.out} is stale: run python scripts/diagrams/security-groups/build.py",
                file=sys.stderr,
            )
            return 1
        print(f"{args.out} is up to date")
        return 0
    args.out.write_bytes(page.encode("utf-8"))
    print(f"wrote {args.out} ({len(page) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
