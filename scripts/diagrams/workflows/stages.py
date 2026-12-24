# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Workflow files and stages of the pipeline page: one stage is one job of .github/workflows (or a part of a long job).

Each task names the YAML steps it covers; build.py checks them against the real workflow files. Steps of the local
composite actions (.github/actions/front-checks, setup-iac) are described inside the task of the step that uses them.
"""

from typing import Any


def task(
    t: str, do: str, steps: str | list[str], i: str | None = None, always: bool = False
) -> dict[str, Any]:
    d: dict[str, Any] = {"t": t, "do": do, "steps": steps if isinstance(steps, list) else [steps]}
    if i:
        d["if"] = i
    if always:
        d["always"] = True
    return d


def stage(
    file: str, job: str, name: str, meta: str, summary: str, tasks: list[dict[str, Any]]
) -> dict[str, Any]:
    return dict(file=file, job=job, name=name, meta=meta, summary=summary, tasks=tasks)


GATE = "runs unless the repository variable RUN_CI_ON_GITHUB is 'false' (a manual deploy ignores the switch)"
PY = ["Checkout Repository", "Setup Python"]
DM = "ubuntu-latest, 90 min, GitHub environment dev or prod, concurrency iac-<env> (never cancelled; shared with Destroy DEV), id-token: write"
XM = "ubuntu-latest, 120 min, GitHub environment dev, concurrency iac-dev (shared with Deploy DEV), id-token: write"
SS = "ubuntu-latest; concurrency security-scan-<ref>, a newer pull request run cancels the older"
DEPLOY = "Deploy"
FC = "Front checks"

stages = {
    # ------------------------------------------------------------------ ci.yml
    "ci_gov": stage(
        "ci.yml",
        "governance",
        "Governance and DLP",
        "ubuntu-latest, 15 min; " + GATE,
        "Repository hygiene: no sensitive files tracked, no tracked file that .gitignore would ignore, the architecture document present.",
        [
            task("Check out", "Gets the code.", "Checkout Repository"),
            task(
                "No sensitive files",
                "Fails when git ls-files lists a .env, secrets.yml, .pem or .key file.",
                "Verify No Sensitive Files Staged",
            ),
            task(
                "No ignored file tracked",
                "Fails when a tracked file matches a .gitignore rule (it was added by force).",
                "Verify No Ignored Files Are Tracked",
            ),
            task(
                "Architecture doc present",
                "Fails when docs/architecture.md is missing.",
                "Verify Architecture Documentation",
            ),
        ],
    ),
    "ci_lint": stage(
        "ci.yml",
        "actionlint",
        "Workflows (actionlint)",
        "ubuntu-latest, 15 min; " + GATE,
        "Lints every workflow file; actionlint runs shellcheck on every run: block.",
        [
            task("Check out", "Gets the code.", "Checkout Repository"),
            task(
                "Install and run actionlint",
                "scripts/ci/install_actionlint.sh downloads the pinned release, checks its SHA-256, then actionlint checks every workflow.",
                "actionlint",
            ),
        ],
    ),
    "ci_docs": stage(
        "ci.yml",
        "docs",
        "Docs (diagram builders)",
        "ubuntu-latest, 15 min; " + GATE,
        "Lints scripts/ and checks that every committed diagram is what its builder produces from the current templates and workflows.",
        [
            task(
                "Check out, set up Python", "Gets the code and Python 3.14 with the pip cache.", PY
            ),
            task(
                "Install dependencies",
                "pytest, ruff and PyYAML from scripts/requirements-dev.txt.",
                "Install Dependencies",
            ),
            task("Run ruff", "Lint and format check of scripts/.", "Ruff (lint and format)"),
            task(
                "Builders --check",
                "pytest scripts/tests runs every diagram builder with --check: a stale page or drawio file fails.",
                "Pytest (diagram builders --check)",
            ),
        ],
    ),
    # ------------------------------------------------------------------ aws-ci.yml
    "a_back": stage(
        "aws-ci.yml",
        "python-backend",
        "AWS Python backend",
        "ubuntu-latest, 15 min, PostgreSQL 17 service; " + GATE,
        "Checks the backend package (aws/src/backend/calculator_core) and the service entry points against a throwaway PostgreSQL. No AWS access.",
        [
            task(
                "Check out, set up Python", "Gets the code and Python 3.14 with the pip cache.", PY
            ),
            task(
                "Install dependencies",
                "Installs requirements-dev.txt and the package in editable mode.",
                "Install Dependencies",
            ),
            task("Run ruff", "Lint and format check of aws/src/backend.", "Ruff (lint and format)"),
            task(
                "Run mypy strict",
                "Strict types on the package, then on each services/*/main.py one by one.",
                "Mypy (strict)",
            ),
            task(
                "Check hexagonal layers",
                "lint-imports fails when a layer imports one it must not.",
                "Import Linter (hexagonal layers)",
            ),
            task(
                "Run tests",
                "pytest against PostgreSQL 17; coverage under 85 percent fails.",
                "Pytest (coverage >= 85%, PostgreSQL 17)",
            ),
        ],
    ),
    "a_lam": stage(
        "aws-ci.yml",
        "python-lambdas",
        "AWS Python function",
        "ubuntu-latest, 10 min, matrix folder: scheduler, rotation (fail-fast off); " + GATE,
        "One run per function folder (aws/src/scheduler, aws/src/rotation).",
        [
            task(
                "Check out, set up Python",
                "Gets the code and Python 3.14 with the pip cache of the folder.",
                PY,
            ),
            task(
                "Install dependencies",
                "Installs the requirements-dev.txt of the folder.",
                "Install Dependencies",
            ),
            task("Run ruff", "Lint and format check of the folder.", "Ruff (lint and format)"),
            task("Run mypy strict", "Strict type check of the function.", "Mypy (strict)"),
            task(
                "Run tests", "pytest; coverage under 85 percent fails.", "Pytest (coverage >= 85%)"
            ),
        ],
    ),
    "a_iac": stage(
        "aws-ci.yml",
        "iac",
        "AWS Terraform",
        "ubuntu-latest, 20 min; " + GATE,
        "Offline checks of the Terraform and Terragrunt code in aws/terraform, the second deployment path of dev.",
        [
            task(
                "Check out, set up Python", "Gets the code and Python 3.14 for the pin check.", PY
            ),
            task(
                "Set up IaC tooling",
                "Composite action setup-iac: pinned Terraform, then Terragrunt and TFLint downloaded and checked against SHA-256 values pinned in the action.",
                "Setup IaC Tooling",
            ),
            task(
                "Terraform format", "terraform fmt -check over aws/terraform.", "Terraform Format"
            ),
            task(
                "Terragrunt HCL format",
                "terragrunt hcl fmt --check in environments/.",
                "Terragrunt HCL Format",
            ),
            task(
                "Mandatory tags",
                "root.hcl must declare the five mandatory tags and repo-name must equal the repository name.",
                "Validate mandatory tags in root.hcl",
            ),
            task(
                "S3 remote state", "root.hcl must keep the S3 backend.", "Validate S3 remote state"
            ),
            task(
                "Block source pins",
                "Shared block sources must use a release tag whose commit matches block-pins.txt.",
                "Block source pins",
            ),
            task(
                "Validate components",
                "terraform init -backend=false and validate on a clean copy of each one.",
                "Terraform Validate (every component)",
            ),
            task(
                "Run TFLint",
                "tflint --recursive over aws/terraform/components.",
                "TFLint (every component)",
            ),
        ],
    ),
    "a_cfn": stage(
        "aws-ci.yml",
        "cloudformation",
        "AWS CloudFormation",
        "ubuntu-latest, 20 min; " + GATE,
        "Checks every root template and every nested template, offline. No AWS access.",
        [
            task("Check out, set up Python", "Gets the code and Python 3.14.", PY),
            task(
                "Install pinned tools",
                "Two virtual environments from hash-locked files: cfn-lint with the SAM CLI, and Checkov.",
                "Install Pinned Tools",
            ),
            task(
                "Run cfn-lint",
                "cfn-lint for us-east-2 on root-*.yaml and nested/*.yaml.",
                "cfn-lint",
            ),
            task(
                "Run sam validate",
                "sam validate --lint on every root and nested template (dummy credentials).",
                "SAM Validate (lint)",
            ),
            task(
                "Run Checkov (report only)",
                "Built-in Checkov checks with --soft-fail: informational; only the custom rules scan gates.",
                "Checkov",
            ),
            task(
                "Parameter file tags",
                "Every parameter file must tag repo-name with the repository name.",
                "Parameter files tag repo-name with the repository name",
            ),
        ],
    ),
    "a_ids": stage(
        "aws-ci.yml",
        "identifiers",
        "No identifiers",
        "ubuntu-latest, 5 min; " + GATE,
        "Account ids and ARN values stay out of versioned files.",
        [
            task("Check out", "Gets the code.", "Checkout Repository"),
            task(
                "Scan for identifiers",
                "scripts/ci/no_identifiers.sh: no account id, certificate ARN, Cognito id, role ARN or bucket name as a literal; it runs its own negative test.",
                "No identifiers",
            ),
        ],
    ),
    "a_scr": stage(
        "aws-ci.yml",
        "scripts",
        "AWS deploy scripts",
        "ubuntu-latest, 15 min; " + GATE,
        "The deploy, destroy and check scripts of aws/scripts and the template tests, with fakes instead of AWS.",
        [
            task(
                "Check out, set up Python", "Gets the code and Python 3.14 with the pip cache.", PY
            ),
            task(
                "Install dependencies",
                "Installs aws/scripts/requirements-dev.txt.",
                "Install Dependencies",
            ),
            task("Run ruff", "Lint and format check of aws/scripts.", "Ruff (lint and format)"),
            task("Run mypy strict", "Strict types of every script.", "Mypy (strict)"),
            task(
                "Run tests",
                "Script and template tests (workflow rules, masking, guard, deploy and destroy with fakes); coverage under 85 percent fails.",
                "Pytest (scripts and template tests, coverage >= 85%)",
            ),
        ],
    ),
    # ------------------------------------------------------------------ azure-ci.yml
    "z_ph": stage(
        "azure-ci.yml",
        "placeholder",
        "Azure placeholder",
        "ubuntu-latest, 5 min; " + GATE,
        "Placeholder gate of the Azure port: it only checks that azure/README.md exists.",
        [
            task("Check out", "Gets the code.", "Checkout Repository"),
            task(
                "Azure folder present",
                "Fails when azure/README.md is missing.",
                "Azure folder present",
            ),
        ],
    ),
    # ------------------------------------------------------------------ deploy.yml
    "d_prep": stage(
        "deploy.yml",
        "deploy",
        "Deploy: checks, builds",
        DM,
        "Everything before AWS credentials exist: selector, branch and mode checks, tools, and the offline builds of the templates and the seven images.",
        [
            task(
                "Reject other IaC selector",
                "First step: IAC_TOOL must be unset or cloudformation, or terraform for dev; DATA_STORE unset or postgres, or dynamodb for dev with either tool. Otherwise the job fails before the checkout.",
                "Reject an unsupported IaC selector",
            ),
            task("Check out", "Gets the code of the run.", "Checkout Repository"),
            task(
                "Branch and mode",
                "dev only from develop, prod only from main; mode deploy, or review-only and evidence for dev only.",
                "Validate the branch and the mode",
            ),
            task(
                "Python and script deps",
                "Python 3.14 and a virtual environment with the hash-locked runtime pins (boto3, PyYAML).",
                ["Setup Python", "Install script dependencies"],
            ),
            task(
                "SAM CLI",
                "SAM CLI in its own hash-locked virtual environment; only sam goes on PATH.",
                "Setup SAM CLI",
            ),
            task(
                "QEMU and Buildx",
                "arm64 emulation and Docker Buildx for the image builds.",
                ["Set up QEMU", "Set up Docker Buildx"],
            ),
            task(
                "Build templates (sam build)",
                "aws/scripts/cfn_build.py: checks the stack registry against the files, then sam build of every root stack.",
                "Build functions and templates",
            ),
            task(
                "Build seven images",
                "aws/scripts/images.py build: six service images tagged with the commit SHA and the migration image tagged migrate-<content hash>, linux/arm64, local only.",
                "Build images",
            ),
            task(
                "Terraform tools and zips",
                "Only with IAC_TOOL=terraform: pinned Terraform and Terragrunt, reproducible zips of the two helper functions and the migration image tag.",
                ["Setup Terraform and Terragrunt", "Package the helper functions"],
            ),
        ],
    ),
    "d_front": stage(
        "deploy.yml",
        "deploy",
        "Deploy: front checks",
        DM,
        "Composite action front-checks: branch, configuration names, OIDC credentials, account check and the read-only checks of aws/scripts/front_checks.py.",
        [
            task(
                "Branch for the environment",
                "develop for dev, main for prod, again inside the action.",
                FC,
            ),
            task(
                "Configuration present",
                "AWS_REGION is us-east-2; secrets ROLE_ARN, AWS_ACCOUNT_ID and SUPPORT_EMAIL are set. Only names are printed.",
                FC,
            ),
            task(
                "Assume role with OIDC",
                "configure-aws-credentials assumes ROLE_ARN for one hour.",
                FC,
            ),
            task(
                "Verify the account",
                "The caller account must equal the secret AWS_ACCOUNT_ID (masked).",
                FC,
            ),
            task(
                "Read-only front checks",
                "Permissions boundary exists, certificate ISSUED, Cognito values present, SAM artifacts bucket in this account, mustNotExist names free, the history table belongs to the tool that deploys, dev: not within 100 minutes before the NAT off time; prod: FinOps budget record, nested policy rehearsal and, after 2027-03-31, a web ACL.",
                FC,
            ),
        ],
    ),
    "d_run": stage(
        "deploy.yml",
        "deploy",
        "Deploy: roots, smoke test",
        DM,
        "aws/scripts/cfn_deploy.py deploy, then the smoke test and, in dev, the rehearsal of the prod nested stack policies. Nothing prints an identifier.",
        [
            task(
                "Roots before the images",
                "History (dev) and foundation roots: package, one change set each with its nested stacks, checks of the nested templates and the change set guard, then execution; an empty change set is skipped. With postgres, the postgres root follows the image push. With IAC_TOOL=terraform (dev): plan, check and apply of the saved plan, one unit at a time (the database, rotation and cache units only with DATA_STORE=postgres); a delete, a replacement or a forget stops the run, and review-only plans every unit and applies nothing.",
                [DEPLOY, "Terraform: units of the data store", "Terraform foundation units"],
            ),
            task(
                "Lock default security group",
                "Removes every rule of the VPC default security group and tags it (CloudFormation cannot manage it).",
                DEPLOY,
            ),
            task(
                "NAT on",
                "Invokes the scheduler function with action on and waits until every private subnet routes to an available NAT gateway. With terraform, the credentials are renewed and, with postgres, the application secret first gets its value when it has none.",
                [
                    DEPLOY,
                    "Terraform: renew the credentials",
                    "First value of the application secret",
                    "NAT on, image push and migration",
                ],
            ),
            task(
                "Push images",
                "Logs in to ECR with --password-stdin and pushes every image whose tag is not there yet (immutable repositories).",
                DEPLOY,
            ),
            task(
                "Run the migration",
                "Only with postgres: runs the migrate task and waits; prints only the exit code and the stop reason; a non-zero exit stops the deploy. With terraform, followed by the rotation schedule of the application secret.",
                [DEPLOY, "Terraform: rotation schedule after the migration"],
            ),
            task(
                "App change set and proof",
                "With renewed credentials: app root change set with the masked outputs of the other roots as typed parameters, guard, execute, then in dev the wake-up of services stopped at night. With terraform: the units edge, services, ingestion and alarms, with the same plan check. In dev, both tools then prove the deployment: the services are stable on the new task definitions and one uploaded row is ingested by the new revision.",
                [
                    DEPLOY,
                    "CloudFormation: renew the credentials",
                    "CloudFormation: app",
                    "Terraform app units",
                    "Proof of the deployment",
                ],
            ),
            task(
                "prod: protect the stacks",
                "Termination protection and the stack policies of every root and of the listed nested stacks, each read back.",
                [DEPLOY, "CloudFormation: app"],
            ),
            task(
                "Smoke test",
                "aws/scripts/smoke_test.py through the load balancer: POST without a token must get 401, the preflight 200 or 204 with the allowed origin, up to 10 tries.",
                "Smoke test",
                "mode is deploy",
            ),
            task(
                "dev: rehearse policies",
                "cfn_deploy.py check-nested-policy: sets the prod policies on the dev nested stacks, reads them back and restores allow-all.",
                "Rehearse nested stack policies (cfn_deploy.py check-nested-policy --env dev)",
                "environment is dev and mode is deploy",
            ),
        ],
    ),
    # ------------------------------------------------------------------ destroy-dev.yml
    "x_req": stage(
        "destroy-dev.yml",
        "destroy",
        "Destroy: request checks",
        XM,
        "The request is checked before any AWS call, then the same front checks as a deploy (without the bucket check).",
        [
            task(
                "Reject other IaC selector",
                "IAC_TOOL must be unset, cloudformation or terraform.",
                "Reject an unsupported IaC selector",
            ),
            task("Check out", "Gets the code.", "Checkout Repository"),
            task(
                "Validate the request",
                "Only from develop; mode plan or destroy; destroy needs the repository name typed in confirm. Scope unused-store needs DATA_STORE=dynamodb (either tool) and, to destroy, auth_check_passed.",
                "Validate the request",
            ),
            task(
                "Python and script deps",
                "Python 3.14 and the hash-locked runtime pins; with terraform, the pinned Terraform and Terragrunt.",
                ["Setup Python", "Install script dependencies", "Setup Terraform and Terragrunt"],
            ),
            task(
                "Front checks",
                "Composite action: branch, configuration names, OIDC for one hour, account check and the read-only checks of front_checks.py.",
                FC,
            ),
        ],
    ),
    "x_run": stage(
        "destroy-dev.yml",
        "destroy",
        "Destroy: plan or destroy",
        XM,
        "aws/scripts/cfn_destroy.py --env dev --mode plan|destroy, then the read-only leftover check after a destroy.",
        [
            task(
                "Check the shared weight",
                "Read-only: refuses while the shared weighted record gives the ecs backend a weight above 0 in dev; no record is fine.",
                "Plan or destroy",
            ),
            task(
                "Plan: print and stop",
                "Mode plan lists what destroy would do and touches nothing.",
                "Plan or destroy",
                "mode is plan",
            ),
            task(
                "NAT off",
                "Invokes the scheduler function with action off; waits until the gateway is deleted and its Elastic IP released.",
                "Plan or destroy",
                "mode is destroy",
            ),
            task(
                "Empty the bucket",
                "Deletes every object version and delete marker of the ingestion bucket.",
                "Plan or destroy",
                "mode is destroy",
            ),
            task(
                "Delete app and postgres roots",
                "Deletes the app root stack, then the postgres root if it exists, and waits. Scope unused-store (dynamodb) removes only the postgres root, after checking that nothing uses it, and deregisters the migration task definitions.",
                "Plan or destroy",
                "mode is destroy",
            ),
            task(
                "Delete the foundation root",
                "With renewed credentials; refused while the app or the postgres root exists; GuardDuty endpoints or groups that block the VPC are reported; then the foundation root is deleted (repositories empty on delete in dev). The history root is kept.",
                [
                    "Plan or destroy",
                    "CloudFormation: renew the credentials for the foundation",
                    "CloudFormation: destroy the foundation",
                ],
                "mode is destroy",
            ),
            task(
                "Free the secret names",
                "Dev secrets left pending deletion are deleted without recovery so the next window can reuse the names.",
                "Plan or destroy",
                "mode is destroy",
            ),
            task(
                "Terraform path",
                "Only with IAC_TOOL=terraform, instead of the tasks above: NAT off, destroy plans that may only delete, units in reverse order in two halves with renewed credentials, task definitions deregistered, pending secrets freed; the history table and its key are kept. Scope unused-store removes only the PostgreSQL units, after checking that nothing uses them. Mode plan only lists.",
                [
                    "Terraform: placeholder inputs of the destroy plans",
                    "Terraform: read the outputs for the NAT switch",
                    "Terraform: front check and NAT off",
                    "Terraform: check that nothing uses PostgreSQL",
                    "Terraform: renew the credentials for the first units",
                    "Terraform: plan or destroy the first units",
                    "Terraform: renew the credentials for the last units",
                    "Terraform: plan or destroy the last units",
                    "Terraform: renew the credentials for the final steps",
                    "Terraform: deregister task definitions and delete pending secrets",
                ],
                "IAC_TOOL is terraform",
            ),
            task(
                "Nothing left behind",
                "post_destroy_check.py: NAT gateways, Elastic IPs and every resource tagged with the repository name, up to 4 passes 60 s apart; the history table and its key are labelled as kept; exit 1 when something is left.",
                "Verify nothing is left behind",
                "mode is destroy and scope is environment",
            ),
        ],
    ),
    # ------------------------------------------------------------------ security-scan.yml
    "s_drift": stage(
        "security-scan.yml",
        "drift",
        "Template drift",
        SS + ", 10 min",
        "This workflow file is generated from the template of the private rules repository; the job checks that it was not edited by hand.",
        [
            task(
                "Rules token available",
                "Without CHECKOV_RULES_READ_TOKEN: a pull request (Dependabot or fork) gets a warning and the next steps are skipped; any other event fails.",
                "Check that the rules token is available",
            ),
            task(
                "Check out both repositories",
                "This repository and the rules repository at the pinned RULES_COMMIT, without persisted credentials.",
                ["Check out the repository", "Check out the rules at the pinned commit"],
                "the token is available",
            ),
            task(
                "Python and generator deps",
                "Python 3.14 and the hash-locked generator requirements of the rules repository.",
                ["Set up Python", "Install the generator dependencies"],
                "the token is available",
            ),
            task(
                "Compare with the template",
                "security_scan generate --check: fails when this copy differs from the template output.",
                "Compare this copy with the template output",
                "the token is available",
            ),
        ],
    ),
    "s_audit": stage(
        "security-scan.yml",
        "pip-audit",
        "pip-audit",
        SS + ", 30 min",
        "Audits every Python dependency manifest of the repository for known vulnerabilities.",
        [
            task("Check out", "Gets the code.", "Check out the repository"),
            task(
                "Python and scan tools",
                "Python 3.14 and the hash-locked scan tools of .github/security-scan.",
                ["Set up Python", "Install the scan tools"],
            ),
            task(
                "Audit every manifest",
                "security_scan pip-audit over every manifest.",
                "Audit every dependency manifest",
            ),
            task(
                "Note: Snyk skipped",
                "A notice in the summary while SKIP_SNYK is not 'false'.",
                "Report that Snyk is skipped",
                "SKIP_SNYK is not 'false'",
            ),
        ],
    ),
    "s_snyk": stage(
        "security-scan.yml",
        "snyk",
        "Snyk Open Source",
        SS + ", 45 min; needs pip-audit; only when SKIP_SNYK is 'false'",
        "Opt-in Snyk test of every manifest, after a green pip-audit.",
        [
            task(
                "Check out with history",
                "Gets the code with full history.",
                "Check out the repository",
            ),
            task(
                "Python and scan tools",
                "Python 3.14 and the hash-locked scan tools.",
                ["Set up Python", "Install the scan tools"],
            ),
            task(
                "Test every manifest",
                "security_scan snyk with SNYK_TOKEN and the repository visibility.",
                "Test every dependency manifest",
            ),
        ],
    ),
    "s_leaks": stage(
        "security-scan.yml",
        "gitleaks",
        "gitleaks",
        SS + ", 20 min",
        "Scans the commits of the event for secrets.",
        [
            task(
                "Check out with history",
                "Gets the code with full history.",
                "Check out the repository with its full history",
            ),
            task(
                "Python and scan tools",
                "Python 3.14 and the hash-locked scan tools.",
                ["Set up Python", "Install the scan tools"],
            ),
            task(
                "Scan the commits",
                "security_scan gitleaks over the pull request range or the pushed range.",
                "Scan the commits of this event",
            ),
        ],
    ),
    "s_dep": stage(
        "security-scan.yml",
        "dependabot-coverage",
        "Dependabot coverage",
        SS + ", 10 min",
        "Checks that the Dependabot configuration covers every dependency manifest.",
        [
            task("Check out", "Gets the code.", "Check out the repository"),
            task(
                "Python and scan tools",
                "Python 3.14 and the hash-locked scan tools.",
                ["Set up Python", "Install the scan tools"],
            ),
            task(
                "Check Dependabot config",
                "security_scan dependabot-check.",
                "Check the Dependabot configuration",
            ),
        ],
    ),
    # ------------------------------------------------------------------ custom-rules-scan.yml
    "r_scan": stage(
        "custom-rules-scan.yml",
        "custom-rules-scan",
        "Custom rules scan",
        "ubuntu-latest, 15 min; skipped when RUN_CI_ON_GITHUB is 'false' and on pull requests from Dependabot or a fork",
        "Runs the organization custom Checkov rules of the private rules repository (pinned commit, v1.2.1) on the aws/ folder, with the controls of the target environment.",
        [
            task(
                "Check out this repository", "Gets the code into app/.", "Check out this repository"
            ),
            task(
                "Check out the rules",
                "Clones the private rules repository at the pinned commit with CHECKOV_RULES_READ_TOKEN; a missing or invalid token fails here.",
                "Check out the rules",
            ),
            task(
                "Set up Python",
                "Python 3.14 with the pip cache of the rules requirements.",
                "Set up Python",
            ),
            task(
                "Install Checkov",
                "pip install of the requirements of the rules repository.",
                "Install Checkov",
            ),
            task(
                "Resolve the environment",
                "custom_scan resolve-env: a pull request uses its target branch, a push the pushed branch; develop = dev, main = prod.",
                "Resolve the environment",
            ),
            task(
                "Scan and give the verdict",
                "custom_scan scan on aws/ with the controls of that environment and the central exceptions file; any failure without a valid exception fails the job. What each control checks lives in the rules repository and is not read by this page.",
                "Scan with the custom rules",
            ),
        ],
    ),
}

files = {
    "ci.yml": {
        "role": "Top-level CI: governance, actionlint and the docs check, and it calls the AWS and Azure quality gates. It never touches AWS.",
        "triggers": [
            "pull request to develop or main",
            "called by deploy-dev.yml and deploy-prod.yml",
        ],
    },
    "aws-ci.yml": {
        "role": "AWS quality gate (reusable): backend, the two functions, the Terraform reference, CloudFormation, identifiers and the deploy scripts. Offline.",
        "triggers": ["called by ci.yml"],
    },
    "azure-ci.yml": {
        "role": "Azure placeholder gate (reusable): only checks that the azure folder exists.",
        "triggers": ["called by ci.yml"],
    },
    "deploy-dev.yml": {
        "role": "Entry point of dev: runs CI, then the deployment with environment dev. Both jobs run on a manual run, or on a push when RUN_CI_ON_GITHUB is not 'false' and DEPLOY_ON_PUSH is 'true'.",
        "triggers": [
            "push to develop (nothing runs unless DEPLOY_ON_PUSH is 'true')",
            "manual, input mode: deploy, review-only or evidence",
        ],
    },
    "deploy-prod.yml": {
        "role": "Entry point of prod: runs CI, then the deployment with environment prod (mode deploy). Same gate as Deploy DEV.",
        "triggers": [
            "push to main (nothing runs unless DEPLOY_ON_PUSH is 'true')",
            "manual (no inputs)",
        ],
    },
    "deploy.yml": {
        "role": "The reusable deployment of one environment (one job): offline builds, front checks, foundation root, migration, app root and smoke test.",
        "triggers": ["called by deploy-dev.yml and deploy-prod.yml after CI"],
    },
    "destroy-dev.yml": {
        "role": "Manual teardown of dev: plan by default, typed confirmation to destroy. prod has no destroy workflow.",
        "triggers": ["manual (inputs mode, confirm), from develop only"],
    },
    "security-scan.yml": {
        "role": "Generated from the template of the rules repository: template drift, pip-audit, Snyk (opt-in), gitleaks and Dependabot coverage.",
        "triggers": [
            "pull request to develop or main",
            "push to develop or main",
            "weekly, Monday 06:00 UTC",
            "manual",
        ],
    },
    "custom-rules-scan.yml": {
        "role": "Organization custom Checkov rules on aws/, with the controls of the target environment. Separate from the deploys: nothing waits for it.",
        "triggers": ["pull request to develop or main", "push to develop or main"],
    },
}
