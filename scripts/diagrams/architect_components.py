"""Components diagram of the ECS version: docs/architect_components.drawio (and the PNG with --png).

Usage (from the repository root):
    python scripts/diagrams/architect_components.py [<docs-dir>] [--png [<file.png>]]
    python scripts/diagrams/architect_components.py --check
    python scripts/diagrams/architect_components.py --detailed <dir> [--png]
Writes <docs-dir>/architect_components.drawio (default: docs/ of the repository), the general view: one official
icon per component, numbered arrows, external owners in grey dashed boxes. --detailed writes
<dir>/architect_components_detailed.drawio instead: deployed name patterns on every icon and, under the legend,
every resource of every nested stack with its name (for a local working copy; never written to docs/).
--png also exports the PNG (headless Chrome and viewer.diagrams.net); look at it before committing it.
--check builds the general diagram in memory and compares it byte for byte with docs/architect_components.drawio:
exit 1 when it differs or is missing; it writes nothing and needs no browser.

Sources: aws/cloudformation/templates (stacks.json, root and nested templates) through cfn_inventory.py,
aws/src, aws/scripts/cfn_deploy.py and .github/workflows/deploy*.yml. Icons: the official AWS SVG files of
architecture/icons/ and icons/ (copied byte for byte from the AWS Architecture Icons), embedded in the file.
"""

from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cfn_inventory import count, inventory, names  # noqa: E402
from drawio_lib import Diagram  # noqa: E402

REPO = HERE.parents[1]
PAGE = REPO / "docs" / "architect_components.drawio"
ICON_DIRS = (HERE / "architecture" / "icons", HERE / "icons")


