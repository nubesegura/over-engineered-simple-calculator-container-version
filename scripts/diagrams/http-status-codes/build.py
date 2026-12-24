"""Builds docs/http-status-codes-flow-animation.html from data.py, the application code, the templates and engine.html.

Usage (from the repository root):
    python scripts/diagrams/http-status-codes/build.py            write the page
    python scripts/diagrams/http-status-codes/build.py --check    exit 1 when the committed page is not what the sources give
    python scripts/diagrams/http-status-codes/build.py --out FILE write the page somewhere else

What the page states about the application is read from aws/src/backend/calculator_core: every `raise` of an error
class on the request path (its code, status and exact message), the log lines, the JSON keys of the answers, the CORS
headers and the limits. What it states about the load balancer, the services, the alarms and the stacks is read from
aws/cloudformation (templates, parameters, stacks.json). The build fails, and writes nothing, when an error code of the
application has no catalog entry or a catalog entry has no `raise` left, when a source text quoted by a row is gone,
when the rules no longer forward exactly the paths the services mount, when a node names a resource that is not in
the templates, when a scene passes 14 nodes or 9 steps, when a box text does not fit, when an icon is missing or
unused, or when the data holds a 12-digit number, an e-mail address, a URL or an ARN with an account.
Needs PyYAML (scripts/requirements-dev.txt).
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from data import (
    APP_ERRORS,
    AWS_DOCS,
    CODES,
    EDGES,
    KINDS,
    NODE,
    NODES,
    NOT_PRODUCED,
    PRODUCERS,
    SCENES,
    SIZE,
    SUBST,
    ZONES,
)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CFN = REPO / "aws" / "cloudformation"
TEMPLATES = CFN / "templates"
CORE = REPO / "aws" / "src" / "backend" / "calculator_core" / "src" / "calculator_core"
CORE_REL = "aws/src/backend/calculator_core/src/calculator_core"
PAGE = REPO / "docs" / "http-status-codes-flow-animation.html"
AS_OF = "2026-12-24"
SOURCES = (
    "aws/src/backend/calculator_core (adapters/inbound, application, domain, adapters/outbound, config), "
    "aws/cloudformation/templates (edge, services, alarms, cache, database, rotation, security, root-app, stacks.json), "
    "aws/cloudformation/parameters (dev, prod), aws/scripts/smoke_test.py, docs/technical.md, docs/functional.md, "
    "docs/adr/0002; load balancer behavior from the Elastic Load Balancing documentation"
)
LIMITS = {"nodes": 14, "steps": 9}
AWS_IDLE_TIMEOUT_DEFAULT = (
    60  # seconds; Elastic Load Balancing default when idle_timeout.timeout_seconds is not set
)
PRIVACY = (
    (r"(?<!\d)\d{12}(?!\d)", "12-digit number"),
    (r"[\w.+-]+@[\w-]+\.\w{2,}", "email"),
    (r"arn:aws[\w-]*:[\w-]*:[\w-]*:\d+", "ARN with an account"),
    (r"https?://", "URL"),
)
SERVICES = ("add", "sub", "mul", "div", "history")
TG_SUFFIX = {"add": "add", "sub": "sub", "mul": "mul", "div": "div", "history": "hist"}

# Files whose raises can reach an HTTP request, and files that never run in a request (the ingest and migrate
# jobs, local adapters, start-up). A raise of an error class in any other file fails the build.
REQUEST_PATH = (
    "adapters/inbound/http_app.py",
    "adapters/inbound/http_errors.py",
    "domain/operation.py",
    "domain/history.py",
    "application/use_cases/calculate.py",
    "application/use_cases/read_history.py",
    "adapters/outbound/postgres_repository.py",
    "adapters/outbound/dynamodb_repository.py",
    "adapters/outbound/secrets_manager_credentials.py",
    "adapters/outbound/redis_cache.py",
)
NOT_REQUEST_PATH = (
    "application/use_cases/ingest_csv.py",
    "domain/ingestion.py",
    "adapters/outbound/s3_object_store.py",
    "adapters/outbound/migrations.py",
    "config/ingest_job.py",
    "config/migrate_job.py",
    "config/settings.py",
    "config/http_service.py",
)
ERROR_FILES = ("domain/errors.py", "application/errors.py", "adapters/inbound/http_errors.py")

# Log lines shown on the page: key -> (file under calculator_core, start of the format string).
LOG_LINES = {
    "received": ("adapters/inbound/http_app.py", "Request received:"),
    "sent": ("adapters/inbound/http_app.py", "Response sent:"),
    "access": ("adapters/inbound/http_app.py", "%s %s %s %sms"),
    "rejected": ("adapters/inbound/http_app.py", "Request rejected:"),
    "internal": ("adapters/inbound/http_app.py", "Internal error while processing the request:"),
    "redis_get": ("adapters/outbound/redis_cache.py", "Redis cache get error for key"),
    "notify_failed": (
        "adapters/outbound/sns_error_notifier.py",
        "Could not publish the error notification",
    ),
}
# Example values of the JSON answers; build.py fails when the code has a key without an example here.
EXAMPLE = {
    "calculation_id": "<uuid>",
    "operation": "add",
    "a": "2",
    "b": "3",
    "result": "5",
    "occurred_at": "<ISO-8601 time>",
}
STACK_SHORT = {
    "EdgeStack": "EDGE",
    "ServicesStack": "SERVICES",
    "AlarmsStack": "ALARMS",
    "SecurityStack": "SECURITY",
    "CacheStack": "CACHE",
    "DatabaseStack": "DATABASE",
    "RotationStack": "ROTATION",
}


UNPARENTHESIZED_EXCEPT = re.compile(r"^(\s*except\s+)(\w+(?:\s*,\s*\w+)+)(\s*:)", re.MULTILINE)


class BuildError(Exception):
    """The sources and the data disagree; nothing is written."""


# ---------------------------------------------------------------- source files
def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def text_of(path: Path) -> str:
    if not path.is_file():
        raise BuildError(f"{rel(path)} does not exist")
    return path.read_text(encoding="utf-8")


def lines_with(path: Path, needle: str) -> list[int]:
    return [i + 1 for i, line in enumerate(text_of(path).split("\n")) if needle in line]


def short(place: str) -> str:
    """aws/src/backend/calculator_core/src/calculator_core/x.py:3 -> calculator_core/x.py:3 (page text only)."""
    return place.replace(CORE_REL + "/", "calculator_core/")


def where(path: Path, needle: str) -> str:
    hits = lines_with(path, needle)
    if not hits:
        raise BuildError(f"{rel(path)}: text {needle!r} not found")
    shown = ", ".join(map(str, hits[:4])) + (f" (+{len(hits) - 4})" if len(hits) > 4 else "")
    return f"{rel(path)}:{shown}"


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


def template(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.load(text_of(TEMPLATES / name), Loader=CfnLoader)  # noqa: S506 - SafeLoader subclass
    return data


def resolve_name(value: Any, names: dict[str, str]) -> str:
    text = value["Fn::Sub"] if isinstance(value, dict) else str(value)
    for k, v in names.items():
        text = text.replace("${" + k + "}", v)
    return text.replace("${EnvironmentType}", "<env>")


def braces(names: list[str]) -> str:
    """alb-x-add-<env>, alb-x-sub-<env> -> alb-x-{add,sub}-<env>."""
    if len(set(names)) == 1:
        return names[0]
    pre = names[0]
    for n in names[1:]:
        while not n.startswith(pre):
            pre = pre[:-1]
    pre = pre[: pre.rfind("-") + 1]
    post = names[0]
    for n in names[1:]:
        while not n.endswith(post):
            post = post[1:]
    post = post[post.find("-") :] if "-" in post else post
    middle = [n[len(pre) : len(n) - len(post)] for n in names]
    return f"{pre}{{{','.join(middle)}}}{post}"


# ---------------------------------------------------------------- python sources
class Py:
    """One module of calculator_core: text, tree and module-level constants."""

    def __init__(self, sub: str) -> None:
        self.path = CORE / sub
        self.rel = rel(self.path)
        self.text = text_of(self.path)
        try:
            self.tree = ast.parse(self.text)
        except SyntaxError:
            # Python 3.14 accepts `except A, B:` (PEP 758); older parsers need the parentheses. Same lines.
            self.tree = ast.parse(UNPARENTHESIZED_EXCEPT.sub(r"\1(\2)\3", self.text))
        self.consts: dict[str, Any] = {}
        for node in self.tree.body:
            target, value = None, None
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target, value = node.targets[0], node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                target, value = node.target, node.value
            if isinstance(target, ast.Name) and value is not None:
                self.consts[target.id] = literal(value)

    def const(self, name: str) -> Any:
        if self.consts.get(name) is None:
            raise BuildError(f"{self.rel}: constant {name} not found")
        return self.consts[name]

    def cls(self, name: str) -> ast.ClassDef:
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ClassDef) and node.name == name:
                return node
        raise BuildError(f"{self.rel}: class {name} not found")

    def func(self, name: str) -> ast.FunctionDef:
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
                return node  # type: ignore[return-value]
        raise BuildError(f"{self.rel}: function {name} not found")


def literal(node: ast.AST) -> Any:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Decimal"
        and node.args
    ):
        return Decimal(str(literal(node.args[0])))
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def dataclass_default(mod: Py, cls: str, field: str) -> Any:
    for node in mod.cls(cls).body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == field
        ):
            if node.value is None:
                break
            return literal(node.value)
    raise BuildError(f"{mod.rel}: {cls}.{field} has no default")


def keyword_of_call(mod: Py, func: str, keyword: str) -> Any:
    for node in ast.walk(mod.tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == func:
            for kw in node.keywords:
                if kw.arg == keyword:
                    return literal(kw.value)
    raise BuildError(f"{mod.rel}: call {func}(... {keyword}=...) not found")


def dict_keys(func: ast.FunctionDef) -> list[str]:
    for node in ast.walk(func):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            return [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
    raise BuildError(f"function {func.name}: no returned dict")


def render_message(node: ast.AST, mod: Py) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                out.append(str(part.value))
            elif isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name):
                name = part.value.id
                if mod.consts.get(name) is not None:
                    out.append(str(mod.consts[name]))
                elif name in SUBST:
                    out.append(SUBST[name])
                else:
                    raise BuildError(
                        f"{mod.rel}: f-string field {name} has no value (add it to SUBST)"
                    )
            else:
                raise BuildError(f"{mod.rel}: f-string part {ast.dump(part)} not supported")
        return "".join(out)
    raise BuildError(f"{mod.rel} line {node.lineno}: message is not a string")  # type: ignore[attr-defined]


# ---------------------------------------------------------------- application: errors, logs, answers
def error_classes() -> dict[str, dict[str, Any]]:
    classes: dict[str, dict[str, Any]] = {}
    for sub in ERROR_FILES:
        mod = Py(sub)
        for node in mod.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            info: dict[str, Any] = {
                "bases": [b.id for b in node.bases if isinstance(b, ast.Name)],
                "code": None,
                "init": None,
            }
            for item in node.body:
                if (
                    isinstance(item, ast.Assign)
                    and isinstance(item.targets[0], ast.Name)
                    and item.targets[0].id == "code"
                ):
                    info["code"] = literal(item.value)
                if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                    for call in ast.walk(item):
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "__init__"
                            and call.args
                            and isinstance(call.args[0], ast.Constant)
                        ):
                            info["init"] = call.args[0].value
            classes[node.name] = info
    return classes


def ancestry(classes: dict[str, dict[str, Any]], name: str) -> list[str]:
    out, todo = [], [name]
    while todo:
        n = todo.pop(0)
        out.append(n)
        todo.extend(b for b in classes.get(n, {}).get("bases", []) if b in classes)
    return out


def class_attr(classes: dict[str, dict[str, Any]], name: str, attr: str) -> Any:
    for n in ancestry(classes, name):
        if classes[n][attr] is not None:
            return classes[n][attr]
    return None


def check_error_translation() -> None:
    """The page states: InvalidInputError -> 400 with its code; anything else -> 500 INTERNAL_ERROR, notified."""
    errors = Py("adapters/inbound/http_errors.py")
    for func, status in (("input_error_response", 400), ("internal_error_response", 500)):
        calls = [n for n in ast.walk(errors.func(func)) if isinstance(n, ast.Call)]
        if not any(c.args and literal(c.args[0]) == status for c in calls):
            raise BuildError(f"http_errors.py {func} no longer answers {status}")
    app = Py("adapters/inbound/http_app.py")
    if (
        "if isinstance(error, InvalidInputError):" not in app.text
        or "self._notify(error, request_id)" not in app.text
    ):
        raise BuildError(
            "http_app.py: the translation of errors to 400 and 500 changed; review the page"
        )


def app_errors() -> dict[str, dict[str, Any]]:
    """Every raise of an error class on the request path, grouped by error code."""
    classes = error_classes()
    families: dict[str, dict[str, Any]] = {}
    for path in sorted(CORE.rglob("*.py")):
        sub = path.relative_to(CORE).as_posix()
        mod = Py(sub)
        raises = []
        for node in ast.walk(mod.tree):
            if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
                continue
            func = node.exc.func
            if isinstance(func, ast.Name) and func.id in classes:
                raises.append((node, func.id))
        if not raises:
            continue
        if sub in NOT_REQUEST_PATH:
            continue
        if sub not in REQUEST_PATH:
            raise BuildError(
                f"{mod.rel} raises application errors: add it to REQUEST_PATH or NOT_REQUEST_PATH"
            )
        for node, name in raises:
            call = node.exc
            if not isinstance(call, ast.Call):
                raise BuildError(f"{mod.rel}:{node.lineno}: unexpected raise")
            msg = (
                render_message(call.args[0], mod)
                if call.args
                else class_attr(classes, name, "init")
            )
            if msg is None:
                raise BuildError(f"{mod.rel}:{node.lineno}: {name} raised without a message")
            code = class_attr(classes, name, "code")
            status = 400 if "InvalidInputError" in ancestry(classes, name) else 500
            fam = families.setdefault(code, {"status": status, "messages": {}, "classes": set()})
            if fam["status"] != status:
                raise BuildError(f"error code {code} is both 400 and 500")
            fam["classes"].add(name)
            fam["messages"].setdefault(msg, []).append(f"{mod.rel}:{node.lineno}")
    return families


def find_log(key: str) -> dict[str, Any]:
    sub, start = LOG_LINES[key]
    mod = Py(sub)
    hits = []
    for node in ast.walk(mod.tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"debug", "info", "warning", "error", "exception"}
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and node.args[0].value.startswith(start)
        ):
            hits.append(node)
    if len(hits) != 1:
        raise BuildError(f"{mod.rel}: log line starting {start!r} found {len(hits)} times")
    node = hits[0]
    if not isinstance(node.func, ast.Attribute):
        raise BuildError(f"{mod.rel}: log call {start!r} is not logger.<level>()")
    level = {"exception": "ERROR"}.get(node.func.attr, node.func.attr.upper())
    owner = node.func.value
    logger = (
        "calculator_core.access"
        if isinstance(owner, ast.Name) and owner.id == "access_logger"
        else ""
    )
    return {
        "key": key,
        "level": level,
        "fmt": node.args[0].value,  # type: ignore[union-attr]
        "where": short(f"{mod.rel}:{node.lineno}"),
        "logger": logger,
        "trace": node.func.attr == "exception",
        "label": "access line (method path status ms)"
        if logger
        else node.args[0].value.split(":")[0],  # type: ignore[union-attr]
    }


def json_example(keys: list[str], extra: dict[str, str] | None = None) -> str:
    missing = [k for k in keys if k not in EXAMPLE]
    if missing:
        raise BuildError(f"answer keys without an example value in build.py EXAMPLE: {missing}")
    body = {k: EXAMPLE[k] for k in keys} | (extra or {})
    return json.dumps(body, ensure_ascii=False)


# ---------------------------------------------------------------- facts
def read_parameters() -> dict[str, dict[str, str]]:
    out = {}
    for env in ("dev", "prod"):
        data = json.loads(text_of(CFN / "parameters" / f"{env}-us-east-2.json"))
        out[env] = {k: str(v) for k, v in data["Parameters"].items()}
    return out


def attr_of(attrs: list[Any], key: str) -> Any:
    for a in attrs:
        if isinstance(a, dict) and a.get("Key") == key:
            return a.get("Value")
    return None


def edge_facts(names: dict[str, str]) -> dict[str, Any]:
    edge = template("nested/edge.yaml")
    res = edge["Resources"]
    f: dict[str, Any] = {}
    f["alb_name"] = resolve_name(res["LoadBalancer"]["Properties"]["Name"], names)
    attrs = res["LoadBalancer"]["Properties"]["LoadBalancerAttributes"]
    f["desync"] = attr_of(attrs, "routing.http.desync_mitigation_mode")
    if attr_of(attrs, "idle_timeout.timeout_seconds") is not None:
        raise BuildError("edge.yaml now sets the idle timeout: teach build.py to read it")
    f["idle_timeout"] = AWS_IDLE_TIMEOUT_DEFAULT
    f["port"] = int(edge["Parameters"]["ContainerPort"]["Default"])
    https = res["HttpsListener"]["Properties"]
    f["ssl_policy"] = https["SslPolicy"]
    default = https["DefaultActions"]
    if len(default) != 1 or default[0]["Type"] != "fixed-response":
        raise BuildError("edge.yaml: the HTTPS listener default is no longer one fixed response")
    fixed = default[0]["FixedResponseConfig"]
    f["listener_404_code"] = str(fixed["StatusCode"])
    f["listener_404_body"] = fixed["MessageBody"]
    f["listener_404_type"] = fixed["ContentType"]
    redirect = res["HttpListener"]["Properties"]["DefaultActions"]
    if len(redirect) != 1 or redirect[0]["Type"] != "redirect":
        raise BuildError("edge.yaml: the HTTP listener is no longer a redirect only")
    rc = redirect[0]["RedirectConfig"]
    if set(rc) - {"Protocol", "Port", "StatusCode"}:
        raise BuildError(
            "edge.yaml: the redirect changes host, path or query; the page says they are kept"
        )
    f["redirect_proto"], f["redirect_port"] = rc["Protocol"], str(rc["Port"])
    f["redirect_proto_lc"] = rc["Protocol"].lower()
    f["redirect_code"] = str(rc["StatusCode"]).removeprefix("HTTP_")

    pre, tok, paths = [], [], {}
    tgs = {k: v for k, v in res.items() if v["Type"] == "AWS::ElasticLoadBalancingV2::TargetGroup"}
    tg_name = {k: resolve_name(v["Properties"]["Name"], names) for k, v in tgs.items()}
    claims: list[str] = []
    for logical, r in res.items():
        if r["Type"] != "AWS::ElasticLoadBalancingV2::ListenerRule":
            continue
        p = r["Properties"]
        conds = {c["Field"]: c for c in p["Conditions"]}
        rule_paths = conds["path-pattern"]["PathPatternConfig"]["Values"]
        types = [a["Type"] for a in sorted(p["Actions"], key=lambda a: a.get("Order", 0))]
        forward = next(a["TargetGroupArn"]["Ref"] for a in p["Actions"] if a["Type"] == "forward")
        if types == ["forward"] and conds.get("http-request-method", {}).get(
            "HttpRequestMethodConfig", {}
        ).get("Values") == ["OPTIONS"]:
            pre.append(int(p["Priority"]))
            kind = "preflight"
        elif types == ["jwt-validation", "forward"] and "http-request-method" not in conds:
            tok.append(int(p["Priority"]))
            kind = "token"
            cfg = next(a for a in p["Actions"] if a["Type"] == "jwt-validation")[
                "JwtValidationConfig"
            ]
            got = []
            for c in cfg.get("AdditionalClaims", []):
                vals = [
                    "the app client id" if v == {"Ref": "CognitoAppClientId"} else v
                    for v in c["Values"]
                ]
                got.append(f"{c['Name']} equal to {' or '.join(vals)}")
            text = " and ".join(got)
            if claims and claims[0] != text:
                raise BuildError("edge.yaml: the token rules check different claims")
            claims = [text]
        else:
            raise BuildError(f"edge.yaml {logical}: a rule that is neither preflight nor token")
        paths.setdefault(kind, {})[logical] = (set(rule_paths), tg_name[forward])
    if not pre or not tok or max(pre) >= min(tok):
        raise BuildError("edge.yaml: the preflight rules no longer all come before the token rules")
    f["pre_prio"], f["tok_prio"] = f"{min(pre)}-{max(pre)}", f"{min(tok)}-{max(tok)}"
    f["claims"] = claims[0]
    f["tg_names"] = braces([tg_name[f"TargetGroup{s.capitalize()}"] for s in SERVICES])
    hc = {
        k: {
            p: tgs[k]["Properties"].get(p)
            for p in (
                "Protocol",
                "ProtocolVersion",
                "HealthCheckProtocol",
                "HealthCheckPath",
                "HealthCheckIntervalSeconds",
                "HealthCheckTimeoutSeconds",
                "HealthyThresholdCount",
                "UnhealthyThresholdCount",
                "Matcher",
                "TargetGroupAttributes",
            )
        }
        for k in tgs
    }
    first = next(iter(hc.values()))
    if any(v != first for v in hc.values()):
        raise BuildError(
            "edge.yaml: the target groups no longer share protocol and health check settings"
        )
    f["tg_version"] = first["ProtocolVersion"]
    f["hc_proto"], f["hc_path"] = first["HealthCheckProtocol"], first["HealthCheckPath"]
    f["hc_interval"], f["hc_timeout"] = (
        first["HealthCheckIntervalSeconds"],
        first["HealthCheckTimeoutSeconds"],
    )
    f["hc_healthy"], f["hc_unhealthy"] = (
        first["HealthyThresholdCount"],
        first["UnhealthyThresholdCount"],
    )
    f["hc_matcher"] = first["Matcher"]["HttpCode"]
    f["dereg"] = int(
        attr_of(first["TargetGroupAttributes"], "deregistration_delay.timeout_seconds")
    )
    f["_paths"] = paths
    return f


def check_routes(paths: dict[str, dict[str, Any]], prefixes: tuple[str, ...]) -> None:
    """Rules forward exactly the paths the services mount, each to the target group of its service."""
    for kind in ("preflight", "token"):
        rules = paths[kind]
        seen = set()
        for rule_paths, tg in rules.values():
            ops = {p.rsplit("/", 1)[1] for p in rule_paths}
            if len(ops) != 1:
                raise BuildError(f"edge.yaml: a {kind} rule mixes services: {sorted(rule_paths)}")
            op = ops.pop()
            if op not in SERVICES or rule_paths != {f"{x}/{op}" for x in prefixes}:
                raise BuildError(
                    f"edge.yaml: {kind} rule paths {sorted(rule_paths)} are not {prefixes} + /{op}"
                )
            if f"-ecs-{TG_SUFFIX[op]}-" not in tg:
                raise BuildError(f"edge.yaml: {kind} rule of {op} forwards to {tg}")
            seen.add(op)
        if seen != set(SERVICES):
            raise BuildError(
                f"edge.yaml: {kind} rules cover {sorted(seen)}, services are {SERVICES}"
            )


def service_facts(names: dict[str, str], port: int) -> dict[str, Any]:
    svc = template("nested/services.yaml")
    res = svc["Resources"]
    f: dict[str, Any] = {}
    services = [res[f"Service{s.capitalize()}"]["Properties"] for s in SERVICES]
    desired = services[0]["DesiredCount"]
    if any(p["DesiredCount"] != desired for p in services):
        raise BuildError("services.yaml: DesiredCount differs between services")
    f["min_healthy"] = services[0]["DeploymentConfiguration"]["MinimumHealthyPercent"]
    if not services[0]["DeploymentConfiguration"]["DeploymentCircuitBreaker"]["Enable"]:
        raise BuildError("services.yaml: the circuit breaker is off; the page says it rolls back")
    f["grace"] = int(svc["Parameters"]["HealthCheckGracePeriodSeconds"]["Default"])
    root = template("root-app.yaml")
    passed = root["Resources"]["ServicesStack"]["Properties"].get("Parameters", {})
    if desired != {"Ref": "ServiceDesiredCount"} or passed.get("ServiceDesiredCount") != desired:
        raise BuildError(
            "services.yaml: DesiredCount is no longer the ServiceDesiredCount parameter"
        )
    counts = {p["ServiceDesiredCount"] for p in read_parameters().values()}
    if len(counts) != 1:
        raise BuildError(
            "ServiceDesiredCount differs between dev and prod; the page assumes one value"
        )
    f["desired"] = int(counts.pop())
    if "HealthCheckGracePeriodSeconds" in passed:
        raise BuildError(
            "root-app.yaml passes HealthCheckGracePeriodSeconds: teach build.py to resolve it"
        )
    if int(svc["Parameters"]["ContainerPort"]["Default"]) != port:
        raise BuildError("services.yaml and edge.yaml disagree on the container port")
    f["svc_names"] = braces([resolve_name(p["ServiceName"], names) for p in services])
    f["log_group"] = braces(
        [
            resolve_name(res[f"LogGroup{s.capitalize()}"]["Properties"]["LogGroupName"], names)
            for s in SERVICES
        ]
    )
    for s in SERVICES:
        env = res[f"TaskDefinition{s.capitalize()}"]["Properties"]["ContainerDefinitions"][0][
            "Environment"
        ]
        origin = next((e["Value"] for e in env if e.get("Name") == "CORS_ALLOWED_ORIGIN"), None)
        if origin != {"Ref": "WebOrigin"}:
            raise BuildError(
                f"services.yaml: CORS_ALLOWED_ORIGIN of {s} is not the WebOrigin parameter"
            )
    return f


def alarm_text(res: dict[str, Any], logical: str, names: dict[str, str]) -> str:
    p = res[logical]["Properties"]
    tokens = {"AlarmAlb5xxCount": "<alb5xx>", "AlarmTarget5xxCount": "<t5xx>"}
    th = p["Threshold"]
    threshold = tokens[th["Ref"]] if isinstance(th, dict) else str(th)
    word = {
        "GreaterThanOrEqualToThreshold": "at least",
        "GreaterThanThreshold": "above",
        "LessThanThreshold": "below",
    }[p["ComparisonOperator"]]
    minutes = int(p["Period"]) * int(p["EvaluationPeriods"]) // 60
    span = f"for {minutes} minutes" if int(p["EvaluationPeriods"]) > 1 else f"in {minutes} minutes"
    if int(p.get("DatapointsToAlarm", p["EvaluationPeriods"])) != int(p["EvaluationPeriods"]):
        raise BuildError(f"alarms.yaml {logical}: DatapointsToAlarm differs from EvaluationPeriods")
    stat = {"Sum": "sum", "Minimum": "minimum", "Maximum": "maximum", "Average": "average"}[
        p["Statistic"]
    ]
    missing = " (missing data counts as breaching)" if p["TreatMissingData"] == "breaching" else ""
    name = resolve_name(p["AlarmName"], names)
    return f"{name} when {p['MetricName']} {stat} is {word} {threshold} {span}{missing}"


def alarm_facts(names: dict[str, str]) -> dict[str, Any]:
    res = template("nested/alarms.yaml")["Resources"]
    if res["Alb5xxAlarm"]["Properties"]["MetricName"] != "HTTPCode_ELB_5XX_Count":
        raise BuildError("alarms.yaml: Alb5xxAlarm no longer watches HTTPCode_ELB_5XX_Count")
    if res["Target5xxAlarm"]["Properties"]["MetricName"] != "HTTPCode_Target_5XX_Count":
        raise BuildError("alarms.yaml: Target5xxAlarm no longer watches HTTPCode_Target_5XX_Count")
    hosts = [alarm_text(res, f"HealthyHostsAlarm{s.capitalize()}", names) for s in SERVICES]
    generic = {h.replace(f"-{s}-", "-<svc>-") for h, s in zip(hosts, SERVICES, strict=True)}
    if len(generic) != 1:
        raise BuildError("alarms.yaml: the healthy hosts alarms differ between services")
    return {
        "alarm_alb": alarm_text(res, "Alb5xxAlarm", names),
        "alarm_target": alarm_text(res, "Target5xxAlarm", names),
        "alarm_hosts": generic.pop().replace("<svc>", "{" + ",".join(SERVICES) + "}"),
    }


def facts() -> tuple[dict[str, Any], dict[str, dict[str, str]], dict[str, Any]]:
    params = read_parameters()
    names = {k: params["dev"][k] for k in ("StrippedRegion", "Context")}
    for k, v in names.items():
        if params["prod"][k] != v:
            raise BuildError(f"{k} differs between dev and prod; the page assumes one value")
    f = edge_facts(names)
    paths = f.pop("_paths")
    f |= service_facts(names, f["port"])
    f |= alarm_facts(names)

    app = Py("adapters/inbound/http_app.py")
    errors = Py("adapters/inbound/http_errors.py")
    service = Py("config/http_service.py")
    prefixes = app.const("API_PREFIXES")
    check_routes(paths, prefixes)
    if app.const("HEALTH_PATH") != f["hc_path"]:
        raise BuildError(
            "the health check path of the target groups is not HEALTH_PATH of http_app.py"
        )
    if service.const("PORT") != f["port"]:
        raise BuildError("http_service.py PORT is not the container port of the templates")
    mapping = next(
        node.value
        for node in service.tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "_CALCULATION_SERVICES"
    )
    if not isinstance(mapping, ast.Dict):
        raise BuildError("http_service.py: _CALCULATION_SERVICES is no longer a dict")
    calc = [literal(k).removeprefix("calc-") for k in mapping.keys if k is not None]
    if [*calc, "history"] != list(SERVICES):
        raise BuildError(f"http_service.py serves {calc} + history, the page expects {SERVICES}")

    check_error_translation()
    f["max_body"] = app.const("MAX_BODY_BYTES")
    f["max_logged"] = app.const("MAX_LOGGED_CHARS")
    f["cors_methods"] = dataclass_default(app, "HttpAppConfig", "cors_allowed_methods")
    f["cors_headers"] = dataclass_default(app, "HttpAppConfig", "cors_allowed_headers")
    f["cors_max_age"] = dataclass_default(app, "HttpAppConfig", "cors_max_age_seconds")
    if "status_code=204," not in app.text:
        raise BuildError("http_app.py: the preflight no longer answers 204")
    f["generic_message"] = errors.const("GENERIC_MESSAGE")
    f["nf_code"], f["nf_message"] = (
        errors.const("_STATUS_CODES")[404],
        errors.const("_STATUS_MESSAGES")[404],
    )
    f["ma_code"], f["ma_message"] = (
        errors.const("_STATUS_CODES")[405],
        errors.const("_STATUS_MESSAGES")[405],
    )
    history = Py("application/use_cases/read_history.py")
    f["default_limit"], f["max_limit"] = (
        history.const("DEFAULT_LIMIT"),
        history.const("MAX_LIMIT"),
    )
    redis = Py("adapters/outbound/redis_cache.py")
    f["redis_timeout_ms"] = round(redis.const("DEFAULT_SOCKET_TIMEOUT_SECONDS") * 1000)
    port = Py("application/ports/cache.py")
    f["cache_ttl"] = port.const("DEFAULT_CACHE_TTL_SECONDS")
    status_literal = next(
        node.value
        for node in port.tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "CacheStatus"
    )
    if not isinstance(status_literal, ast.Subscript):
        raise BuildError("ports/cache.py: CacheStatus is no longer a Literal[...]")
    f["cache_statuses"] = ", ".join(literal(e) for e in status_literal.slice.elts)  # type: ignore[attr-defined]
    pg = Py("adapters/outbound/postgres_repository.py")
    f["db_connect_timeout"] = pg.const("DEFAULT_CONNECT_TIMEOUT_SECONDS")
    f["pool_timeout"] = keyword_of_call(pg, "ConnectionPool", "timeout")
    init = pg.cls("RotatingConnector").body
    connector_init = next(
        n for n in init if isinstance(n, ast.FunctionDef) and n.name == "__init__"
    )
    defaults = dict(
        zip(
            [a.arg for a in connector_init.args.args][-len(connector_init.args.defaults) :],
            [literal(d) for d in connector_init.args.defaults],
            strict=True,
        )
    )
    f["cred_attempts"] = defaults["max_attempts"]
    f["secret_ttl"] = round(
        Py("adapters/outbound/secrets_manager_credentials.py").const("DEFAULT_TTL_SECONDS")
    )
    f["keepalive"] = service.const("KEEP_ALIVE_SECONDS")
    if f["keepalive"] <= f["idle_timeout"]:
        raise BuildError(
            "the task keep-alive is no longer longer than the load balancer idle timeout"
        )
    backend = Py("config/settings.py").const("BACKEND_NAME")
    ser = Py("adapters/serialization.py")
    calc_keys = dict_keys(ser.func("calculation_to_json"))
    f["calc_body"] = json_example(calc_keys, {"backend": backend})
    if '{**calculation_to_json(calculation), "backend": backend}' not in ser.text:
        raise BuildError(
            "serialization.py: the calculation answer is no longer the calculation plus backend"
        )
    item = json.loads(json_example([*calc_keys, "occurred_at"]))
    hist_keys = dict_keys(ser.func("history_to_json"))
    if hist_keys != ["items", "next_cursor"]:
        raise BuildError(f"serialization.py: history answer keys are {hist_keys}")
    f["history_body"] = json.dumps({"items": [item], "next_cursor": "<opaque> or null"})

    cache = template("nested/cache.yaml")["Resources"]
    f["redis_name"] = resolve_name(
        cache["ReplicationGroup"]["Properties"]["ReplicationGroupId"], names
    )
    db = template("nested/database.yaml")["Resources"]
    f["rds_name"] = resolve_name(db["DbInstanceDev"]["Properties"]["DBInstanceIdentifier"], names)
    rot = template("nested/rotation.yaml")["Resources"]
    f["secret_name"] = resolve_name(rot["AppSecretDev"]["Properties"]["Name"], names)
    sec = template("nested/security.yaml")["Resources"]
    f["topic_name"] = resolve_name(sec["AlertsTopic"]["Properties"]["TopicName"], names)

    registry = json.loads(text_of(TEMPLATES / "stacks.json"))
    f["access_logs"] = "off" if not registry.get("albAccessLogsBucketParameter") else "on"
    waf_prod = (registry.get("webAclArnParameter") or {}).get("prod")
    f["waf_prod"] = (
        "the prod parameter name in stacks.json is empty"
        if not waf_prod
        else "read from the SSM parameter named in stacks.json"
    )
    root = text_of(TEMPLATES / "root-app.yaml")
    if 'Assert: !Equals [!Ref WebAclArn, ""]' not in root:
        raise BuildError("root-app.yaml no longer forbids a web ACL in dev")

    envs = {}
    for env, p in params.items():
        envs[env] = {
            "<env>": env,
            "<alb5xx>": p["AlarmAlb5xxCount"],
            "<t5xx>": p["AlarmTarget5xxCount"],
            "<retention>": p["LogRetentionDays"],
            "<waf>": "NONE" if env == "dev" else ("NOT YET" if not waf_prod else "ACTIVE"),
            "<waf-text>": "no web ACL in dev (rule DevInvariants)"
            if env == "dev"
            else ("no web ACL published for prod yet" if not waf_prod else "web ACL associated"),
            "<app-root>": registry["environments"][env]["rootStacks"]["app"],
            "<foundation-root>": registry["environments"][env]["rootStacks"]["foundation"],
            "<postgres-root>": registry["environments"][env]["rootStacks"]["postgres"],
        }
    return f, envs, registry


# ---------------------------------------------------------------- formatting
def fmt(value: Any, f: dict[str, Any]) -> Any:
    if isinstance(value, str):

        def sub(m: re.Match[str]) -> str:
            if m.group(1) not in f:
                raise BuildError(f"unknown fact [[{m.group(1)}]]")
            return str(f[m.group(1)])

        return re.sub(r"\[\[(\w+)\]\]", sub, value)
    if isinstance(value, list):
        return [fmt(v, f) for v in value]
    if isinstance(value, tuple):
        return tuple(fmt(v, f) for v in value)
    if isinstance(value, dict):
        return {k: fmt(v, f) for k, v in value.items()}
    return value


# ---------------------------------------------------------------- catalog
def ordered(messages: dict[str, list[str]], kind: str) -> list[dict[str, Any]]:
    """Messages in source order (file, then line), each with its places sorted."""

    def key(place: str) -> tuple[str, int]:
        file, line = place.rsplit(":", 1)
        return file, int(line)

    items = [{"text": m, "where": sorted(w, key=key), "kind": kind} for m, w in messages.items()]
    items.sort(key=lambda i: key(i["where"][0]))
    for i in items:
        i["where"] = [short(w) for w in i["where"]]
    return items


def catalog(f: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    families = app_errors()
    errors: list[str] = []
    for code in families:
        if code not in APP_ERRORS:
            errors.append(
                f"error code {code} is raised in the code but has no entry in data.py APP_ERRORS"
            )
    for code in APP_ERRORS:
        if code not in families:
            errors.append(f"APP_ERRORS {code}: no raise of it is left in the code")
    if errors:
        raise BuildError("application errors:\n  " + "\n  ".join(errors))
    internal = families.pop("INTERNAL_ERROR")
    if internal["status"] != 500 or any(v["status"] != 400 for v in families.values()):
        raise BuildError("an input error is no longer 400, or INTERNAL_ERROR is no longer 500")
    app_py = Py("adapters/inbound/http_app.py")
    if 'else "Unexpected error."' not in app_py.text:
        raise BuildError("http_app.py: the alert message of unexpected errors changed")
    unexpected = short(where(app_py.path, 'else "Unexpected error."'))
    f = dict(f)
    f["app_500_when"] = fmt(APP_ERRORS["INTERNAL_ERROR"]["when"], f)
    f["app_500_cause"] = fmt(APP_ERRORS["INTERNAL_ERROR"]["cause"], f)
    rows: list[dict[str, Any]] = []
    for code, fam in families.items():
        spec = APP_ERRORS[code]
        rows.append(
            {
                "id": code,
                "code": 400,
                "reason": f"Bad Request ({code})",
                "producer": "app",
                "when": spec["when"],
                "body": '{"error": {"code": "'
                + code
                + '", "message": "<message>", "request_id": "<id>"}}',
                "messages": ordered(fam["messages"], "client"),
                "headers": "CORS headers.",
                "logs": ["received", "rejected", "sent", "access"],
                "see": "WARNING 'Request rejected' in the service log group; HTTPCode_Target_4XX_Count. No alarm, no e-mail.",
                "cause": spec["cause"],
                "scene": spec["scene"],
                "src": [
                    (
                        "aws/src/backend/calculator_core/src/calculator_core/adapters/inbound/http_errors.py",
                        "return error_response(400, error.code",
                    ),
                ],
            }
        )
    for row in CODES:
        r = dict(row)
        if r["id"] == "500-app":
            r["messages"] = ordered(internal["messages"], "alert") + [
                {"text": "Unexpected error.", "where": [unexpected], "kind": "alert"}
            ]
        rows.append(r)
    out = []
    for r in rows:
        r = fmt(r, f)
        code = r["code"]
        r["code"] = int(code) if isinstance(code, str) and code.isdigit() else code
        r["src"] = [short(where(REPO / file, needle)) for file, needle in r.get("src", [])]
        r["docs"] = [AWS_DOCS[d] for d in r.get("docs", [])]
        if r.get("aws") and not r["docs"]:
            raise BuildError(f"code row {r['id']}: aws=True needs docs")
        if r["producer"] not in PRODUCERS:
            raise BuildError(f"code row {r['id']}: unknown producer {r['producer']}")
        r["cls"] = f"{str(r['code'])[0]}xx"
        r.setdefault("aws", False)
        r.setdefault("inactive", False)
        r.setdefault("messages", [])
        out.append(r)
    out.sort(key=lambda r: r["code"])
    alias = {"INTERNAL_ERROR": "500-app"}
    return out, alias


# ---------------------------------------------------------------- scenes
def split_flow(flow: list[Any]) -> list[str]:
    out = []
    for item in flow:
        out.extend(item if isinstance(item, list) else [item])
    return out


def node_stacks(registry: dict[str, Any]) -> dict[str, list[str]]:
    """Node id -> nested stacks that deploy its resources (checked against the templates)."""
    nested = {}
    for root, spec in registry["roots"].items():
        for st in spec["nestedStacks"]:
            nested[st["template"].removeprefix("templates/")] = (st["logicalId"], root)
    out: dict[str, list[str]] = {}
    for nid, n in NODES.items():
        if "res" not in n:
            continue
        if n["res"] is None:
            out[nid] = ["other"]
            continue
        tpl, logicals = n["res"]
        resources = template(tpl)["Resources"]
        missing = [x for x in logicals if x not in resources]
        if missing:
            raise BuildError(f"node {nid}: {missing} not in {tpl}")
        if tpl not in nested:
            raise BuildError(f"node {nid}: {tpl} is not a nested stack of stacks.json")
        out[nid] = [nested[tpl][0]]
    return out


def build_scenes(
    rows: list[dict[str, Any]],
    alias: dict[str, str],
    f: dict[str, Any],
    stacks_of: dict[str, list[str]],
) -> list[dict[str, Any]]:
    row_ids = {r["id"] for r in rows}
    scenes, errors = [], []
    for sc in SCENES:
        cast = sc["cast"]
        if len(cast) > LIMITS["nodes"]:
            errors.append(f"scene {sc['id']}: {len(cast)} nodes (limit {LIMITS['nodes']})")
        if len(sc["steps"]) > LIMITS["steps"]:
            errors.append(f"scene {sc['id']}: {len(sc['steps'])} steps (limit {LIMITS['steps']})")
        unknown = [c for c in cast if c not in NODES]
        if unknown:
            errors.append(f"scene {sc['id']}: unknown nodes {unknown}")
        steps = []
        trail: set[str] = set()  # edges already travelled in this scene (scenes with trail=True)
        for ti, raw in enumerate(sc["steps"]):
            st = fmt(raw, f)
            flow = split_flow(st.get("flow", []))
            ids = [x.lstrip("~!") for x in flow]
            involved = (
                set(st.get("pulse", [])) | set(st.get("alarm", [])) | set(st.get("nodes", {}))
            )
            for e in ids:
                if e not in EDGES:
                    errors.append(f"scene {sc['id']} step {ti + 1}: unknown edge {e}")
                    continue
                involved |= {EDGES[e]["from"], EDGES[e]["to"]}
            decide = None
            if "decide" in st:
                node, code, tone, *who = st["decide"]
                involved.add(node)
                if who and PRODUCERS.get(who[0], {}).get("node") != node:
                    errors.append(
                        f"scene {sc['id']} step {ti + 1}: producer {who[0]} is not drawn as {node}"
                    )
                prod = (
                    PRODUCERS[who[0]]["title"]
                    if who and who[0] in PRODUCERS
                    else next(
                        (p["title"] for p in PRODUCERS.values() if p["node"] == node),
                        NODES[node]["title"],
                    )
                )
                decide = {"node": node, "code": code, "tone": tone, "by": prod}
            stack_badge: dict[str, str] = {}
            if "stack" in st:
                wanted = st["stack"] if isinstance(st["stack"], list) else [st["stack"]]
                for nid in cast:
                    owners = stacks_of.get(nid, [])
                    if "all" in wanted or set(owners) & set(wanted):
                        involved.add(nid)
                        stack_badge[nid] = (
                            "OTHER REPO" if owners == ["other"] else STACK_SHORT[owners[0]]
                        )
                if not stack_badge:
                    errors.append(
                        f"scene {sc['id']} step {ti + 1}: stack {wanted} has no node in the cast"
                    )
            kept = {e for e in trail if e not in ids}
            for e in kept:
                involved |= {EDGES[e]["from"], EDGES[e]["to"]}
            if sc.get("trail"):
                trail |= {x.lstrip("~") for x in flow if not x.startswith("!")}
            outside = involved - set(cast)
            if outside:
                errors.append(
                    f"scene {sc['id']} step {ti + 1}: nodes outside the cast: {sorted(outside)}"
                )
            nodes: dict[str, dict[str, Any]] = {}
            for nid in NODES:
                mode = "hidden" if nid not in cast else ("normal" if nid in involved else "standby")
                nodes[nid] = {"mode": mode, **st.get("nodes", {}).get(nid, {})}
                if nid in stack_badge:
                    nodes[nid] |= {"badge": stack_badge[nid], "bk": "info"}
            if decide:
                nodes[decide["node"]] |= {
                    "badge": decide["code"],
                    "bk": decide["tone"],
                    "decider": True,
                }
            edges = {}
            for eid, e in EDGES.items():
                if eid in ids or eid in kept:
                    edges[eid] = "on"
                elif e["from"] not in cast or e["to"] not in cast:
                    edges[eid] = "off"
                elif eid in st.get("edges", {}):
                    edges[eid] = st["edges"][eid]
                elif e.get("state") == "off":
                    edges[eid] = "off"
                else:
                    edges[eid] = "idle"
            codes = []
            for c in st.get("codes", []):
                c = alias.get(c, c)
                if c not in row_ids:
                    errors.append(f"scene {sc['id']} step {ti + 1}: unknown code row {c}")
                codes.append(c)
            for k in st.get("logs", []):
                if k not in LOG_LINES:
                    errors.append(f"scene {sc['id']} step {ti + 1}: unknown log line {k}")
            step = {
                "title": st["title"],
                "text": st["text"],
                "nodes": nodes,
                "edges": edges,
                "labels": st.get("labels", {}),
                "codes": codes,
                "logs": st.get("logs", []),
            }
            if decide:
                step["decide"] = decide
            if "stack" in st:
                step["stack"] = st["stack"] if isinstance(st["stack"], list) else [st["stack"]]
            for key in ("flow", "pulse", "alarm", "hold"):
                if key in st:
                    step[key] = st[key]
            steps.append(step)
        scenes.append(
            {
                "id": sc["id"],
                "tab": sc["tab"],
                "cls": sc["cls"],
                "desc": fmt(sc["desc"], f),
                "start": "base",
                "steps": steps,
            }
        )
    index = {s["id"]: i for i, s in enumerate(scenes)}
    for r in rows:
        sid, step = r["scene"]
        if sid not in index or not 1 <= step <= len(scenes[index[sid]]["steps"]):
            errors.append(f"code row {r['id']}: scene {sid} step {step} does not exist")
            continue
        if r["id"] not in scenes[index[sid]]["steps"][step - 1]["codes"]:
            errors.append(f"code row {r['id']}: scene {sid} step {step} does not name it in codes")
        r["scene"] = [index[sid], step - 1]
    if errors:
        raise BuildError("scene data:\n  " + "\n  ".join(errors))
    return scenes


def check_text_fit(nodes: dict[str, Any], zones: list[dict[str, Any]]) -> None:
    errors = []
    for nid, n in nodes.items():
        w = n.get("w", NODE[0])
        room = w - (52 if n.get("icon") else 12) - 6
        if len(n["title"]) * 7.8 > room:  # widths of a monospace fallback font: the worst case
            errors.append(f"node {nid}: title '{n['title']}' does not fit in {w}")
        if len(n.get("sub", "")) * 6.6 > room:
            errors.append(f"node {nid}: sub '{n['sub']}' does not fit in {w}")
    for z in zones:
        label = z["label"].replace("<env>", "prod")
        if len(label) * 7.2 > z["w"] - (40 if z.get("icon") else 10) - 8:
            errors.append(f"zone {z['id']}: label does not fit")
    if errors:
        raise BuildError("text fit:\n  " + "\n  ".join(errors))


def load_icons() -> dict[str, str]:
    used = {n["icon"] for n in NODES.values() if n.get("icon")} | {
        z["icon"] for z in ZONES if z.get("icon")
    }
    used |= {"cfn-stack"}  # stacks table
    files = {p.stem: p for p in sorted((HERE / "icons").glob("*.svg"))}
    missing, unused = used - set(files), set(files) - used
    if missing or unused:
        raise BuildError(f"icons: missing {sorted(missing)}, unused {sorted(unused)}")
    return {
        k: "data:image/svg+xml;base64," + base64.b64encode(files[k].read_bytes()).decode("ascii")
        for k in sorted(used)
    }


def stacks_table(registry: dict[str, Any], stacks_of: dict[str, list[str]]) -> list[dict[str, Any]]:
    rows = []
    for root, spec in registry["roots"].items():
        for st in spec["nestedStacks"]:
            nodes = [nid for nid, owners in stacks_of.items() if st["logicalId"] in owners]
            if not nodes:
                continue
            tpl = st["template"].removeprefix("templates/")
            resources = template(tpl)["Resources"]
            items = []
            for nid in nodes:
                items.append(
                    {"node": nid, "title": NODES[nid]["title"], "logicals": NODES[nid]["res"][1]}
                )
            rows.append(
                {
                    "stack": st["logicalId"],
                    "root": root,
                    "rootName": f"<{root}-root>",
                    "template": f"aws/cloudformation/{st['template']}",
                    "count": len(resources),
                    "items": items,
                }
            )
    other = [nid for nid, owners in stacks_of.items() if owners == ["other"]]
    rows.append(
        {
            "stack": "Other repositories",
            "root": "",
            "rootName": "",
            "template": "",
            "count": 0,
            "items": [{"node": nid, "title": NODES[nid]["title"], "logicals": []} for nid in other],
        }
    )
    return rows


def privacy(text: str) -> None:
    hits = [label for pattern, label in PRIVACY if re.search(pattern, text)]
    if hits:
        raise BuildError("private data in the page data: " + ", ".join(hits))


# ---------------------------------------------------------------- page
def render() -> str:
    f, envs, registry = facts()
    rows, alias = catalog(f)
    stacks_of = node_stacks(registry)
    nodes = {
        k: fmt({x: y for x, y in v.items() if x != "res"}, f) | {"stacks": stacks_of.get(k, [])}
        for k, v in NODES.items()
    }
    zones = fmt(ZONES, f)
    check_text_fit(nodes, zones)
    scenes = build_scenes(rows, alias, f, stacks_of)
    logs = {k: find_log(k) for k in LOG_LINES}
    for r in rows:
        for k in r["logs"]:
            if k not in logs:
                raise BuildError(f"code row {r['id']}: unknown log line {k}")
    icons = load_icons()
    meta = {
        "title": "HTTP status codes: who answers what",
        "subtitle": f"Every status a client of the container calculator API can receive, which component decides it (load balancer or task), the exact body, the log line and where an operator sees it. {len(rows)} codes, {len(scenes) - 1} request scenarios.",
        "asOf": AS_OF,
        "source": SOURCES,
        "size": SIZE,
        "node": NODE,
        "envs": envs,
    }
    data = {
        "META": meta,
        "KINDS": KINDS,
        "ZONES": zones,
        "NODES": nodes,
        "EDGES": fmt(EDGES, f),
        "STATES": {"base": {"nodes": {}, "edges": {}, "labels": {}}},
        "SCENES": scenes,
        "CODES": rows,
        "PRODUCERS": PRODUCERS,
        "LOGS": logs,
        "STACKTABLE": stacks_table(registry, stacks_of),
        "NOTPRODUCED": NOT_PRODUCED,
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
        help="output file (default docs/http-status-codes-flow-animation.html)",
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
                f"{args.out} is stale: run python scripts/diagrams/http-status-codes/build.py",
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
