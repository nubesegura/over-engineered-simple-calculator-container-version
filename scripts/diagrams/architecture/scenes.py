# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Scenes of the architecture page: nodes, edges and the steps of each scenario, drawn from what is built.

Each node and edge belongs to one scene (its id starts with the scene prefix). build.py hides everything else at
the start of a scene, so every scene can place its own nodes in the shared zones of layout.py.
Every claim in a caption must be traceable to aws/cloudformation/, aws/src/, aws/scripts/ or .github/workflows/; the README lists
the sources and what was left out.
"""

from typing import Any

from layout import NS, OTH, OUT, A, B, D, R

NODES: dict[str, dict[str, Any]] = {}
EDGES: dict[str, dict[str, Any]] = {}
SCENES: list[dict[str, Any]] = []
_scene = ""


def begin(scene_id: str) -> None:
    global _scene
    _scene = scene_id


def node(
    nid: str,
    slot: dict[str, int],
    kind: str,
    icon: str,
    title: str,
    sub: str,
    detail: str,
    **kw: Any,
) -> None:
    if nid in NODES:
        raise ValueError(f"duplicate node {nid}")
    NODES[nid] = {
        **slot,
        "kind": kind,
        "icon": icon,
        "title": title,
        "sub": sub,
        "detail": detail,
        "scene": _scene,
        **kw,
    }


def edge(eid: str, a: str, b: str, kind: str, label: str = "", **kw: Any) -> None:
    if eid in EDGES:
        raise ValueError(f"duplicate edge {eid}")
    e: dict[str, Any] = {"from": a, "to": b, "kind": kind, "scene": _scene, **kw}
    if label:
        e["label"] = label
    EDGES[eid] = e


def scene(
    tab: str,
    desc: str,
    steps: list[dict[str, Any]],
    late: tuple[str, ...] = (),
    start: dict[str, Any] | None = None,
) -> None:
    SCENES.append(
        {
            "id": _scene,
            "tab": tab,
            "desc": desc,
            "steps": steps,
            "late": list(late),
            "startDelta": start or {},
        }
    )


def step(title: str, text: str, **kw: Any) -> dict[str, Any]:
    return {"title": title, "text": text, **kw}


OPS = ("add", "sub", "mul", "div", "hist")

# Shared texts of nodes that appear in several scenes.
T_BROWSER = "The web page of the webpage repository (other repository), running in the browser. It sends the Cognito ID token of the signed-in user in the Authorization header."
T_COG = "User pool of the webpage repository. Its pool id and app client id reach this repository as the GitHub environment variables COGNITO_USER_POOL_ID and COGNITO_APP_CLIENT_ID (never printed). The load balancer downloads the public keys (JWKS) of the pool over 443."
T_ALB = "alb-useast2-oecalc-ecs-api-<env> (edge nested stack), internet-facing in the two public subnets, IPv4. HTTPS 443 with ELBSecurityPolicy-TLS13-1-2-2021-06 and the shared-resources certificate named by /oecalc/<env>/api-certificate-arn; HTTP 80 only redirects (301). Two rules per service: preflight (OPTIONS, no token) and token (jwt-validation, then forward over HTTPS to port 8443). Anything else: a JSON 404. Drops invalid header fields; access logs to the log bucket of the account add-ons; deletion protection in prod."
T_NAT = "nat-useast2-oecalc-ecs-<env> in public subnet a with the fixed Elastic IP eip-useast2-oecalc-ecs-nat-<env>. Created and deleted by the scheduler function, so no stack owns it: in dev at 08:00 and 22:00 (America/Panama); in prod the schedules are disabled and every deploy turns it on, so it stays on. Private tasks reach ECR, Secrets Manager, SNS and CloudWatch Logs through it; S3 goes through the free gateway endpoint."
T_SEC = "sm-useast2-oecalc-ecs-app-<env> (rotation nested stack, KMS): credential of the limited database user calc_app, alternating with calc_app_clone, rotated every 3 days. The task roles of the services and of the ingest job may read this secret and nothing else from Secrets Manager; tasks get only its ARN. No VPC endpoint: the API is reached through the NAT."
T_DB = "rds-useast2-oecalc-ecs-<env> (database nested stack): PostgreSQL 17, db.t4g.micro, gp3 20 GB, Single-AZ (owner-accepted), encrypted with the environment key, rds.force_ssl=1, private subnets. Port 5432 only from the services and jobs security groups. Master password managed by RDS in Secrets Manager (custom master user)."
T_REDIS = "ElastiCache replication group ecc-useast2-oecalc-ecs-<env> (cache nested stack): Redis OSS 7.1, one cache.t4g.micro node, no failover, TLS in transit, encrypted at rest, no AUTH, port 6379 only from the services security group. It holds only derived results for one hour."
T_SNS = "sns-useast2-oecalc-ecs-alerts-<env> (security nested stack), encrypted with the environment key. Publishers: CloudWatch alarms and EventBridge rules of the account (topic policy) and the task roles. One e-mail subscription (GitHub environment secret SUPPORT_EMAIL, NoEcho parameter), confirmed once by the owner."
T_MAIL = "The support mailbox of the owner (GitHub secret SUPPORT_EMAIL, never written in the repository). Receives every alarm and alert of the environment."


def svc_detail(op: str) -> str:
    name = "history" if op == "hist" else op
    image = "history" if op == "hist" else "calc-" + op
    return f"ECS service ecss-useast2-oecalc-ecs-{name}-<env> (services nested stack): one Fargate task (arm64, 0.25 vCPU, 0.5 GB, read-only root) of task definition ecst-useast2-oecalc-ecs-{name}-<env>, image {image} from ecr-useast2-oecalc-ecs-{name}-<env>. HTTPS on 8443 with a self-signed certificate made at start. Private subnets, security group sgp-useast2-oecalc-ecs-svc-<env>, no public IP. Its task role reads the application secret and publishes alerts only."


# =====================================================================================================
# 1. API request
# =====================================================================================================
begin("request")
node("q_br", OUT(372), "client", "client-light", "Browser", "with ID token", T_BROWSER)
node(
    "q_dns",
    OTH(200),
    "edge",
    "route-53",
    "API DNS name",
    "weighted DNS",
    "shared-resources repository. The API host name is api.<web page host>; a weighted Route 53 alias (weight API_WEIGHT_ECS) sends it to this backend or another one. This backend publishes its load balancer in /oecalc/<env>/api-backends/ecs/dns-name and hosted-zone-id. The records themselves live in the DNS repository.",
)
node("q_cog", OTH(640), "auth", "cognito", "Cognito pool", "token keys", T_COG)
node(
    "q_alb", {**A(200), "h": 400}, "edge", "alb", "Load balancer", "ALB, HTTPS 443\n10 rules", T_ALB
)
node("q_nat", A(120), "edge", "nat", "NAT gateway", "08:00 to 22:00", T_NAT)
for i, op in enumerate(OPS):
    label = "history" if op == "hist" else op
    node(
        f"q_{op}",
        NS(i),
        "compute",
        "ecs-task",
        f"{label} service",
        "1 Fargate task",
        svc_detail(op),
    )
node("q_redis", D(196), "data", "elasticache-for-redis", "Redis cache", "TLS 6379", T_REDIS)
node("q_db", D(372), "data", "rds", "PostgreSQL 17", "RDS instance", T_DB)
node("q_sec", R(120), "data", "secrets-manager", "Secrets Manager", "application secret", T_SEC)
edge("q_br_dns", "q_br", "q_dns", "call", "DNS", fromSide="t", toSide="l", labelAt=0.3)
edge(
    "q_br_alb",
    "q_br",
    "q_alb",
    "call",
    "HTTPS 443",
    fromSide="r",
    toSide="l",
    fromAt=0.5,
    toAt=0.5,
    labelAt=0.3,
)
edge(
    "q_alb_cog",
    "q_alb",
    "q_cog",
    "call",
    "JWKS",
    fromSide="l",
    toSide="r",
    fromAt=0.92,
    labelAt=0.6,
)
for i, op in enumerate(OPS):
    edge(
        f"q_alb_{op}",
        "q_alb",
        f"q_{op}",
        "call",
        "path rule" if op == "add" else "",
        fromSide="r",
        toSide="l",
        fromAt=round((224 + 88 * i - 200) / 400, 3),
        labelAt=0.3,
    )
edge(
    "q_add_nat",
    "q_add",
    "q_nat",
    "call",
    "443",
    fromSide="l",
    toSide="r",
    fromAt=0.2,
    via=[[680, 207.2], [680, 148]],
    labelAt=0.85,
)
edge(
    "q_nat_sec",
    "q_nat",
    "q_sec",
    "call",
    "read secret",
    fromSide="t",
    toSide="t",
    fromAt=0.85,
    via=[[521.4, 62], [1262, 62]],
    labelAt=0.5,
)
edge(
    "q_add_redis",
    "q_add",
    "q_redis",
    "call",
    "GET / SET",
    fromSide="r",
    toSide="l",
    fromAt=0.5,
    toAt=0.5,
    labelAt=0.5,
)
edge(
    "q_add_db",
    "q_add",
    "q_db",
    "call",
    "INSERT, TLS",
    fromSide="r",
    toSide="l",
    fromAt=0.8,
    toAt=0.25,
    via=[[930, 240.8], [930, 386]],
    labelAt=0.75,
)
edge(
    "q_hist_db",
    "q_hist",
    "q_db",
    "call",
    "SELECT",
    fromSide="r",
    toSide="l",
    fromAt=0.2,
    toAt=0.75,
    via=[[942, 559.2], [942, 414]],
    labelAt=0.3,
)
scene(
    "1. API request",
    "A calculation with the postgres data store (default), from the browser to the cache and the database and back (scene 8 shows the DynamoDB store). The DNS record and the user pool belong to other repositories; everything else is built here.",
    [
        step(
            "The browser looks up the API name",
            "The web page calls api.<web page host>. The weighted record of shared-resources answers with the load balancer of the backend that has weight; this one is registered as ecs.",
            flow=["q_br_dns", "~q_br_dns"],
        ),
        step(
            "HTTPS to the load balancer",
            "The request reaches the internet-facing load balancer on port 443 (TLS 1.3, TLS 1.2 fallback) with the ID token in the Authorization header. Plain HTTP on port 80 is only redirected.",
            flow=["q_br_alb"],
        ),
        step(
            "The load balancer checks the token",
            "The token rule of /api/v1/add runs jwt-validation first: signature against the pool keys, issuer, aud equal to the app client id and token_use equal to id. The tasks never verify tokens.",
            flow=["q_alb_cog", "~q_alb_cog"],
            pulse=["q_alb"],
        ),
        step(
            "The path picks the service",
            "POST /api/v1/add (or /api/ecs/v1/add) is forwarded over HTTPS to the add task on port 8443. The task certificate is self-signed and the load balancer does not validate it.",
            flow=["q_alb_add"],
        ),
        step(
            "The task holds the database password",
            "Before its first query a task reads the application secret through the NAT gateway (no VPC endpoint). After a rotation the pool reconnects with the current version.",
            flow=["q_add_nat", "q_nat_sec", "~q_nat_sec", "~q_add_nat"],
        ),
        step(
            "The cache is asked first",
            "The key is calc:global:add:<a>:<b>, operands normalized. A HIT returns the stored result; a MISS computes it and stores it for one hour. The cache has a 200 ms timeout and never fails a request.",
            flow=["q_add_redis", "~q_add_redis"],
            nodes={"q_redis": {"badge": "HIT / MISS", "bk": "info"}},
        ),
        step(
            "The calculation is saved",
            "Hit or miss, the task inserts the row as the limited user calc_app over TLS, and answers only after the row is stored: a 500 that can be retried is preferred over a 200 that never reaches the history.",
            flow=["q_add_db", "~q_add_db"],
            nodes={"q_redis": {"badge": ""}},
        ),
        step(
            "The answer goes back",
            "200 with the result and backend ecs, plus the header X-Cache: HIT, MISS or BYPASS, travels back through the load balancer. Every response carries the allowed CORS origin of the environment.",
            flow=["~q_alb_add", "~q_br_alb"],
        ),
        step(
            "Other operations and the history",
            "sub, mul and div are their own services and work the same way. GET /api/v1/history goes to the history service, which reads saved calculations page by page (at most 100) and does not use the cache.",
            flow=[["q_alb_sub", "q_alb_mul", "q_alb_div", "q_alb_hist"], "q_hist_db", "~q_hist_db"],
        ),
    ],
)

# =====================================================================================================
# 2. CSV ingestion
# =====================================================================================================
begin("ingest")
node(
    "i_up",
    OUT(56),
    "client",
    "user-light",
    "Uploader",
    "writes a CSV",
    "Whoever may write to the bucket under incoming/. This repository does not define the uploader: there is no upload API.",
)
node("i_mail", OUT(762), "client", "email-light", "Mailbox", "support email", T_MAIL)
node(
    "i_s3",
    R(56),
    "data",
    "s3-bucket",
    "Ingestion bucket",
    "incoming/*.csv",
    "bckt-useast2-oecalc-ecs-ingest-<account-id>-<env> (storage nested stack): KMS-encrypted with a bucket key, versioned, Block Public Access, TLS-only policy, EventBridge notifications on. Prefixes incoming/, processed/, rejected/ and reports/; the last three expire after 30 days in dev (90, 90 and 180 in prod).",
)
node(
    "i_evb",
    R(372),
    "ops",
    "eventbridge-rule",
    "Ingest rule",
    "Object Created",
    "evr-useast2-oecalc-ecs-ingest-<env> (ingestion nested stack): S3 Object Created events of this bucket with a key matching incoming/*.csv. Target: one Fargate task of the ingest task definition in the private subnets, with INGEST_BUCKET and INGEST_KEY set from the event; 3 retries within 1 hour, then the dead-letter queue. Its role may run only that task definition in this cluster and pass its two roles.",
)
node(
    "i_task",
    NS(2),
    "compute",
    "ecs-task",
    "ingest task",
    "one-off, Fargate",
    "Task definition ecst-useast2-oecalc-ecs-ingest-<env> (ingestion nested stack), image from ecr-useast2-oecalc-ecs-ingest-<env>, jobs security group, no public IP. Its task role may read and delete incoming/ objects, write the result prefixes, read the application secret and publish alerts; it cannot list the bucket.",
)
node(
    "i_vpce",
    D(284),
    "edge",
    "vpc-endpoints",
    "S3 endpoint",
    "gateway, free",
    "vpce-useast2-oecalc-ecs-s3-<env> (network nested stack): gateway endpoint on the private route table, so S3 traffic (ingestion files, image layers) never uses the NAT gateway.",
)
node("i_nat", A(372), "edge", "nat", "NAT gateway", "08:00 to 22:00", T_NAT)
node(
    "i_sec",
    {**B(0, 0), "w": 180},
    "data",
    "secrets-manager",
    "Secrets Manager",
    "application secret",
    T_SEC,
)
node("i_db", D(548), "data", "rds", "PostgreSQL 17", "RDS instance", T_DB)
node("i_sns", B(2, 0), "ops", "sns-topic", "Alerts topic", "SNS, email", T_SNS)
node(
    "i_fail",
    B(4, 0),
    "ops",
    "eventbridge-rule",
    "Task failed",
    "EventBridge rule",
    "evr-useast2-oecalc-ecs-task-failed-<env> (ingestion nested stack): any task of the cluster that stops with a non-zero exit code or never starts sends a readable message (group, task, reason, time) to the alerts topic. It covers the ingest and migrate tasks and the service tasks.",
)
node(
    "i_alarm",
    B(5, 0),
    "ops",
    "cw-alarm",
    "Ingest alarm",
    "CloudWatch alarm",
    "alrm-useast2-oecalc-ecs-ingest-failed-invocations-<env> (alarms nested stack): EventBridge could not start the ingest task for an uploaded file (sum above 0 in 5 minutes). Notifies the alerts topic.",
)
edge(
    "i_up_s3",
    "i_up",
    "i_s3",
    "call",
    "PUT incoming/<file>.csv",
    fromSide="r",
    toSide="l",
    labelAt=0.5,
)
edge("i_s3_evb", "i_s3", "i_evb", "event", "Object Created", fromSide="b", toSide="t", labelAt=0.5)
edge(
    "i_evb_task",
    "i_evb",
    "i_task",
    "event",
    "RunTask",
    fromSide="l",
    toSide="r",
    fromAt=0.5,
    toAt=0.5,
    labelAt=0.4,
)
edge(
    "i_task_vpce",
    "i_task",
    "i_vpce",
    "call",
    "S3 API",
    fromSide="r",
    toSide="l",
    fromAt=0.2,
    toAt=0.5,
    via=[[923, 383.2], [923, 312]],
    labelAt=0.25,
)
edge(
    "i_vpce_s3", "i_vpce", "i_s3", "call", "", fromSide="r", toSide="b", toAt=0.2, via=[[1202, 312]]
)
edge("i_task_nat", "i_task", "i_nat", "call", "443", fromSide="l", toSide="r", labelAt=0.5)
edge("i_nat_sec", "i_nat", "i_sec", "call", "read secret", fromSide="b", toSide="t", labelAt=0.6)
edge(
    "i_task_db",
    "i_task",
    "i_db",
    "call",
    "INSERT rows",
    fromSide="r",
    toSide="l",
    fromAt=0.8,
    toAt=0.5,
    via=[[940, 416.8], [940, 576]],
    labelAt=0.6,
)
edge(
    "i_task_sns",
    "i_task",
    "i_sns",
    "alert",
    "FileRejected",
    fromSide="b",
    toSide="t",
    toAt=0.537,
    labelAt=0.25,
)
edge(
    "i_sns_mail",
    "i_sns",
    "i_mail",
    "alert",
    "email",
    fromSide="b",
    toSide="r",
    fromAt=0.2,
    via=[[741, 790]],
    labelAt=0.5,
)
edge(
    "i_task_fail",
    "i_task",
    "i_fail",
    "event",
    "task stopped",
    fromSide="b",
    toSide="t",
    fromAt=0.8,
    toAt=0.5,
    via=[[850, 640], [1130, 640]],
    labelAt=0.6,
)
edge("i_fail_sns", "i_fail", "i_sns", "alert", "", fromSide="l", toSide="r")
node(
    "i_dlq",
    B(3, 0),
    "ops",
    "sqs-queue",
    "Dead letters",
    "SQS queue",
    "sqs-useast2-oecalc-ecs-dlq-<env> (security nested stack), encrypted with the environment key, messages kept 14 days. Receives what the ingest and task failed rules could not deliver after their retries, failed NAT schedules and failed asynchronous invocations of the scheduler function. Its alarm alrm-useast2-oecalc-ecs-dlq-not-empty-<env> notifies the alerts topic.",
)
edge(
    "i_evb_dlq",
    "i_evb",
    "i_dlq",
    "event",
    "undelivered",
    fromSide="b",
    toSide="t",
    fromAt=0.15,
    via=[[1192, 652], [960, 652]],
    labelAt=0.7,
)
edge(
    "i_evb_alarm",
    "i_evb",
    "i_alarm",
    "data",
    "FailedInvocations",
    fromSide="b",
    toSide="t",
    toAt=0.268,
    labelAt=0.5,
)
edge(
    "i_alarm_sns",
    "i_alarm",
    "i_sns",
    "alert",
    "",
    fromSide="b",
    toSide="b",
    toAt=0.8,
    via=[[1300, 750], [839, 750]],
)
scene(
    "2. CSV ingestion",
    "A CSV file dropped in the bucket becomes rows in the database (postgres store; scene 8 for DynamoDB) through an event-driven Fargate task; rejected files and failures reach the support mailbox.",
    [
        step(
            "A CSV lands under incoming/",
            "Someone with write access puts a file under incoming/. The bucket is encrypted with the environment key and sends its object events to EventBridge.",
            flow=["i_up_s3"],
        ),
        step(
            "EventBridge starts one task",
            "The ingest rule matches Object Created for incoming/*.csv and runs one Fargate task in the private subnets, passing the bucket and the key as environment variables.",
            flow=["i_s3_evb", "i_evb_task"],
        ),
        step(
            "The task reads the file",
            "The task checks the key, reads the object through the S3 gateway endpoint (no NAT traffic) and parses the whole file before saving anything: header, UTF-8, size and row limits.",
            flow=["i_task_vpce", "i_vpce_s3", "~i_vpce_s3", "~i_task_vpce"],
        ),
        step(
            "Valid rows are saved",
            "With the application secret (read through the NAT) the task inserts every valid row as calc_app. Invalid rows are skipped and counted; a repeated row creates no duplicate.",
            flow=["i_task_nat", "i_nat_sec", "~i_nat_sec", "~i_task_nat", "i_task_db"],
        ),
        step(
            "Report and move",
            "A JSON report goes under reports/, and the file is moved to processed/ or rejected/. The lifecycle rules expire those prefixes later.",
            flow=["i_task_vpce", "i_vpce_s3"],
        ),
        step(
            "A rejected file is reported",
            "A wrong header, invalid CSV or a file that is too large saves nothing: the task moves it to rejected/ and publishes FileRejected to the alerts topic, which emails the owner.",
            flow=["i_task_sns", "i_sns_mail"],
            nodes={"i_task": {"badge": "REJECTED", "bk": "warn"}},
        ),
        step(
            "An infrastructure failure",
            "If S3, the secret or the database fails, the task logs the error type, notifies, leaves the file in incoming/ and exits 1. The task failed rule sends a second alert with the stop reason.",
            flow=["i_task_fail", "i_fail_sns", "i_sns_mail"],
            nodes={"i_task": {"mode": "down", "badge": "EXIT 1", "bk": "bad"}},
            alarm=["i_fail"],
        ),
        step(
            "EventBridge cannot start the task",
            "If EventBridge cannot run the task, the FailedInvocations metric moves and the alarm notifies the topic. After 3 retries within 1 hour the event goes to the dead-letter queue, whose own alarm also notifies.",
            flow=[["i_evb_alarm", "i_evb_dlq"], "i_alarm_sns", "i_sns_mail"],
            nodes={
                "i_task": {"mode": "normal", "badge": ""},
                "i_alarm": {"badge": "ALARM", "bk": "bad"},
            },
            alarm=["i_alarm"],
        ),
    ],
    late=(
        "i_task_sns",
        "i_sns_mail",
        "i_task_fail",
        "i_fail_sns",
        "i_evb_alarm",
        "i_alarm_sns",
        "i_evb_dlq",
    ),
)

# =====================================================================================================
# 3. Rejected requests
# =====================================================================================================
begin("rejected")
node("j_br", OUT(372), "client", "client-light", "Browser", "web page", T_BROWSER)
node(
    "j_waf",
    OTH(120),
    "edge",
    "waf",
    "Web ACL",
    "optional, none",
    "Regional web ACL of the account add-ons (other repository). The edge nested stack associates it only when the WebAclArn parameter is set (prod reads it from an SSM name in stacks.json); none exists today, so no environment has a WAF. After 2027-03-31 the front checks of Deploy PROD fail while it is empty (deviation ALB-WAF-PROD).",
)
node("j_cog", OTH(560), "auth", "cognito", "Cognito pool", "token keys", T_COG)
node("j_alb", A(372), "edge", "alb", "Load balancer", "ALB, rules", T_ALB)
node("j_add", NS(2), "compute", "ecs-task", "add service", "1 Fargate task", svc_detail("add"))
edge("j_br_alb", "j_br", "j_alb", "call", "HTTPS 443", fromSide="r", toSide="l", labelAt=0.3)
edge("j_alb_waf", "j_alb", "j_waf", "call", "inspect", fromSide="t", toSide="r", labelAt=0.4)
edge("j_alb_cog", "j_alb", "j_cog", "call", "JWKS", fromSide="b", toSide="r", labelAt=0.4)
edge("j_alb_add", "j_alb", "j_add", "call", "forward", fromSide="r", toSide="l", labelAt=0.8)
scene(
    "3. Rejected requests",
    "What is refused, by whom and with which status: the load balancer stops what has no valid token or no route; the task refuses what it cannot calculate.",
    [
        step(
            "Plain HTTP is redirected",
            "A request on port 80 gets a 301 to HTTPS from the load balancer; nothing reaches a task.",
            flow=["j_br_alb", "~j_br_alb"],
            labels={"j_br_alb": "HTTP 80"},
            nodes={"j_alb": {"badge": "301", "bk": "info"}},
        ),
        step(
            "The CORS preflight passes without a token",
            "OPTIONS on a service path matches the preflight rule, which forwards without a token. The task answers 204 with the allowed methods and headers, a max age of 600 s and the allowed origin.",
            flow=["j_br_alb", "j_alb_add", "~j_alb_add", "~j_br_alb"],
            labels={"j_br_alb": "OPTIONS", "j_alb_add": "preflight"},
            nodes={"j_alb": {"badge": ""}, "j_add": {"badge": "204", "bk": "ok"}},
        ),
        step(
            "No token or a bad token: 401",
            "POST without a token, with an expired one, another audience or an access token fails jwt-validation at the load balancer and gets 401. The task never sees it.",
            flow=["j_br_alb", "j_alb_cog", "~j_alb_cog", "!j_alb_add"],
            labels={"j_br_alb": "POST", "j_alb_add": "forward"},
            nodes={"j_alb": {"badge": "401", "bk": "bad"}, "j_add": {"badge": ""}},
        ),
        step(
            "Unknown path: 404 at the edge",
            'A path that matches no rule gets the listener default: 404 with {"error":{"code":"NOT_FOUND"}}. Only the exact service paths under /api/v1 and /api/ecs/v1 are forwarded.',
            flow=["j_br_alb", "!j_alb_add"],
            nodes={"j_alb": {"badge": "404", "bk": "warn"}},
        ),
        step(
            "Bad input: 400 from the task",
            "Invalid JSON, a missing field, a non-numeric operand, a body over 4096 bytes or a division by zero gets 400 with a code (VALIDATION_ERROR, INVALID_OPERAND, DIVISION_BY_ZERO) and a request id. Logged as a warning, nothing saved.",
            flow=["j_br_alb", "j_alb_add", "~j_alb_add", "~j_br_alb"],
            nodes={"j_alb": {"badge": ""}, "j_add": {"badge": "400", "bk": "warn"}},
        ),
        step(
            "Wrong method: 405 from the task",
            "The token rule forwards any method. GET on /api/v1/add, with a valid token, reaches the task, whose router answers 405 METHOD_NOT_ALLOWED.",
            flow=["j_br_alb", "j_alb_add", "~j_alb_add", "~j_br_alb"],
            labels={"j_br_alb": "GET"},
            nodes={"j_add": {"badge": "405", "bk": "warn"}},
        ),
        step(
            "Optional: a web ACL",
            "When a regional web ACL of the account add-ons is associated (prod only, none exists today) it inspects every request before the listener rules. What it blocks is defined in the other repository.",
            flow=["j_br_alb", "j_alb_waf", "~j_alb_waf"],
            labels={"j_br_alb": "HTTPS 443"},
            nodes={"j_add": {"badge": ""}, "j_waf": {"badge": "NOT YET", "bk": "idle"}},
        ),
    ],
)

# =====================================================================================================
# 4. Internal failure
# =====================================================================================================
begin("failure")
node("f_br", OUT(372), "client", "client-light", "Browser", "web page", T_BROWSER)
node("f_mail", OUT(800), "client", "email-light", "Mailbox", "support email", T_MAIL)
node("f_cog", OTH(560), "auth", "cognito", "Cognito pool", "token keys", T_COG)
node("f_alb", A(372), "edge", "alb", "Load balancer", "ALB", T_ALB)
node("f_add", NS(2), "compute", "ecs-task", "add service", "1 Fargate task", svc_detail("add"))
node("f_redis", D(196), "data", "elasticache-for-redis", "Redis cache", "TLS 6379", T_REDIS)
node("f_db", D(372), "data", "rds", "PostgreSQL 17", "RDS instance", T_DB)
node("f_sns", B(2, 1), "ops", "sns-topic", "Alerts topic", "SNS, email", T_SNS)
node(
    "f_t5",
    B(2, 0),
    "ops",
    "cw-alarm",
    "Target 5XX",
    "CloudWatch alarm",
    "alrm-useast2-oecalc-ecs-target-5xx-<env> (alarms nested stack): the services returned more than 5 responses 5XX in 5 minutes. No traffic counts as not breaching.",
)
node(
    "f_a5",
    B(0, 0),
    "ops",
    "cw-alarm",
    "Edge 5XX",
    "CloudWatch alarm",
    "alrm-useast2-oecalc-ecs-alb-5xx-<env> (alarms nested stack): the load balancer itself returned at least 5 responses 5XX in 5 minutes, for example when it cannot download the token keys.",
)
node(
    "f_dba",
    B(4, 0),
    "ops",
    "cw-alarm",
    "DB alarms",
    "3 alarms",
    "Alarms of the alarms nested stack on the instance: free storage under 2 GiB, more than 60 connections, CPU above 80 percent. A missing datapoint counts as breaching.",
)
edge("f_br_alb", "f_br", "f_alb", "call", "HTTPS 443", fromSide="r", toSide="l", labelAt=0.3)
edge("f_alb_add", "f_alb", "f_add", "call", "forward", fromSide="r", toSide="l", labelAt=0.5)
edge(
    "f_alb_cog",
    "f_alb",
    "f_cog",
    "call",
    "JWKS",
    fromSide="l",
    toSide="r",
    fromAt=0.85,
    labelAt=0.4,
)
edge(
    "f_add_redis",
    "f_add",
    "f_redis",
    "call",
    "GET",
    fromSide="r",
    toSide="l",
    fromAt=0.2,
    toAt=0.5,
    via=[[923, 383.2], [923, 224]],
    labelAt=0.75,
)
edge(
    "f_add_db",
    "f_add",
    "f_db",
    "call",
    "INSERT",
    fromSide="r",
    toSide="l",
    fromAt=0.5,
    toAt=0.5,
    labelAt=0.5,
)
edge(
    "f_add_sns",
    "f_add",
    "f_sns",
    "alert",
    "error report",
    fromSide="b",
    toSide="r",
    fromAt=0.5,
    via=[[868, 788]],
    labelAt=0.3,
)
edge(
    "f_sns_mail",
    "f_sns",
    "f_mail",
    "alert",
    "email",
    fromSide="b",
    toSide="r",
    fromAt=0.2,
    via=[[741, 828]],
    labelAt=0.5,
)
edge(
    "f_add_t5",
    "f_alb",
    "f_t5",
    "data",
    "5XX of targets",
    fromSide="b",
    toSide="t",
    fromAt=0.8,
    toAt=0.2,
    via=[[510, 620], [741, 620]],
    labelAt=0.4,
)
edge("f_t5_sns", "f_t5", "f_sns", "alert", "", fromSide="b", toSide="t")
edge(
    "f_alb_a5",
    "f_alb",
    "f_a5",
    "data",
    "own 5XX",
    fromSide="b",
    toSide="t",
    fromAt=0.3,
    labelAt=0.5,
)
edge(
    "f_a5_sns", "f_a5", "f_sns", "alert", "", fromSide="b", toSide="l", fromAt=0.5, via=[[450, 764]]
)
edge("f_db_dba", "f_db", "f_dba", "data", "metrics", fromSide="b", toSide="t", labelAt=0.5)
edge(
    "f_dba_sns",
    "f_dba",
    "f_sns",
    "alert",
    "",
    fromSide="b",
    toSide="r",
    fromAt=0.5,
    toAt=0.8,
    via=[[1130, 775]],
)
scene(
    "4. Internal failure",
    "What happens when a dependency of the postgres store fails: the cache fails open, the database fails the request with a 500 and an alert, and CloudWatch alarms watch the edge, the targets and the database.",
    [
        step(
            "The cache is down: the request still works",
            "If Redis does not answer within 200 ms the task logs a warning, computes the result itself and answers 200 with X-Cache: BYPASS. The row is still saved.",
            flow=[
                "f_br_alb",
                "f_alb_add",
                "!f_add_redis",
                "f_add_db",
                "~f_add_db",
                "~f_alb_add",
                "~f_br_alb",
            ],
            nodes={
                "f_redis": {"mode": "down", "badge": "DOWN", "bk": "bad"},
                "f_add": {"badge": "BYPASS", "bk": "info"},
            },
        ),
        step(
            "The database is down: 500",
            "Without the database the row cannot be saved, so the task answers 500 INTERNAL_ERROR with a generic message and the request id, never the driver message. The client may retry.",
            flow=["f_br_alb", "f_alb_add", "!f_add_db", "~f_alb_add", "~f_br_alb"],
            nodes={
                "f_redis": {"mode": "normal", "badge": ""},
                "f_db": {"mode": "down", "badge": "DOWN", "bk": "bad"},
                "f_add": {"badge": "500", "bk": "bad"},
            },
        ),
        step(
            "The task reports the error",
            "The task publishes the error type, its own message and the request id to the alerts topic, which emails the owner. The stack trace stays in the task log.",
            flow=["f_add_sns", "f_sns_mail"],
        ),
        step(
            "Repeated 5XX raise an alarm",
            "More than 5 target 5XX responses in 5 minutes set the target 5XX alarm, which notifies the same topic.",
            flow=["f_add_t5", "f_t5_sns", "f_sns_mail"],
            nodes={"f_t5": {"badge": "ALARM", "bk": "bad"}},
            alarm=["f_t5"],
        ),
        step(
            "The database alarms",
            "Free storage under 2 GiB, more than 60 connections or CPU above 80 percent set one of the three database alarms; a database that stops reporting also does.",
            flow=["f_db_dba", "f_dba_sns", "f_sns_mail"],
            nodes={"f_t5": {"badge": ""}, "f_dba": {"badge": "ALARM", "bk": "bad"}},
            alarm=["f_dba"],
        ),
        step(
            "The token keys cannot be fetched",
            "The load balancer downloads the pool keys over 443 (egress rule of its security group). If that fails, the load balancer itself answers 500 and no task is reached.",
            flow=["f_br_alb", "!f_alb_cog", "~f_br_alb"],
            nodes={
                "f_db": {"mode": "normal", "badge": ""},
                "f_add": {"badge": ""},
                "f_dba": {"badge": ""},
                "f_alb": {"badge": "500", "bk": "bad"},
            },
        ),
        step(
            "The edge 5XX alarm",
            "At least 5 such responses in 5 minutes set the load balancer 5XX alarm. The smoke test of the pipeline sends no valid token, so it cannot catch this case: the alarm does.",
            flow=["f_alb_a5", "f_a5_sns", "f_sns_mail"],
            nodes={"f_a5": {"badge": "ALARM", "bk": "bad"}},
            alarm=["f_a5"],
        ),
    ],
    late=(
        "f_add_sns",
        "f_sns_mail",
        "f_add_t5",
        "f_t5_sns",
        "f_alb_a5",
        "f_a5_sns",
        "f_db_dba",
        "f_dba_sns",
    ),
)

# =====================================================================================================
# 5. Resilience
# =====================================================================================================
begin("health")
node(
    "h_alb",
    A(372),
    "edge",
    "alb",
    "Load balancer",
    "health checks",
    T_ALB
    + " Target group tg-useast2-oecalc-ecs-add-<env>: HTTPS health check on /health every 15 s, 200 expected, 2 checks to healthy, 3 to unhealthy.",
)
node(
    "h_svc",
    NS(0),
    "ops",
    "ecs",
    "add service",
    "desired count 1",
    "ECS service ecss-useast2-oecalc-ecs-add-<env>: keeps one task running, 60 s health check grace period, deployment circuit breaker with rollback. The other four services are configured the same way.",
)
node("h_old", NS(2), "compute", "ecs-task", "add task", "running revision", svc_detail("add"))
node(
    "h_new",
    NS(4),
    "compute",
    "ecs-task",
    "add task",
    "replacement",
    "A new task of the same service, started by ECS in a private subnet. It receives traffic once two health checks pass.",
)
node(
    "h_db",
    D(372),
    "data",
    "rds",
    "PostgreSQL 17",
    "Single-AZ",
    T_DB + " Backups kept 1 day in dev and 15 in prod; final snapshot on delete in prod only.",
)
node(
    "h_hh",
    B(3, 0),
    "ops",
    "cw-alarm",
    "Healthy hosts",
    "CloudWatch alarm",
    "alrm-useast2-oecalc-ecs-add-healthy-hosts-<env> (alarms nested stack), one per service: fewer than 1 healthy target for 3 minutes. Missing data counts as breaching. Each service also has a CPU and a memory alarm (above 80 percent for 15 minutes).",
)
node("h_sns", B(5, 0), "ops", "sns-topic", "Alerts topic", "SNS, email", T_SNS)
edge("h_alb_old", "h_alb", "h_old", "call", "GET /health", fromSide="r", toSide="l", labelAt=0.5)
edge(
    "h_alb_new",
    "h_alb",
    "h_new",
    "call",
    "GET /health",
    fromSide="r",
    toSide="l",
    fromAt=0.8,
    via=[[640, 416.8], [640, 576]],
    labelAt=0.7,
)
edge("h_svc_old", "h_svc", "h_old", "control", "stop", fromSide="b", toSide="t", labelAt=0.5)
edge(
    "h_svc_new",
    "h_svc",
    "h_new",
    "control",
    "start",
    fromSide="r",
    toSide="r",
    via=[[900, 224], [900, 576]],
    labelAt=0.85,
)
edge(
    "h_new_db",
    "h_new",
    "h_db",
    "call",
    "SQL",
    fromSide="r",
    toSide="l",
    fromAt=0.2,
    toAt=0.75,
    via=[[940, 559.2], [940, 414]],
    labelAt=0.3,
)
edge(
    "h_alb_hh",
    "h_alb",
    "h_hh",
    "data",
    "HealthyHostCount",
    fromSide="b",
    toSide="l",
    via=[[464, 688]],
    labelAt=0.6,
)
edge("h_hh_sns", "h_hh", "h_sns", "alert", "", fromSide="r", toSide="l")
scene(
    "5. Resilience",
    "How a sick task is replaced, how a bad release rolls itself back, and what has no redundancy on purpose.",
    [
        step(
            "The load balancer checks every task",
            "Every 15 s the target group calls /health over HTTPS; the route needs no token and writes no log. Three failures in a row mark the task unhealthy and the load balancer stops sending it requests.",
            flow=["h_alb_old", "~h_alb_old"],
            nodes={"h_old": {"badge": "HEALTHY", "bk": "ok"}},
        ),
        step(
            "A task stops answering",
            "The task crashes or hangs. After three failed checks it is unhealthy and the add path has no healthy target.",
            flow=["!h_alb_old"],
            nodes={"h_old": {"mode": "down", "badge": "UNHEALTHY", "bk": "bad"}},
        ),
        step(
            "ECS replaces it",
            "The service keeps one task: it stops the unhealthy one and starts a new task in a private subnet, with a 60 s grace period before health checks count.",
            flow=[["h_svc_old", "h_svc_new"]],
            edges={"h_alb_old": "off"},
            nodes={
                "h_old": {"mode": "standby", "badge": "STOPPED", "bk": "idle"},
                "h_new": {"mode": "normal", "badge": "STARTING", "bk": "info"},
            },
        ),
        step(
            "Traffic returns",
            "Two passing checks make the new task healthy and the load balancer sends it requests again.",
            flow=["h_alb_new", "~h_alb_new"],
            edges={"h_alb_new": "on"},
            nodes={"h_new": {"badge": "HEALTHY", "bk": "ok"}},
        ),
        step(
            "No healthy target for 3 minutes",
            "If no task becomes healthy, the healthy hosts alarm of that service notifies the alerts topic. Each of the five services has its own alarm, plus a CPU and a memory alarm.",
            flow=["h_alb_hh", "h_hh_sns"],
            nodes={"h_hh": {"badge": "ALARM", "bk": "bad"}},
            alarm=["h_hh"],
        ),
        step(
            "A bad release rolls back",
            "A deployment registers a new task definition revision. If its tasks never become healthy, the circuit breaker rolls the service back to the last working revision and the deployment fails.",
            flow=["h_svc_new"],
            nodes={"h_hh": {"badge": ""}, "h_new": {"badge": "ROLLED BACK", "bk": "warn"}},
        ),
        step(
            "What is not redundant",
            "One task per service, one cache node without failover and a Single-AZ database (owner-accepted exceptions). An outage of the database zone stops every write until RDS recovers it.",
            flow=["h_new_db", "~h_new_db"],
            nodes={"h_new": {"badge": ""}, "h_db": {"badge": "SINGLE-AZ", "bk": "warn"}},
        ),
    ],
    late=("h_alb_new", "h_svc_old", "h_svc_new", "h_alb_hh", "h_hh_sns", "h_new_db"),
    start={"nodes": {"h_new": {"mode": "hidden"}}},
)

# =====================================================================================================
# 6. Operations: NAT schedule and secret rotation
# =====================================================================================================
begin("ops")
node(
    "o_sch",
    R(56),
    "ops",
    "eventbridge-scheduler",
    "NAT schedules",
    "08:00 on, 22:00 off",
    "evs-useast2-oecalc-ecs-nat-on-<env> (cron 0 8) and evs-useast2-oecalc-ecs-nat-off-<env> (cron 0 22), time zone America/Panama, 2 retries then the dead-letter queue (scheduler nested stack). Enabled in dev, disabled in prod (NatScheduleEnabled). Their role may invoke only the scheduler function.",
)
node(
    "o_fn",
    R(196),
    "ops",
    "lambda-function",
    "NAT scheduler",
    "Lambda, outside VPC",
    "fnc-useast2-oecalc-ecs-nat-scheduler-<env> (SAM scheduler nested stack), Python 3.14 arm64 from aws/src/scheduler. Action on: create the NAT gateway with the fixed Elastic IP, wait until available, add the private default route. Action off: delete the route, then the gateway. Idempotent; its role may create a gateway only with the mandatory tags and delete only the one tagged with its name.",
)
node("o_nat", A(196), "edge", "nat", "NAT gateway", "08:00 to 22:00", T_NAT)
node(
    "o_rt",
    D(100),
    "edge",
    "vpc-router",
    "Private route",
    "0.0.0.0/0 to NAT",
    "rtb-useast2-oecalc-ecs-private-<env> (network nested stack). The template declares no default route: the scheduler function adds and removes it with the NAT gateway. The S3 gateway endpoint route is always there.",
)
node(
    "o_task",
    NS(2),
    "compute",
    "ecs-task",
    "ECS tasks",
    "services and jobs",
    "The five services and the one-off ingest and migrate tasks, all in the private subnets without a public IP.",
)
node(
    "o_sm",
    R(372),
    "data",
    "secrets-manager",
    "Secrets Manager",
    "two secrets",
    "The application secret (rotation nested stack, rotated by the function) and the master secret created by RDS (managed rotation every 3 days; its policy, in the migration nested stack, denies reads except to the migrate task role, the rotation function role and the account root).",
)
node(
    "o_rot",
    D(372),
    "ops",
    "lambda-function",
    "DB rotation",
    "Lambda, private",
    "fnc-useast2-oecalc-ecs-db-rotation-<env> (SAM rotation nested stack), Python 3.14 arm64 from aws/src/rotation, private subnets, jobs security group. Alternating users: sets a new password on the inactive user with the master credential, tests a login, then makes it current. Schedule: days 1, 4, 7 and so on of the month, window from 14:00 UTC for 8 hours.",
)
node("o_db", D(548), "data", "rds", "PostgreSQL 17", "RDS instance", T_DB)
node(
    "o_rule",
    R(520),
    "ops",
    "eventbridge-rule",
    "Rotation failed",
    "EventBridge rule",
    "evr-useast2-oecalc-ecs-db-rotation-failed-<env> (rotation nested stack): RotationFailed events of the application or master secret of this environment go to the alerts topic.",
)
node(
    "o_alarm",
    B(3, 0),
    "ops",
    "cw-alarm",
    "Error alarms",
    "2 alarms",
    "alrm-useast2-oecalc-ecs-nat-scheduler-errors-<env> and alrm-useast2-oecalc-ecs-db-rotation-errors-<env>: any error of the scheduler or the rotation function notifies the alerts topic.",
)
node("o_sns", B(5, 0), "ops", "sns-topic", "Alerts topic", "SNS, email", T_SNS)
node("o_mail", OUT(660), "client", "email-light", "Mailbox", "support email", T_MAIL)
edge("o_sch_fn", "o_sch", "o_fn", "event", "invoke", fromSide="b", toSide="t", labelAt=0.5)
edge(
    "o_fn_nat",
    "o_fn",
    "o_nat",
    "control",
    "create / delete",
    fromSide="l",
    toSide="r",
    fromAt=0.5,
    toAt=0.5,
    labelAt=0.75,
)
edge(
    "o_fn_rt",
    "o_fn",
    "o_rt",
    "control",
    "route",
    fromSide="l",
    toSide="r",
    fromAt=0.2,
    toAt=0.5,
    via=[[1146, 207.2], [1146, 128]],
    labelAt=0.6,
)
edge(
    "o_task_nat",
    "o_task",
    "o_nat",
    "call",
    "443 out",
    fromSide="l",
    toSide="b",
    via=[[464, 400]],
    labelAt=0.4,
)
edge("o_sm_rot", "o_sm", "o_rot", "event", "", fromSide="l", toSide="r")
edge("o_rot_db", "o_rot", "o_db", "call", "ALTER ROLE", fromSide="b", toSide="t", labelAt=0.5)
edge(
    "o_sm_rule", "o_sm", "o_rule", "event", "RotationFailed", fromSide="b", toSide="t", labelAt=0.5
)
edge("o_rule_sns", "o_rule", "o_sns", "alert", "", fromSide="b", toSide="t", fromAt=0.69, toAt=0.5)
edge("o_alarm_sns", "o_alarm", "o_sns", "alert", "", fromSide="r", toSide="l")
edge(
    "o_sns_mail",
    "o_sns",
    "o_mail",
    "alert",
    "email",
    fromSide="b",
    toSide="r",
    via=[[1300, 750], [300, 750], [300, 688]],
    labelAt=0.5,
)
scene(
    "6. NAT schedule and rotation",
    "Two schedules run the environment: in dev the NAT gateway exists only from 08:00 to 22:00 Panama time (in prod the schedules are disabled and the NAT stays on), and the database credentials rotate every 3 days inside that window.",
    [
        step(
            "08:00: the NAT comes up",
            "The on schedule invokes the scheduler function, which lives outside the VPC and needs no NAT itself.",
            flow=["o_sch_fn"],
            nodes={"o_nat": {"mode": "standby", "badge": "OFF", "bk": "idle"}},
        ),
        step(
            "The gateway and the route",
            "The function creates the NAT gateway in public subnet a with the fixed Elastic IP, waits until it is available, then adds the default route of the private route table.",
            flow=["o_fn_nat", "o_fn_rt"],
            nodes={"o_nat": {"mode": "normal", "badge": "ON", "bk": "ok"}},
        ),
        step(
            "Daytime egress",
            "Tasks reach ECR, Secrets Manager, SNS and CloudWatch Logs through the NAT. S3 always goes through the gateway endpoint, and the database and the cache are inside the VPC.",
            flow=["o_task_nat"],
        ),
        step(
            "The application secret rotates",
            "Every 3 days, inside the 09:00-17:00 Panama window, Secrets Manager calls the rotation function in the private subnets. It sets a new password on the inactive user, tests it and only then makes it current.",
            flow=["o_sm_rot", "o_rot_db", "~o_rot_db", "~o_sm_rot"],
        ),
        step(
            "The master secret rotates too",
            "RDS rotates the master password itself every 3 days (managed rotation, no function). Only the migrate task, the rotation function and the account root may read it.",
            pulse=["o_sm", "o_db"],
        ),
        step(
            "A failed rotation is reported",
            "A RotationFailed event of either secret goes to the alerts topic; any error of the scheduler or the rotation function also sets its alarm.",
            flow=[["o_sm_rule", "o_alarm_sns"], "o_rule_sns", "o_sns_mail"],
            alarm=["o_rule", "o_alarm"],
        ),
        step(
            "22:00: the NAT goes away",
            "The off schedule invokes the function again: it deletes the default route first, then the NAT gateway. The Elastic IP stays for the next morning.",
            flow=["o_sch_fn", "o_fn_rt", "o_fn_nat"],
            nodes={"o_nat": {"mode": "standby", "badge": "OFF", "bk": "idle"}},
        ),
        step(
            "Night: no way out",
            "From 22:00 to 08:00 the private subnets of dev have no internet route: a task that starts cannot pull its image, and a connection that needs a fresh secret fails (no interface endpoints, owner-accepted). The five services are already at 0 tasks since 21:50 (night stop, scene 9).",
            flow=["!o_task_nat"],
            nodes={"o_task": {"badge": "NO EGRESS", "bk": "warn"}},
        ),
    ],
    late=("o_sm_rule", "o_rule_sns", "o_alarm_sns", "o_sns_mail"),
)

# =====================================================================================================
# 7. Release
# =====================================================================================================
begin("release")
node(
    "g_gh",
    OUT(372),
    "ops",
    "git-repository-light",
    "GitHub",
    "deploy.yml",
    "The reusable deployment, called after CI by deploy-dev.yml (develop) and deploy-prod.yml (main). It runs on a manual run of those workflows; a push runs it only when the repository variable DEPLOY_ON_PUSH is 'true'. Modes: deploy, or review-only and evidence (dev only: change sets are created, checked and deleted, nothing runs). One run per environment at a time (concurrency group shared with Destroy DEV). GitHub has no official AWS icon: generic repository icon.",
)
node(
    "g_role",
    OTH(372),
    "auth",
    "iam-role",
    "Deploy role",
    "baseline role",
    "Deploy role of the account baseline (other repository), named by the GitHub environment secret ROLE_ARN and assumed with OpenID Connect for one hour. The job checks that the account equals the secret AWS_ACCOUNT_ID. Not created by this repository.",
)
node(
    "g_iac",
    R(56),
    "ops",
    "cloudformation",
    "Root stacks",
    "CloudFormation",
    "stk-useast2-oecalc-ecs-{history,foundation,postgres,app}-<env> (history in dev only, with no nested stack), deployed by aws/scripts/cfn_deploy.py through change sets that include the nested stacks. The guard refuses any Remove or replacement except a task definition (and the master secret policy when only its ARN parameter changes); a VPC, subnet or security group is never removed or replaced. Prod adds termination protection and stack policies. This CloudFormation definition was never deployed: dev runs the same resources with Terraform (aws/terraform).",
)
node(
    "g_fn",
    R(196),
    "ops",
    "lambda-function",
    "NAT scheduler",
    "action on",
    'fnc-useast2-oecalc-ecs-nat-scheduler-<env>: the deploy script invokes it with {"action":"on"} after the foundation root and waits for the private default route, so the private subnets have egress for the image pulls and the migration.',
)
node("g_nat", A(120), "edge", "nat", "NAT gateway", "turned on", T_NAT)
node(
    "g_sec",
    R(270),
    "data",
    "secrets-manager",
    "Secrets Manager",
    "master + app secret",
    "The migrate task role may read the master secret (to change the schema) and the application secret (to set the password of the application user).",
)
node(
    "g_mig",
    NS(1),
    "compute",
    "ecs-task",
    "migrate task",
    "one-off, Fargate",
    "Task definition ecst-useast2-oecalc-ecs-migrate-<env> (migration nested stack), image migrate-<content hash> from ecr-useast2-oecalc-ecs-migrate-<env>, jobs security group. Applies the SQL files of aws/src/backend/migrations with the master credential, then sets the password of the application user. Log group lg-useast2-oecalc-ecs-migrate-<env>.",
)
node("g_db", D(372), "data", "rds", "PostgreSQL 17", "schema migrated", T_DB)
node(
    "g_svc",
    NS(3),
    "compute",
    "ecs",
    "5 services",
    "new revisions",
    "add, sub, mul, div and history: the app root registers task definitions with the new image tag and ECS replaces the running task, with the circuit breaker armed.",
)
node("g_alb", A(500), "edge", "alb", "Load balancer", "smoke test", T_ALB)
node(
    "g_ssm",
    B(1, 0),
    "ops",
    "ssm-parameter-store",
    "DNS params",
    "SSM parameters",
    "/oecalc/<env>/api-backends/ecs/dns-name and hosted-zone-id (edge nested stack): the load balancer that the weighted alias of shared-resources points to.",
)
node(
    "g_ecr",
    B(5, 1),
    "data",
    "ecr",
    "ECR",
    "7 repositories",
    "ecr-useast2-oecalc-ecs-<name>-<env> for add, sub, mul, div, history, ingest and migrate (registry nested stack): immutable tags, scan on push, KMS, keep the newest images; emptied on delete in dev.",
)
edge("g_gh_role", "g_gh", "g_role", "control", "", fromSide="r", toSide="l")
edge(
    "g_role_iac",
    "g_role",
    "g_iac",
    "control",
    "root stacks",
    fromSide="t",
    toSide="l",
    fromAt=0.3,
    via=[[235.6, 84]],
    labelAt=0.6,
)
edge(
    "g_role_fn",
    "g_role",
    "g_fn",
    "control",
    "invoke on",
    fromSide="t",
    toSide="l",
    fromAt=0.7,
    toAt=0.7,
    via=[[296.4, 235.2]],
    labelAt=0.75,
)
edge(
    "g_fn_nat",
    "g_fn",
    "g_nat",
    "control",
    "create",
    fromSide="l",
    toSide="r",
    fromAt=0.25,
    toAt=0.5,
    via=[[852, 210], [852, 148]],
    labelAt=0.12,
)
edge(
    "g_gh_ecr",
    "g_gh",
    "g_ecr",
    "data",
    "push 7 images",
    fromSide="b",
    toSide="l",
    fromAt=0.3,
    via=[[63.4, 764]],
    labelAt=0.5,
)
edge(
    "g_role_mig",
    "g_role",
    "g_mig",
    "control",
    "run-task",
    fromSide="r",
    toSide="l",
    fromAt=0.2,
    via=[[560, 383.2], [560, 312]],
    labelAt=0.75,
)
edge(
    "g_mig_sec",
    "g_mig",
    "g_sec",
    "call",
    "read secrets",
    fromSide="r",
    toSide="l",
    fromAt=0.25,
    toAt=0.5,
    labelAt=0.6,
)
edge(
    "g_mig_db",
    "g_mig",
    "g_db",
    "call",
    "migrations",
    fromSide="r",
    toSide="l",
    fromAt=0.75,
    toAt=0.5,
    via=[[923, 326], [923, 400]],
    labelAt=0.5,
)
edge(
    "g_role_svc",
    "g_role",
    "g_svc",
    "control",
    "new revision",
    fromSide="r",
    toSide="l",
    fromAt=0.6,
    toAt=0.3,
    via=[[600, 405.6], [600, 476.8]],
    labelAt=0.8,
)
edge(
    "g_svc_db",
    "g_svc",
    "g_db",
    "call",
    "",
    fromSide="r",
    toSide="l",
    fromAt=0.5,
    toAt=0.8,
    via=[[940, 488], [940, 416.8]],
)
edge(
    "g_alb_ssm",
    "g_alb",
    "g_ssm",
    "data",
    "DNS name",
    fromSide="b",
    toSide="l",
    via=[[464, 688]],
    labelAt=0.4,
)
edge(
    "g_gh_alb",
    "g_gh",
    "g_alb",
    "call",
    "smoke test",
    fromSide="b",
    toSide="l",
    fromAt=0.7,
    via=[[126.6, 528]],
    labelAt=0.4,
)
edge("g_alb_svc", "g_alb", "g_svc", "call", "", fromSide="r", toSide="l", fromAt=0.143, toAt=0.857)
scene(
    "7. Release",
    "A manual run of Deploy DEV (develop) or Deploy PROD (main), or a push when DEPLOY_ON_PUSH is 'true': CI, offline builds, front checks, the history root (dev), the foundation root, NAT on, images, with postgres its root and the database migration, the app root and a smoke test.",
    [
        step(
            "CI first, then one deploy job",
            "Deploy DEV or Deploy PROD runs CI, then the reusable deploy.yml in the GitHub environment of the same name. It checks the IaC selector, the branch (develop for dev, main for prod) and the mode, then builds the roots with sam build and the seven arm64 images, all before any AWS credential exists.",
            pulse=["g_gh"],
        ),
        step(
            "Short-lived AWS access and front checks",
            "The job assumes the deploy role with OIDC for one hour and verifies the account. Read-only front checks: permissions boundary, certificate ISSUED, Cognito values present, artifacts bucket, names free, the history table owned by one tool, no dev start shortly before the NAT off time, and the prod gates.",
            flow=["g_gh_role"],
        ),
        step(
            "Foundation root",
            "In dev the history root goes first. The script then packages the foundation root, creates one change set with its six nested stacks, passes the guard and executes it (an empty change set is skipped). It then empties and tags the VPC default security group. review-only and evidence stop after the change sets.",
            flow=["g_role_iac"],
        ),
        step(
            "NAT on",
            "The script invokes the scheduler function with action on and waits until the private route uses an available NAT gateway, so the private subnets can reach ECR and Secrets Manager whatever the time of day.",
            flow=["g_role_fn", "g_fn_nat"],
        ),
        step(
            "Seven images pushed",
            "The images built earlier are pushed: the six service images with the commit SHA as tag, the migration image as migrate-<content hash> in its own repository. A tag that already exists is not pushed again (immutable repositories).",
            flow=["g_gh_ecr"],
        ),
        step(
            "The database is migrated",
            "Only with postgres: after the postgres root, a one-off Fargate task reads both secrets, applies the SQL migrations with the master credential and sets the application user password. Only the exit code and the stop reason are printed; any exit code other than 0 stops the release before the services change.",
            flow=["g_role_mig", "g_mig_sec", "~g_mig_sec", "g_mig_db"],
        ),
        step(
            "App root",
            "The app change set gets the masked outputs of the other roots (database and cache, or the history table) as typed parameters: edge, services, ingestion, alarms and, in dev, night stop. The services get new task definition revisions and ECS replaces their tasks, with rollback armed. In dev the script then wakes services stopped by the night stop. Prod adds termination protection and stack policies.",
            flow=["g_role_svc", "g_svc_db"],
        ),
        step(
            "The load balancer is published",
            "The edge nested stack writes the load balancer DNS name and hosted zone id to SSM; shared-resources reads them for its weighted alias.",
            flow=["g_alb_ssm"],
        ),
        step(
            "Smoke test",
            "The runner calls the API host name straight at this load balancer (curl --connect-to): POST without a token must get 401 and the preflight 204 or 200 with the allowed origin, within 10 tries. In dev a deploy then rehearses the prod nested stack policies.",
            flow=["g_gh_alb", "g_alb_svc", "~g_alb_svc", "~g_gh_alb"],
        ),
    ],
)

# =====================================================================================================
# 8. DynamoDB store (dev only)
# =====================================================================================================
begin("dynamo")
node("d_br", OUT(372), "client", "client-light", "Browser", "with ID token", T_BROWSER)
node(
    "d_alb", {**A(200), "h": 400}, "edge", "alb", "Load balancer", "ALB, HTTPS 443\n10 rules", T_ALB
)
node(
    "d_calc",
    NS(0),
    "compute",
    "ecs-task",
    "4 services",
    "add sub mul div",
    "The four calculation services. With DATA_STORE=dynamodb their task role has dynamodb:PutItem on the history table and kms:Decrypt on its key through DynamoDB; no database, cache or secret variable.",
)
node(
    "d_hist",
    NS(2),
    "compute",
    "ecs-task",
    "history service",
    "1 Fargate task",
    "The history service. With DATA_STORE=dynamodb its task role has dynamodb:Query on the table and kms:Decrypt on its key through DynamoDB.",
)
node(
    "d_ing",
    NS(4),
    "compute",
    "ecs-task",
    "Ingest task",
    "one per CSV",
    "The one-off ingest task. With DATA_STORE=dynamodb its task role has dynamodb:PutItem on the table and kms:Decrypt on its key.",
)
node(
    "d_ep",
    D(372),
    "edge",
    "vpc-endpoints",
    "DynamoDB",
    "gateway endpoint",
    "vpce-useast2-oecalc-ecs-dynamodb-<env> (network nested stack): a gateway endpoint on the private route table, so table traffic does not use the NAT gateway. Declared in prod too, where nothing uses it.",
)
node(
    "d_tb",
    R(372),
    "data",
    "dynamodb-table",
    "History table",
    "DynamoDB, dev",
    "tb-useast2-oecalc-ecs-history-<env> (history root, dev only): on demand, keys pk and sk, point-in-time recovery of 35 days, deletion protection.",
)
node(
    "d_key",
    R(520),
    "auth",
    "kms",
    "History key",
    "KMS, table only",
    "alias/kms-useast2-oecalc-ecs-history-<env> (history root): the customer managed key of the table, usable through DynamoDB only.",
)
edge(
    "d_br_alb",
    "d_br",
    "d_alb",
    "call",
    "HTTPS 443",
    fromSide="r",
    toSide="l",
    fromAt=0.5,
    toAt=0.5,
    labelAt=0.3,
)
edge("d_alb_calc", "d_alb", "d_calc", "call", "", fromSide="r", toSide="l", fromAt=0.06)
edge("d_alb_hist", "d_alb", "d_hist", "call", "", fromSide="r", toSide="l", fromAt=0.5)
edge(
    "d_calc_ep",
    "d_calc",
    "d_ep",
    "call",
    "PutItem",
    fromSide="r",
    toSide="l",
    toAt=0.25,
    via=[[930, 224], [930, 386]],
    labelAt=0.3,
)
edge("d_hist_ep", "d_hist", "d_ep", "call", "Query", fromSide="r", toSide="l", labelAt=0.3)
edge(
    "d_ing_ep",
    "d_ing",
    "d_ep",
    "call",
    "PutItem",
    fromSide="r",
    toSide="l",
    toAt=0.75,
    via=[[942, 576], [942, 414]],
    labelAt=0.3,
)
edge("d_ep_tb", "d_ep", "d_tb", "call", "", fromSide="r", toSide="l")
edge("d_tb_key", "d_tb", "d_key", "event", "encrypted", fromSide="b", toSide="t", labelAt=0.5)
scene(
    "8. DynamoDB store",
    "The second data store, selected with DATA_STORE=dynamodb in dev only: one DynamoDB table with its own key replaces the database and the cache. The API does not change. dev runs like this today, deployed with Terraform.",
    [
        step(
            "The same request",
            "The load balancer validates the token and forwards by path, exactly as with postgres.",
            flow=["d_br_alb", "d_alb_calc"],
        ),
        step(
            "A save is one transaction",
            "The calculation is written as an id marker and a history row in one transaction, so a repeated calculation_id keeps one row. There is no cache: the answer has X-Cache: BYPASS.",
            flow=["d_calc_ep", "d_ep_tb"],
        ),
        step(
            "History is a query",
            "The history service reads the rows newest first with a strongly consistent query.",
            flow=["d_alb_hist", "d_hist_ep", "d_ep_tb"],
        ),
        step(
            "CSV rows take the same path",
            "The ingest task saves the valid rows of a file in the table; the rest of the ingestion is the same as in scene 2.",
            flow=["d_ing_ep", "d_ep_tb"],
        ),
        step(
            "Its own key, one action each",
            "The table is encrypted with its own key. Each task role gets one table action and no secret.",
            flow=["d_tb_key"],
        ),
        step(
            "Kept when the rest goes",
            "The table, key and alias are in the history root: no workflow deletes it, and the resources stay even if the stack is deleted by hand. Switching from postgres leaves the postgres root until a Destroy DEV with scope unused-store.",
            pulse=["d_tb", "d_key"],
        ),
    ],
)

# =====================================================================================================
# 9. Night stop (dev only)
# =====================================================================================================
begin("night")
node(
    "n_sch",
    R(56),
    "ops",
    "eventbridge-scheduler",
    "10 schedules",
    "21:50 and 08:15",
    "evs-useast2-oecalc-ecs-<service>-{stop,start}-dev (night stop nested stack, dev only), America/Panama, 2 retries then the dead-letter queue. They call ecs:UpdateService directly (no function).",
)
node(
    "n_role",
    R(196),
    "auth",
    "iam-role",
    "Schedule role",
    "UpdateService",
    "iamr-useast2-oecalc-ecs-service-schedules-dev: ecs:UpdateService on the five services, send to the dead-letter queue and use its key. No iam:PassRole.",
)
node(
    "n_dlq",
    R(372),
    "ops",
    "sqs-queue",
    "Dead letters",
    "SQS queue",
    "The dead-letter queue of the environment: receives a schedule that could not be delivered after its retries; its alarm notifies.",
)
node(
    "n_svc",
    NS(2),
    "compute",
    "ecs",
    "5 services",
    "1 task each",
    "The five ECS services. Their desired count is 0 at night and ServiceDesiredCount (1) by day.",
)
node(
    "n_gh",
    OUT(372),
    "ops",
    "git-repository-light",
    "GitHub",
    "Deploy DEV",
    "The deployment workflow of dev. GitHub has no official AWS icon: generic repository icon.",
)
node(
    "n_mute",
    B(1, 0),
    "ops",
    "cw-alarm",
    "Mute rule",
    "21:45 to 08:45",
    "amr-useast2-oecalc-ecs-night-dev: mutes the actions of the five healthy-host alarms and the load balancer 5XX alarm for 11 hours from 21:45.",
)
node(
    "n_al",
    B(3, 0),
    "ops",
    "cw-alarm",
    "6 alarms",
    "hosts and 5XX",
    "Healthy hosts of the five target groups and load balancer 5XX.",
)
node("n_sns", B(5, 0), "ops", "sns-topic", "Alerts topic", "SNS, email", T_SNS)
edge("n_sch_role", "n_sch", "n_role", "event", "assumes", fromSide="b", toSide="t", labelAt=0.5)
edge(
    "n_sch_svc",
    "n_sch",
    "n_svc",
    "control",
    "desired count",
    fromSide="l",
    toSide="r",
    via=[[1000, 84], [1000, 400]],
    labelAt=0.3,
)
edge(
    "n_sch_dlq",
    "n_sch",
    "n_dlq",
    "event",
    "",
    fromSide="r",
    toSide="r",
    via=[[1376, 84], [1376, 400]],
)
edge("n_gh_svc", "n_gh", "n_svc", "control", "wake-up", fromSide="r", toSide="l", labelAt=0.25)
edge("n_mute_al", "n_mute", "n_al", "control", "", fromSide="r", toSide="l")
edge("n_al_sns", "n_al", "n_sns", "alert", "", fromSide="r", toSide="l")
scene(
    "9. Night stop",
    "dev only, in both data stores: the five services are stopped at night and started in the morning, Panama time, and the alarms that a stopped service would raise are muted.",
    [
        step(
            "21:45: alarms muted",
            "The mute rule starts: the five healthy-host alarms and the load balancer 5XX alarm run no action for 11 hours.",
            flow=["n_mute_al"],
        ),
        step(
            "21:50: services to 0",
            "The stop schedules assume their role and set the desired count of each service to 0. The NAT gateway goes away at 22:00 (scene 6).",
            flow=["n_sch_role", "n_sch_svc"],
            nodes={"n_svc": {"badge": "0 TASKS", "bk": "idle"}},
        ),
        step(
            "A schedule that fails",
            "After 2 retries an undelivered schedule goes to the dead-letter queue, whose alarm is not muted.",
            flow=["n_sch_dlq"],
        ),
        step(
            "08:15: services back",
            "The start schedules set each service back to ServiceDesiredCount, after the NAT gateway is on again (08:00).",
            flow=["n_sch_svc"],
            nodes={"n_svc": {"badge": "1 TASK", "bk": "ok"}},
        ),
        step(
            "08:45: mute ends",
            "CloudWatch then runs the action of an alarm whose state differs from the one at the start of the mute, so a service still down notifies.",
            flow=["n_al_sns"],
        ),
        step(
            "A deployment at night",
            "After the app root, in dev the deploy script raises any service below its count and waits until stable, even with an empty change set. dev then stays awake until the next 21:50.",
            flow=["n_gh_svc"],
        ),
    ],
)
