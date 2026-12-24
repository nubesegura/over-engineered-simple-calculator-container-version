"""Layers diagram of the ECS version: docs/architect_layers.drawio (and the PNG with --png).

Usage (from the repository root):
    python scripts/diagrams/architect_layers.py [<docs-dir>] [--png [<file.png>]]
    python scripts/diagrams/architect_layers.py --check
    python scripts/diagrams/architect_layers.py --detailed <dir> [--png]
Writes <docs-dir>/architect_layers.drawio (default: docs/ of the repository). --png also exports
the PNG (headless Chrome and viewer.diagrams.net) to <file.png> or <docs-dir>/architect_layers.png;
look at it before committing it as docs/architect_layers.png. --check builds the diagram in memory
and compares it byte for byte with docs/architect_layers.drawio: exit 1 when it differs or is
missing; it writes nothing and needs no browser. Unknown flags are rejected. --detailed writes
<dir>/architect_layers_detailed.drawio instead (deployed name patterns in every box; a local working copy,
never written to docs/).

Five lanes on one shared column grid, text-only boxes, numbered arrows. Sources: aws/cloudformation/templates
(stacks.json, root and nested templates, read through cfn_inventory.py), aws/src, aws/scripts/cfn_deploy.py,
.github/workflows/deploy*.yml. The components view is docs/architect_components.drawio. Needs drawio_lib.py
next to this file.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cfn_inventory import count, inventory  # noqa: E402
from drawio_lib import GREY, Diagram  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PAGE = REPO / "docs" / "architect_layers.drawio"
PARSER = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
PARSER.add_argument(
    "docs_dir",
    nargs="?",
    type=Path,
    default=REPO / "docs",
    help="folder of architect_layers.drawio (default: docs/ of the repository)",
)
PARSER.add_argument(
    "--png",
    nargs="?",
    const=True,
    default=False,
    metavar="FILE",
    help="also export the PNG (headless Chrome and network); default file: <docs-dir>/architect_layers.png",
)
PARSER.add_argument(
    "--check", action="store_true", help="compare with the committed file, write nothing"
)
PARSER.add_argument(
    "--detailed", type=Path, metavar="DIR", help="write the detailed variant to DIR instead"
)
ARGS = PARSER.parse_args()
DETAILED = ARGS.detailed is not None
INV = inventory()
N_ALARMS = count(INV, "AWS::CloudWatch::Alarm")
N_REPOS = count(INV, "AWS::ECR::Repository")
N_NESTED = sum(len(r["nested"]) for r in INV["roots"].values())
N_ROOTS = len(INV["roots"])
ROOT_KINDS = ",".join(INV["roots"])


def lbl(general: str, detail: str) -> str:
    return detail if DETAILED else general


W = 2500
d = Diagram("calculator ecs layers", W, 1700, cloud="aws")
d.title_bar(
    "Calculator, ECS version - layered view (one AWS account per environment, us-east-2)"
    + (" - detailed" if DETAILED else "")
)

LANES = [
    ("Client", "user"),
    ("Edge and identity", "net"),
    ("Compute (ECS Fargate)", "compute"),
    ("Data and events", "db"),
    ("Platform", "mgmt"),
]
TOP, LANE_H, GAP = 110, 180, 20
COL = {"A": 380, "B": 920, "C": 1460, "D": 2000}
BW, BH = 400, 100


DATA_LANE, DATA_H = 3, 240  # the data lane also holds the frame of the two stores
HEIGHTS = [DATA_H if i == DATA_LANE else LANE_H for i in range(len(LANES))]


def lane_y(i):
    return TOP + sum(HEIGHTS[:i]) + i * GAP


def mid(i):
    return lane_y(i) + HEIGHTS[i] / 2


stroke = [
    d.lane(f"lane{i}", lane_y(i), HEIGHTS[i], name, tint) for i, (name, tint) in enumerate(LANES)
]


def node(cid, lane, col, title, role, other=False, **kw):
    extra = {"stroke": GREY, "dashed": True} if other else {"stroke": stroke[lane]}
    d.node(
        cid,
        COL[col],
        mid(lane) - BH / 2,
        kw.pop("w", BW),
        BH,
        title,
        role,
        **extra,
        **kw,
    )


# ---- boxes -------------------------------------------------------------------------------------------
node(
    "browser",
    0,
    "A",
    "Browser (web page)",
    "Cognito ID token in the Authorization header",
    w=COL["B"] + BW - COL["A"],
)
node("uploader", 0, "C", "CSV uploader", "writes incoming/*.csv; not defined here")
node("gha", 0, "D", "GitHub Actions", "CI, then deploy.yml per environment", other=True)
node(
    "dns",
    1,
    "A",
    "API DNS name",
    lbl("weighted alias of shared-resources", "api.<web host>, weight API_WEIGHT_ECS"),
    other=True,
)
node(
    "alb",
    1,
    "B",
    "Application Load Balancer",
    lbl("HTTPS 443, JWT validation, 10 path rules", "alb-useast2-oecalc-ecs-api-<env>"),
)
node("pool", 1, "C", "Cognito user pool", "webpage repository; token keys (JWKS)", other=True)
node(
    "role",
    1,
    "D",
    "Deploy role (OIDC)",
    lbl("account baseline, not created here", "secret ROLE_ARN, one-hour session"),
    other=True,
)
node(
    "night",
    2,
    "A",
    "Night stop schedules, dev only",
    lbl("5 services to 0 at 21:50,<br>back at 08:15 (Panama)", "10 evs-...-<svc>-{stop,start}-dev"),
)
node(
    "svcs",
    2,
    "B",
    "Five HTTP services",
    lbl("add, sub, mul, div, history; 1 task each", "ecss-useast2-oecalc-ecs-<svc>-<env>"),
)
node(
    "ingest",
    2,
    "C",
    "Ingest task",
    lbl("one-off Fargate task per CSV file", "ecst-useast2-oecalc-ecs-ingest-<env>"),
)
node(
    "migrate",
    2,
    "D",
    "Migrate task",
    lbl("postgres only; one-off, run by the deploy", "ecst-useast2-oecalc-ecs-migrate-<env>"),
)
STORE_X, STORE_W = COL["A"] - 20, COL["B"] + BW - COL["A"] + 40
d.box(
    "store",
    STORE_X,
    lane_y(3) + 20,
    STORE_W,
    210,
    "History store: DATA_STORE selects one (both pass the same repository tests)",
    fill="#ffffff",
    stroke=stroke[3],
    dashed=True,
    valign="top",
    fs=14,
)
node(
    "ddb",
    3,
    "A",
    "History table (DynamoDB), dev only",
    lbl(
        "dynamodb; root history: own key,<br>kept when the rest is destroyed",
        "tb-useast2-oecalc-ecs-history-dev",
    ),
)
node(
    "db",
    3,
    "B",
    "PostgreSQL 17 (RDS) and Redis cache",
    lbl(
        "postgres (default); root postgres,<br>absent with dynamodb",
        "rds-/ecc-useast2-oecalc-ecs-<env>",
    ),
)
node(
    "bucket",
    3,
    "C",
    "Ingestion bucket and rule",
    lbl("S3 events to an EventBridge rule", "bckt-...-ecs-ingest-<account-id>-<env>"),
)
node(
    "secrets",
    3,
    "D",
    "Secrets Manager",
    lbl("postgres only: application and master", "sm-useast2-oecalc-ecs-app-<env>"),
)
node(
    "iac",
    4,
    "A",
    f"{N_ROOTS} root stacks in dev, {N_ROOTS - 1} in prod",
    lbl(
        f"CloudFormation, {N_NESTED} nested; {N_REPOS} ECR repositories",
        f"stk-useast2-oecalc-ecs-{{{ROOT_KINDS}}}-<env>",
    ),
)
node(
    "cw",
    4,
    "B",
    "CloudWatch",
    lbl(f"JSON logs, {N_ALARMS} alarms; night mute (dev)", "lg-/alrm-useast2-oecalc-ecs-*"),
)
node(
    "sns",
    4,
    "C",
    "Alerts topic and DLQ",
    lbl("SNS e-mail; SQS dead-letter queue", "sns-...-ecs-alerts-<env>, sqs-...-ecs-dlq-<env>"),
)
node(
    "fns",
    4,
    "D",
    "Scheduler and rotation",
    lbl(
        "NAT on 08:00-22:00 (dev); secret rotation (postgres)",
        "fnc-useast2-oecalc-ecs-{nat-scheduler,db-rotation}",
    ),
)

# ---- arrows (drawn in the order of the story) ----------------------------------------------------------
UP = -0.5
BX, BWIDE = COL["A"], COL["B"] + BW - COL["A"]
at = lambda col: round((COL[col] + BW / 2 - BX) / BWIDE, 4)  # noqa: E731
d.edge("browser", "dns", (at("A"), 1), (0.5, 0), num="auto", lp=UP)
d.edge("browser", "alb", (at("B"), 1), (0.5, 0), num="auto", lp=UP)
d.edge("alb", "pool", (1, 0.5), (0, 0.5), num="auto", kind="trust")
d.edge("alb", "svcs", (0.5, 1), (0.5, 0), num="auto", lp=UP)
d.edge(
    "svcs",
    "store",
    (0.5, 1),
    (round((COL["B"] + BW / 2 - STORE_X) / STORE_W, 4), 0),
    num="auto",
    lp=-0.3,
)
d.edge(
    "uploader", "bucket", (1, 0.5), (1, 0.5), [(1930, mid(0)), (1930, mid(3))], num="auto", lp=0.1
)
d.edge("bucket", "ingest", (0.5, 0), (0.5, 1), num="auto", kind="event", lp=UP)
d.edge(
    "ingest",
    "store",
    (0, 0.5),
    (1, round((mid(3) - lane_y(3) - 20) / 210, 4)),
    [(1390, mid(2)), (1390, mid(3))],
    num="auto",
    lp=0.0,
)
d.edge("night", "svcs", (1, 0.5), (0, 0.5), num="auto", kind="control")
d.edge("gha", "role", (0.5, 1), (0.5, 0), num="auto", kind="control", lp=UP)
d.edge("role", "migrate", (0.5, 1), (0.5, 0), num="auto", kind="control", lp=UP)
d.edge("migrate", "secrets", (0.5, 1), (0.5, 0), num="auto", lp=UP)
d.edge("secrets", "fns", (0.5, 1), (0.5, 0), num="auto", kind="event", lp=UP)
d.edge("cw", "sns", (1, 0.5), (0, 0.5), num="auto", kind="alert")

# ---- legend --------------------------------------------------------------------------------------------
bottom = d.legend(
    40,
    lane_y(len(LANES)) + 10,
    W - 80,
    [
        (
            1,
            "The browser resolves the API name; the weighted alias of shared-resources points to this load balancer.",
        ),
        (2, "HTTPS 443 with the ID token; HTTP 80 only redirects."),
        (
            3,
            "The load balancer validates the token against the pool keys (dashed: trust); 401 without a valid token.",
        ),
        (4, "Each service path is forwarded over HTTPS (port 8443) to its service."),
        (
            5,
            "The services save every calculation before the answer and read the history in the chosen store; with "
            "postgres the calculation services also use the Redis cache (200 ms timeout, fail-open).",
        ),
        (6, "A CSV file is written under incoming/ of the ingestion bucket."),
        (7, "The S3 event matches the rule, which starts one ingest task (dashed: event)."),
        (
            8,
            "The ingest task saves the valid rows in the chosen store, then moves the file and writes a report.",
        ),
        (
            9,
            "dev only: schedules set the services to 0 tasks at night and back in the morning (orange: control plane).",
        ),
        (10, "The deploy job assumes the baseline role with OIDC (orange: deployment)."),
        (
            11,
            "postgres only: after the postgres root and before the app root the deploy script runs the migrate task.",
        ),
        (
            12,
            "The migrate task reads both secrets, migrates the schema and sets the application password.",
        ),
        (
            13,
            "postgres only: Secrets Manager invokes the rotation function every 3 days (alternating users).",
        ),
        (
            14,
            "Alarms and EventBridge failure rules notify the alerts topic, which e-mails the owner.",
        ),
    ],
    notes=[
        "Not wired: every task and function logs to CloudWatch; with postgres the services and the ingest task read "
        "the application secret through the NAT gateway; they publish errors to the topic; one KMS key encrypts RDS, "
        "both secrets, S3, ECR, SNS and SQS (the history table has its own); images come from the ECR repositories; "
        "undeliverable events go to the dead-letter queue.",
        "dev: the NAT gateway exists only from 08:00 to 22:00 Panama time (scheduler function); prod keeps it on. S3 "
        "and DynamoDB use gateway endpoints. The night mute covers the healthy host and load balancer 5XX alarms "
        "from 21:45 to 08:45.",
        "Status: the CloudFormation stacks drawn here were never deployed. dev runs on Terraform (aws/terraform) with "
        "DATA_STORE=dynamodb; prod was never deployed.",
        "Grey dashed boxes belong to other repositories or are not created here. The components view is "
        "architect_components.drawio; the scenarios and the nested stack resources are in architecture-scenarios.html.",
        "Solid arrow: synchronous call. Dashed arrow: event or trust. Red dashed arrow: alert path. Orange dashed "
        "arrow: deployment or control plane. Grey dashed box: other repository or not created here. Box colours only "
        "follow their lane.",
    ],
    title="Flow legend and notes",
    semantics=False,
)
d.h = bottom + 40

if ARGS.check:
    # Same bytes as Diagram.write (UTF-8, LF); nothing is written and no browser is needed.
    fresh = d.xml().replace("\r\n", "\n").encode("utf-8")
    errors = [f for f in d.validate() if f[0] == "ERROR"]
    if DETAILED or errors or not PAGE.is_file() or PAGE.read_bytes() != fresh:
        print(
            f"FAIL docs/architect_layers.drawio is stale or invalid {errors}: "
            "run python scripts/diagrams/architect_layers.py, export the PNG and commit both"
        )
        sys.exit(1)
    print("OK docs/architect_layers.drawio is up to date")
    sys.exit(0)
if DETAILED:
    d.write(ARGS.detailed, "architect_layers_detailed", png=ARGS.png)
else:
    d.write(ARGS.docs_dir, "architect_layers", png=ARGS.png)
print("ok", "arrows", sorted(set(d.numbers)))