def ico(key: str) -> str:
    """Official icon as a draw.io data URI (the file bytes, base64, no ';base64' marker)."""
    for d in ICON_DIRS:
        f = d / f"{key}.svg"
        if f.is_file():
            return "data:image/svg+xml," + base64.b64encode(f.read_bytes()).decode("ascii")
    raise SystemExit(
        f"icon {key}: no file in {', '.join(str(d.relative_to(REPO)) for d in ICON_DIRS)}"
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument(
        "docs_dir", nargs="?", type=Path, default=REPO / "docs", help="folder of the .drawio"
    )
    p.add_argument(
        "--png", nargs="?", const=True, default=False, metavar="FILE", help="also export the PNG"
    )
    p.add_argument(
        "--check", action="store_true", help="compare with the committed file, write nothing"
    )
    p.add_argument(
        "--detailed", type=Path, metavar="DIR", help="write the detailed variant to DIR instead"
    )
    return p.parse_args()


# ---- grid --------------------------------------------------------------------------------------------
W = 3000
AX, RX = 150, 2900  # actors left and right
X_ALB = 840  # public subnet column
X_SVC = 1290  # ECS cluster column
X_DATA = 1720  # data column of the private subnets
XA, XB, XC = 2100, 2380, 2620  # regional columns outside the VPC
R1, R2, R3, R4, R5 = 650, 900, 1160, 1380, 1600  # rows inside the VPC
RB = 1840  # row under the VPC (regional services)
RD = 2030  # deploy row
STRIP = 230  # icons of the external owners above the account
Y_DNS, Y_JWKS, Y_SSM = 120, 330, 340  # corridors above the account
X_RUN = 1180  # corridor of the run-task arrow inside the cluster
Y_RUN = 1965  # corridor between the regional row and the deploy row


def build(detailed: bool) -> Diagram:
    inv = inventory()
    n_roots = len(inv["roots"])
    n_nested = sum(len(r["nested"]) for r in inv["roots"].values())
    root_kinds = ",".join(inv["roots"])

    def lbl(general: str, detail: str) -> str:
        return detail if detailed else general

    d = Diagram("calculator ecs components", W, 2400, cloud="aws")
    d.title_bar(
        "Calculator, ECS version - AWS components (one account per environment, us-east-2)"
        + (" - detailed" if detailed else "")
    )
    d.text(
        "subtitle",
        54,
        86,
        W - 108,
        24,
        f"CloudFormation definition: {n_roots} root stacks in dev, {n_roots - 1} in prod ({', '.join(inv['roots'])}; history "
        f"in dev only), {n_nested} nested stacks. Never deployed: dev runs the same resources with Terraform and DynamoDB.",
        fs=14,
    )

    # ---- external owners (above the account) --------------------------------------------------------
    d.container("ext_web", 600, 150, 400, 160, "webpage repository", "external")
    d.container(
        "ext_shared", 1040, 150, 760, 160, "shared-resources and DNS repositories", "external"
    )
    d.container("ext_addons", 1840, 150, 910, 160, "account add-ons", "external")
    d.icon(
        "pool",
        680,
        STRIP,
        ico("cognito"),
        "sec",
        "Cognito user pool<br>and app client",
        lab="right",
    )
    d.icon(
        "cert",
        1120,
        STRIP,
        ico("certificate-manager"),
        "sec",
        lbl("ACM certificate<br>of the API host", "/oecalc/&lt;env&gt;/<br>api-certificate-arn"),
        lab="right",
    )
    d.icon(
        "alias",
        1480,
        STRIP,
        ico("route-53"),
        "net",
        "Route 53 weighted alias<br>api.&lt;web host&gt;, ecs weight",
        lab="right",
    )
    d.icon(
        "webacl",
        1920,
        STRIP,
        ico("waf"),
        "sec",
        "Regional web ACL<br>optional, none today",
        lab="right",
    )
    d.icon(
        "artifacts",
        2300,
        STRIP,
        ico("s3-bucket"),
        "storage",
        lbl(
            "SAM artifacts bucket<br>packaged templates",
            "/addons/org/sam-artifacts/<br>bucket-name (SSM)",
        ),
        lab="right",
    )

    # ---- actors --------------------------------------------------------------------------------------
    d.icon("browser", AX, R1, ico("client-light"), "user", "Browser<br>web page, ID token")
    d.icon(
        "github",
        AX,
        RD,
        ico("git-repository-light"),
        "user",
        "GitHub Actions<br>deploy.yml (generic icon)",
    )
    d.icon("uploader", RX, RB, ico("user-light"), "user", "Uploader<br>writes incoming/*.csv")
    d.icon("mailbox", RX, R3, ico("email-light"), "user", "Support mailbox<br>SUPPORT_EMAIL secret")

    # ---- account, region, VPC ------------------------------------------------------------------------
    d.container(
        "account", 300, 360, 2480, 1840, "AWS account of the environment (dev or prod)", "account"
    )
    d.container("baseline", 330, 1910, 240, 250, "account baseline", "external")
    d.icon(
        "role",
        450,
        RD,
        ico("iam-role"),
        "sec",
        lbl("Deploy role<br>OIDC, boundary", "ROLE_ARN secret<br>OIDC, 1 hour"),
    )
    d.container("region", 600, 400, 2150, 1780, "Region us-east-2", "region")
    d.container(
        "vpc",
        640,
        450,
        1320,
        1260,
        lbl("VPC, 2 Availability Zones", "vpc-useast2-oecalc-ecs-&lt;env&gt;, 2 AZs"),
        "vpc",
    )
    d.container("pub", 670, 500, 340, 1180, "Public subnets (a, b)", "subnet")
    d.container("priv", 1040, 500, 890, 1180, "Private subnets (a, b)", "subnet")
    d.container(
        "cluster",
        1070,
        540,
        440,
        1120,
        lbl("ECS cluster (Fargate, arm64)", "ecsc-useast2-oecalc-ecs-&lt;env&gt;"),
        "subnet",
        stroke=d.cat["compute"],
    )

    # root stacks drawn as groups: the optional one and the kept one
    d.container("root_pg", 1650, 588, 272, 670, "root postgres (optional)", "stack")
    d.container("root_hist", 1990, 1300, 510, 200, "root history (dev): kept", "stack")

    # public subnets
    d.icon(
        "alb",
        X_ALB,
        R1,
        ico("alb"),
        "net",
        lbl(
            "Application Load Balancer<br>443 JWT rules, 80 redirect",
            "alb-useast2-oecalc-ecs-<br>api-&lt;env&gt;",
        ),
    )
    d.icon(
        "nat",
        X_ALB,
        R2,
        ico("nat"),
        "net",
        lbl(
            "NAT gateway, Elastic IP<br>made by the scheduler",
            "nat-useast2-oecalc-ecs-&lt;env&gt;<br>no stack owns it",
        ),
        lab="above",
    )
    d.icon(
        "igw",
        930,
        1200,
        ico("igw"),
        "net",
        lbl("Internet<br>gateway", "igw-useast2-<br>oecalc-ecs-&lt;env&gt;"),
    )

    # ECS cluster
    svc_names = ", ".join(
        n.split("-ecs-")[1].removesuffix("-<env>") for n in names(inv, "AWS::ECS::Service")
    )
    d.icon(
        "svcs",
        X_SVC,
        R1,
        ico("ecs"),
        "compute",
        lbl(
            f"5 HTTP services<br>{svc_names}",
            "ecss-useast2-oecalc-ecs-<br>{add,sub,mul,div,history}",
        ),
    )
    d.icon(
        "migrate",
        X_SVC,
        R2,
        ico("ecs-task"),
        "compute",
        lbl("Migrate task<br>postgres only", "ecst-useast2-oecalc-ecs-<br>migrate-&lt;env&gt;"),
    )
    d.icon(
        "ingest",
        X_SVC,
        R3,
        ico("ecs-task"),
        "compute",
        lbl("Ingest task<br>one-off per CSV", "ecst-useast2-oecalc-ecs-<br>ingest-&lt;env&gt;"),
        lab="right",
    )

    # data column of the private subnets
    d.icon(
        "redis",
        X_DATA,
        R1,
        ico("elasticache-for-redis"),
        "db",
        lbl("Redis OSS 7.1<br>postgres only", "ecc-useast2-oecalc-<br>ecs-&lt;env&gt;"),
        lab="right",
    )
    d.icon(
        "db",
        X_DATA,
        R2,
        ico("rds"),
        "db",
        lbl("PostgreSQL 17 (RDS)<br>postgres only", "rds-useast2-oecalc-<br>ecs-&lt;env&gt;"),
        lab="right",
    )
    d.icon(
        "rotation",
        X_DATA,
        R3,
        ico("lambda-function"),
        "compute",
        lbl(
            "Rotation function<br>postgres only",
            "fnc-useast2-oecalc-ecs-<br>db-rotation-&lt;env&gt;",
        ),
    )
    d.icon(
        "s3ep",
        X_DATA,
        R5,
        ico("vpc-endpoints"),
        "net",
        lbl(
            "S3 gateway endpoint<br>files and image layers",
            "vpce-useast2-oecalc-<br>ecs-s3-&lt;env&gt;",
        ),
        lab="right",
    )

    d.icon(
        "ddbep",
        X_DATA,
        R4,
        ico("vpc-endpoints"),
        "net",
        lbl(
            "DynamoDB gateway<br>endpoint",
            "vpce-useast2-oecalc-<br>ecs-dynamodb-&lt;env&gt;",
        ),
    )
    d.icon(
        "table",
        XA,
        R4,
        ico("dynamodb-table"),
        "db",
        lbl("History table<br>(DynamoDB)", "tb-useast2-oecalc-<br>ecs-history-dev"),
    )
    d.icon(
        "histkey",
        XB,
        R4,
        ico("kms"),
        "sec",
        lbl(
            "History key (KMS)<br>for this table only",
            "alias/kms-useast2-oecalc-<br>ecs-history-dev",
        ),
    )

    # night stop (dev only)
    d.icon(
        "nightsched",
        XB,
        690,
        ico("eventbridge-scheduler"),
        "integ",
        lbl(
            "10 schedules (dev)<br>21:50 off, 08:15 on",
            "evs-...-&lt;service&gt;-<br>{stop,start}-dev",
        ),
        lab="above",
    )
    d.icon(
        "nightrole",
        XC,
        690,
        ico("iam-role"),
        "sec",
        lbl("Schedule role<br>ecs:UpdateService", "iamr-...-ecs-service-<br>schedules-dev"),
    )
    d.icon(
        "mute",
        XC,
        850,
        ico("cw-alarm"),
        "mgmt",
        lbl("Night mute rule (dev)<br>21:45 to 08:45", "amr-...-ecs-<br>night-dev"),
        lab="left",
    )

    # regional services outside the VPC
    d.icon(
        "ssm",
        XA,
        600,
        ico("ssm-parameter-store"),
        "mgmt",
        lbl(
            "2 SSM parameters<br>ALB DNS name, zone id",
            "/oecalc/&lt;env&gt;/api-backends/<br>ecs/{dns-name,hosted-zone-id}",
        ),
    )
    n_alarms = count(inv, "AWS::CloudWatch::Alarm")
    d.icon(
        "alarms",
        XC,
        1010,
        ico("cw-alarm"),
        "mgmt",
        lbl(
            f"{n_alarms} CloudWatch alarms<br>incl. 2 table throttles",
            f"{n_alarms} alarms<br>alrm-useast2-oecalc-ecs-*",
        ),
        lab="left",
    )
    d.icon(
        "secrets",
        XA,
        R3,
        ico("secrets-manager"),
        "sec",
        lbl(
            "2 secrets (app, master)<br>postgres only",
            "sm-useast2-oecalc-ecs-<br>app-&lt;env&gt; + RDS master",
        ),
    )
    d.icon(
        "rules",
        XB,
        R3,
        ico("eventbridge-rule"),
        "integ",
        lbl(
            "Failure rules<br>task, rotation failed",
            "evr-...-task-failed,<br>evr-...-db-rotation-failed",
        ),
        lab="left",
    )
    d.icon(
        "sns",
        XC,
        R3,
        ico("sns-topic"),
        "integ",
        lbl(
            "Alerts topic (SNS)<br>e-mail subscription",
            "sns-useast2-oecalc-<br>ecs-alerts-&lt;env&gt;",
        ),
    )
    d.icon(
        "dlq",
        XC,
        R4,
        ico("sqs-queue"),
        "integ",
        lbl("Dead-letter queue<br>SQS, alarm", "sqs-useast2-oecalc-<br>ecs-dlq-&lt;env&gt;"),
    )
    d.icon(
        "natfn",
        X_ALB,
        RB,
        ico("lambda-function"),
        "compute",
        lbl(
            "NAT scheduler<br>Lambda, outside VPC",
            "fnc-useast2-oecalc-ecs-<br>nat-scheduler-&lt;env&gt;",
        ),
    )
    d.icon(
        "sched",
        1060,
        RB,
        ico("eventbridge-scheduler"),
        "integ",
        lbl(
            "2 schedules<br>08:00 on, 22:00 off",
            "evs-...-nat-on/off-&lt;env&gt;<br>disabled in prod",
        ),
    )
    d.icon(
        "ingrule",
        X_SVC,
        RB,
        ico("eventbridge-rule"),
        "integ",
        lbl("Ingest rule<br>Object Created, CSV", "evr-useast2-oecalc-ecs-<br>ingest-&lt;env&gt;"),
    )
    d.icon(
        "bucket",
        XA,
        RB,
        ico("s3-bucket"),
        "storage",
        lbl(
            "Ingestion bucket<br>KMS, versioned",
            "bckt-useast2-oecalc-ecs-ingest-<br>&lt;account-id&gt;-&lt;env&gt;",
        ),
    )
    d.icon(
        "cfn",
        X_ALB,
        RD,
        ico("cloudformation"),
        "mgmt",
        lbl(
            f"{n_roots} root stacks<br>{n_nested} nested stacks",
            f"stk-useast2-oecalc-ecs-<br>{{{root_kinds}}}<br>-&lt;env&gt;",
        ),
        lab="right",
    )
    n_repos = count(inv, "AWS::ECR::Repository")
    d.icon(
        "ecr",
        X_SVC,
        RD,
        ico("ecr"),
        "compute",
        lbl(
            f"ECR, {n_repos} repositories<br>immutable, scan on push",
            "ecr-useast2-oecalc-ecs-<br>{svc,ingest,migrate}-&lt;env&gt;",
        ),
        lab="right",
    )

    # cross-cutting band (not wired)
    d.container("band", 1560, 1920, 1160, 230, "Cross-cutting (not wired)", "band")
    d.icon(
        "kms",
        1660,
        RD,
        ico("kms"),
        "sec",
        lbl("KMS key<br>data at rest", "alias/kms-useast2-oecalc-<br>ecs-data-&lt;env&gt;"),
    )
    d.icon(
        "logs",
        1940,
        RD,
        ico("cw-logs"),
        "mgmt",
        lbl(
            "CloudWatch Logs<br>JSON, 14 or 90 days", "lg-useast2-oecalc-ecs-*<br>/aws/lambda/fnc-*"
        ),
    )
    n_roles = count(inv, "AWS::IAM::Role")
    d.icon(
        "iam",
        2220,
        RD,
        ico("iam-role"),
        "sec",
        lbl(
            f"{n_roles} IAM roles<br>baseline boundary",
            f"{n_roles} roles iamr-useast2-<br>oecalc-ecs-*",
        ),
    )
    d.icon(
        "sgs",
        2500,
        RD,
        ico("firewall-light"),
        "net",
        lbl(
            "5 security groups<br>by reference", "sgp-useast2-oecalc-ecs-<br>{alb,svc,job,db,cache}"
        ),
    )

    # ---- arrows, in the order of the story --------------------------------------------------------------
    # request path
    d.edge(
        "browser", "alias", (0.5, 0), (0.5, 0), [(AX, Y_DNS), (1480, Y_DNS)], num="auto", lp=-0.9
    )
    d.edge("browser", "alb", (1, 0.5), (0, 0.5), num="auto", lp=-0.6)
    d.edge(
        "alb",
        "pool",
        (0.5, 0),
        (0.5, 1),
        [(X_ALB, Y_JWKS), (680, Y_JWKS)],
        num="auto",
        kind="trust",
        lp=-0.3,
    )
    d.edge("alb", "svcs", (1, 0.5), (0, 0.5), num="auto", lp=-0.4)
    d.edge("svcs", "redis", (1, 0.5), (0, 0.5), num="auto", lp=-0.3)
    d.edge("svcs", "db", (1, 0.8), (0, 0.2), [(1560, 673.4), (1560, 876.6)], num="auto", lp=0.2)
    d.edge(
        "svcs",
        "ddbep",
        (1, 0.2),
        (0, 0.3),
        [(1535, 626.6), (1535, 1364.4)],
        num="auto",
        lp=0.55,
    )
    d.edge("ddbep", "table", (1, 0.5), (0, 0.5), num="auto", lp=-0.2)
    d.edge("svcs", "nat", (0, 0.8), (1, 0.5), [(1110, 673.4), (1110, R2)], num="auto", lp=0.5)
    # ingestion
    d.edge("uploader", "bucket", (0, 0.5), (1, 0.5), num="auto", lp=-0.5)
    d.edge("bucket", "ingrule", (0, 0.5), (1, 0.5), num="auto", kind="event", lp=0.5)
    d.edge("ingrule", "ingest", (0.2, 0), (0.2, 1), num="auto", kind="event", lp=0.3)
    d.edge("ingest", "s3ep", (0.5, 1), (0, 0.5), [(X_SVC, R5)], num="auto", lp=0.6)
    d.edge("s3ep", "bucket", (0.5, 1), (0.5, 0), [(X_DATA, 1760), (XA, 1760)], num="auto", lp=0.0)
    d.edge(
        "ingest",
        "db",
        (0.5, 0),
        (0, 0.8),
        [(X_SVC, 1060), (1600, 1060), (1600, 923.4)],
        num="auto",
        lp=-0.6,
    )
    d.edge("ingest", "ddbep", (0.8, 1), (0, 0.7), [(1313.4, 1395.6)], num="auto", lp=0.3)
    # operations
    d.edge("sched", "natfn", (0, 0.5), (1, 0.5), num="auto", kind="event", lp=0.0)
    d.edge("natfn", "nat", (0.5, 0), (0.5, 1), num="auto", kind="control", lp=-0.5)
    d.edge("secrets", "rotation", (0, 0.5), (1, 0.5), num="auto", kind="event", lp=0.5)
    d.edge("rotation", "db", (0.5, 0), (0.5, 1), num="auto", lp=0.0)
    # night stop
    d.edge(
        "nightsched",
        "svcs",
        (0, 0.5),
        (0.8, 0),
        [(2250, 690), (2250, 528), (1313.4, 528)],
        num="auto",
        kind="control",
        lp=-0.2,
    )
    d.edge("nightsched", "nightrole", (1, 0.5), (0, 0.5), num="auto", kind="trust")
    d.edge("mute", "alarms", (0.5, 1), (0.5, 0), num="auto", kind="control")
    # deployment
    d.edge("github", "role", (1, 0.5), (0, 0.5), num="auto", kind="trust", lp=0.0)
    d.edge("role", "cfn", (1, 0.5), (0, 0.5), num="auto", kind="control", lp=0.3)
    d.edge(
        "role",
        "ecr",
        (1, 0.85),
        (0.5, 1),
        [(520, 2057.3), (520, 2120), (X_SVC, 2120)],
        num="auto",
        kind="control",
        lp=0.4,
    )
    d.edge(
        "role",
        "migrate",
        (0.5, 0),
        (0, 0.5),
        [(450, Y_RUN), (X_RUN, Y_RUN), (X_RUN, R2)],
        num="auto",
        kind="control",
        lp=0.8,
    )
    d.edge("migrate", "db", (1, 0.5), (0, 0.5), num="auto", lp=0.3)
    d.edge(
        "ssm",
        "alias",
        (0.5, 0),
        (0.5, 1),
        [(XA, Y_SSM), (1480, Y_SSM)],
        num="auto",
        kind="external",
        lp=0.5,
    )
    # alerts
    d.edge("alarms", "sns", (0.5, 1), (0.5, 0), num="auto", kind="alert", lp=0.0)
    d.edge("rules", "sns", (1, 0.5), (0, 0.5), num="auto", kind="alert", lp=0.0)
    d.edge(
        "rules",
        "dlq",
        (0.5, 1),
        (0.5, 0),
        [(XB, 1290), (XC, 1290)],
        num="auto",
        kind="event",
        lp=0.0,
    )
    d.edge("sns", "mailbox", (1, 0.5), (0, 0.5), num="auto", kind="alert", lp=-0.3)

    steps = [
        "Request path",
        "The browser resolves api.&lt;web host&gt;; the weighted alias of shared-resources points to this load balancer.",
        "HTTPS 443 with the Cognito ID token (TLS 1.3 policy, shared-resources certificate); HTTP 80 only redirects.",
        "jwt-validation against the pool keys (JWKS): issuer, aud = app client, token_use = id; 401 otherwise (dashed: trust).",
        "Path rules forward to the service over HTTPS 8443; the preflight passes without a token; anything else is a JSON 404.",
        "DATA_STORE=postgres: read-through cache, 200 ms timeout, fail-open (a cache failure never fails a request).",
        "DATA_STORE=postgres: every calculation is saved over TLS before the answer; history reads the saved rows.",
        "DATA_STORE=dynamodb (dev only): calculations are saved and history is queried through the DynamoDB gateway "
        "endpoint, not the NAT; no cache, secret or database.",
        "The table is encrypted with its own key; both and the alias stay when everything else is destroyed.",
        "Egress 443 through the NAT gateway: ECR, SNS, CloudWatch Logs and, with postgres, Secrets Manager "
        "(no interface endpoints).",
        "CSV ingestion",
        "A CSV file is written under incoming/ of the ingestion bucket.",
        "S3 Object Created goes to EventBridge; the ingest rule matches incoming/*.csv (dashed: event).",
        "The rule runs one Fargate ingest task (3 retries in 1 hour, then the dead-letter queue).",
        "The task reads the file through the S3 gateway endpoint (no NAT traffic) ...",
        "... and moves it to processed/ or rejected/ with a report under reports/.",
        "DATA_STORE=postgres: valid rows are saved in PostgreSQL; a repeated row creates no duplicate.",
        "DATA_STORE=dynamodb: the same, saved in the history table through the gateway endpoint.",
        "Operations",
        "dev: two schedules invoke the NAT scheduler at 08:00 and 22:00 Panama time (disabled in prod).",
        "The function creates or deletes the NAT gateway and the private default route (orange: control plane).",
        "postgres: Secrets Manager invokes the rotation function every 3 days (application secret; RDS rotates the master secret).",
        "The function sets the password of the inactive database user, tests it, then makes it current.",
        "Night stop (dev only)",
        "10 schedules set the desired count of the 5 services to 0 at 21:50 and back to 1 at 08:15 Panama time "
        "(orange: control plane).",
        "The schedules use their own role: ecs:UpdateService on the 5 services and the dead-letter queue.",
        "The mute rule silences the 5 healthy-host alarms and the load balancer 5XX alarm from 21:45 to 08:45.",
        "Deployment",
        "deploy.yml with aws/scripts/cfn_deploy.py: the deploy job assumes the baseline deploy role with OIDC for one "
        "hour (dashed: trust).",
        "Change sets, guard, execute: history (dev), foundation, postgres (postgres only) and, after the migration, app.",
        "Seven arm64 images are pushed (commit SHA tags; the migration image by content hash).",
        "postgres: before the app root the script turns the NAT on and runs the migrate task ...",
        "... which migrates the schema with the master secret and sets the application password.",
        "The edge stack publishes the load balancer DNS name and zone id; the shared alias reads them "
        "(grey: other repository).",
        "Alerts",
        "Every alarm notifies the alerts topic (red: alert path).",
        "Task failed and rotation failed (postgres) rules notify the same topic.",
        "Events a rule or schedule could not deliver go to the dead-letter queue; its alarm notifies too.",
        "The topic e-mails the support mailbox (address only in a GitHub secret and a NoEcho parameter).",
    ]
    headings = {
        "Request path",
        "CSV ingestion",
        "Operations",
        "Night stop (dev only)",
        "Deployment",
        "Alerts",
    }
    legend, n = [], 0
    for text in steps:
        n += text not in headings
        legend.append((None if text in headings else n, text))
    notes = [
        "Data store: DATA_STORE selects postgres (default; root postgres with database, cache, secrets and rotation) "
        "or dynamodb (dev only; history table). The root history exists in dev in both modes. Switching to dynamodb "
        "keeps root postgres until the unused-store destroy. Prod declares the DynamoDB endpoint and does not use it.",
        "Status: these CloudFormation stacks were never deployed. dev runs on Terraform with DATA_STORE=dynamodb; "
        "prod was never deployed. Orange boxes are root stacks drawn as groups.",
        "Not wired (cross-cutting band): one KMS key per environment encrypts RDS, both secrets, the bucket, ECR, SNS "
        "and SQS (the history table has its own); every task and function logs to CloudWatch Logs; every role has the "
        "baseline permissions boundary; security groups only by reference (no SSH, no public IP on tasks). "
        "ElastiCache uses the service key.",
        "Not drawn: with postgres the services also read the application secret; they publish errors to the topic "
        "(through the NAT); execution roles pull from ECR; the VPC default security group is emptied by the deploy "
        "script; flow logs, Container Insights and RDS log exports exist in prod only; the web ACL association exists "
        "only when a web ACL ARN is given (none today); load balancer access logs go to the log bucket of the account add-ons.",
        "Single points of failure accepted by the owner: one task per service and one NAT gateway; with postgres, a "
        "Single-AZ database and one cache node. The layers view is architect_layers.drawio; scenarios and the nested "
        "stack resources are in architecture-scenarios.html.",
        "Solid arrow: synchronous call. Dashed arrow: event or trust. Red dashed arrow: alert path. Orange dashed "
        "arrow: deployment or control plane. Grey dashed box or arrow: other repository or not managed here. "
        "GitHub, the browser, the uploader and the mailbox use generic icons.",
    ]
    bottom = d.legend(
        40, 2230, W - 80, legend, notes=notes, title="Flow legend and notes", semantics=False
    )
    if detailed:
        bottom = stacks_panel(d, inv, bottom + 40)
    d.h = bottom + 40
    return d


def stacks_panel(d: Diagram, inv: dict, top: int) -> int:
    """Detailed variant: one orange box per nested stack with every resource (logical id, type, name)."""
    d.text(
        "stacks_title",
        40,
        top,
        W - 80,
        30,
        "Every resource of every nested stack (deployed name pattern)",
        fs=18,
        bold=True,
    )
    y0, cols, gap = top + 40, 3, 30
    cw = (W - 80 - gap * (cols - 1)) / cols
    heights = [0] * cols
    k = 0
    for root, spec in inv["roots"].items():
        for n in spec["nested"]:
            lines = []
            for r in n["resources"]:
                cond = {"IsDev": " [dev]", "IsProd": " [prod]"}.get(
                    r["condition"], f" [if {r['condition']}]" if r["condition"] else ""
                )
                short = r["type"].split("::", 1)[1]
                lines.append(
                    f"<b>{r['logical']}</b>{cond} {short}"
                    + (
                        f"<br>&nbsp;&nbsp;{r['name'].replace('<', '&lt;').replace('>', '&gt;')}"
                        if r["name"]
                        else ""
                    )
                )
            h = 60 + sum(2 if "<br>" in s else 1 for s in lines) * 17
            col = heights.index(min(heights))
            x, y = 40 + col * (cw + gap), y0 + heights[col]
            title = (
                f"{n['logical']} ({'SAM, ' if n['sam'] else ''}nested in {root}) - {n['template']}"
            )
            d.container(f"stk{k}", x, y, cw, h, title, "stack")
            d.text(f"stk{k}_body", x + 16, y + 34, cw - 32, h - 40, "<br>".join(lines), fs=12)
            heights[col] += h + gap
            k += 1
    return int(y0 + max(heights))


def main() -> int:
    args = parse_args()
    if args.check and args.detailed:
        raise SystemExit("--check compares the general diagram only")
    d = build(detailed=bool(args.detailed))
    if args.check:
        fresh = d.xml().replace("\r\n", "\n").encode("utf-8")
        errors = [f for f in d.validate() if f[0] == "ERROR"]
        if errors or not PAGE.is_file() or PAGE.read_bytes() != fresh:
            print(
                f"FAIL docs/architect_components.drawio is stale or invalid {errors}: "
                "run python scripts/diagrams/architect_components.py, export the PNG and commit both"
            )
            return 1
        print("OK docs/architect_components.drawio is up to date")
        return 0
    if args.detailed:
        d.write(args.detailed, "architect_components_detailed", png=args.png)
    else:
        d.write(args.docs_dir, "architect_components", png=args.png)
    print("ok", "arrows", sorted(set(d.numbers)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
