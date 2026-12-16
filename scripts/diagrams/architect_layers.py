"""Layers diagram of the ECS version: docs/architect_layers.drawio (and the PNG with --png).

Usage (from the repository root):
    python scripts/diagrams/architect_layers.py [<docs-dir>] [--png [<file.png>]]
    python scripts/diagrams/architect_layers.py --check
Writes <docs-dir>/architect_layers.drawio (default: docs/ of the repository). --png also exports
the PNG (headless Chrome and viewer.diagrams.net) to <file.png> or <docs-dir>/architect_layers.png;
look at it before committing it as docs/architect_layers.png. --check builds the diagram in memory
and compares it byte for byte with docs/architect_layers.drawio: exit 1 when it differs or is
missing; it writes nothing and needs no browser. Unknown flags are rejected.

Five lanes on one shared column grid, text-only boxes, numbered arrows. Sources: templates/*.yaml
and stacks.json, src/backend, src/scheduler, src/rotation, .github/workflows/deploy.yml. The
components view is docs/architect_components.drawio. Needs drawio_lib.py next to this file.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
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
ARGS = PARSER.parse_args()

W = 2500
d = Diagram("calculator ecs layers", W, 1700, cloud="aws")
d.title_bar("Calculator, ECS version - layered view (one AWS account per environment, us-east-2)")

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


def lane_y(i):
    return TOP + i * (LANE_H + GAP)


def mid(i):
    return lane_y(i) + LANE_H / 2


stroke = [d.lane(f"lane{i}", lane_y(i), LANE_H, name, tint) for i, (name, tint) in enumerate(LANES)]


def node(cid, lane, col, title, role, other=False, **kw):
    extra = {"stroke": GREY, "dashed": True} if other else {"stroke": stroke[lane]}
    d.node(
        cid,
        COL[col],
        lane_y(lane) + (LANE_H - BH) / 2,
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
node("dns", 1, "A", "API DNS name", "weighted Route 53 record, other repository", other=True)
node("alb", 1, "B", "Application Load Balancer", "HTTPS 443, JWT validation, 10 path rules")
node("pool", 1, "C", "Cognito user pool", "webpage repository; token keys (JWKS)", other=True)
node("role", 1, "D", "Deploy role (OIDC)", "created outside this repository", other=True)
node("svcs", 2, "B", "Five HTTP services", "add, sub, mul, div, history; 1 task each")
node("ingest", 2, "C", "Ingest task", "one-off Fargate task per CSV file")
node("migrate", 2, "D", "Migrate task", "one-off, run by the pipeline per release")
node("redis", 3, "A", "Redis cache (ElastiCache)", "TLS; CloudFormation path only")
node("db", 3, "B", "PostgreSQL 17 (RDS)", "Single-AZ, TLS, private subnets")
node("bucket", 3, "C", "Ingestion bucket and rule", "S3 events to an EventBridge rule")
node("secrets", 3, "D", "Secrets Manager", "application and master secrets")
node(
    "iac", 4, "A", "13 stacks or 12 Terragrunt units", "IAC_TOOL picks CloudFormation or Terraform"
)
node("cw", 4, "B", "CloudWatch", "JSON logs and 18 alarms")
node("sns", 4, "C", "Alerts topic (SNS)", "email to the support mailbox")
node("fns", 4, "D", "Scheduler and rotation", "Lambda: NAT 08:00-22:00, secret every 3 days")

# ---- arrows (drawn in the order of the story) ----------------------------------------------------------
UP = -0.5
BX, BWIDE = COL["A"], COL["B"] + BW - COL["A"]
at = lambda col: round((COL[col] + BW / 2 - BX) / BWIDE, 4)  # noqa: E731
d.edge("browser", "dns", (at("A"), 1), (0.5, 0), num="auto", lp=UP)
d.edge("browser", "alb", (at("B"), 1), (0.5, 0), num="auto", lp=UP)
d.edge("alb", "pool", (1, 0.5), (0, 0.5), num="auto", kind="trust")
d.edge("alb", "svcs", (0.5, 1), (0.5, 0), num="auto", lp=UP)
d.edge("svcs", "redis", (0, 0.5), (0.5, 0), [(COL["A"] + BW / 2, mid(2))], num="auto", lp=-0.3)
d.edge("svcs", "db", (0.5, 1), (0.5, 0), num="auto", lp=UP)
d.edge(
    "uploader", "bucket", (1, 0.5), (1, 0.5), [(1930, mid(0)), (1930, mid(3))], num="auto", lp=0.1
)
d.edge("bucket", "ingest", (0.5, 0), (0.5, 1), num="auto", kind="event", lp=UP)
d.edge("ingest", "db", (0, 0.5), (1, 0.5), [(1390, mid(2)), (1390, mid(3))], num="auto", lp=0.0)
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
            "The browser resolves the API name; the weighted record of the other repository points to this load balancer.",
        ),
        (2, "HTTPS 443 with the ID token; HTTP 80 only redirects."),
        (
            3,
            "The load balancer validates the token against the pool keys (dashed: trust); 401 without a valid token.",
        ),
        (4, "Each service path is forwarded over HTTPS (port 8443) to its service."),
        (
            5,
            "The calculation services read and write the cache (200 ms timeout; a cache failure never fails a request).",
        ),
        (6, "Every calculation is saved before the answer; history reads the saved rows."),
        (7, "A CSV file is written under incoming/ of the ingestion bucket."),
        (8, "The S3 event matches the rule, which starts one ingest task (dashed: event)."),
        (9, "The ingest task saves the valid rows, then moves the file and writes a report."),
        (10, "The deploy job assumes the role with OIDC (orange: deployment)."),
        (11, "Between the two infrastructure phases the pipeline runs the migrate task."),
        (
            12,
            "The migrate task reads both secrets, migrates the schema and sets the application password.",
        ),
        (13, "Secrets Manager invokes the rotation function every 3 days (alternating users)."),
        (
            14,
            "Alarms and EventBridge failure rules notify the alerts topic, which emails the owner.",
        ),
    ],
    notes=[
        "Not wired: every task and function logs to CloudWatch; the services and the ingest task read the application "
        "secret through the NAT gateway and publish errors to the topic; one KMS key encrypts logs, S3, SNS, ECR, RDS "
        "and secrets; images come from six ECR repositories.",
        "The NAT gateway exists only from 08:00 to 22:00 Panama time (scheduler function); S3 uses a gateway endpoint.",
        "Grey dashed boxes belong to other repositories or are not created here. The components view is "
        "architect_components.drawio; the scenarios and every stack resource are in architecture-scenarios.html.",
        "Solid arrow: synchronous call. Dashed arrow: event or trust. Red dashed arrow: alert path. Orange dashed arrow: "
        "deployment. Grey dashed box: other repository or not created here. Box colours only follow their lane.",
    ],
    title="Flow legend and notes",
    semantics=False,
)
d.h = bottom + 40

if ARGS.check:
    # Same bytes as Diagram.write (UTF-8, LF); nothing is written and no browser is needed.
    fresh = d.xml().replace("\r\n", "\n").encode("utf-8")
    errors = [f for f in d.validate() if f[0] == "ERROR"]
    if errors or not PAGE.is_file() or PAGE.read_bytes() != fresh:
        print(
            f"FAIL docs/architect_layers.drawio is stale or invalid {errors}: "
            "run python scripts/diagrams/architect_layers.py, export the PNG and commit both"
        )
        sys.exit(1)
    print("OK docs/architect_layers.drawio is up to date")
    sys.exit(0)
d.write(ARGS.docs_dir, "architect_layers", png=ARGS.png)
print("ok", "arrows", sorted(set(d.numbers)))
