# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Workflow files and stages of the pipeline page: one stage is one job of .github/workflows (or a part of a long job).

Each task names the YAML steps it covers; build.py checks them against the real workflow files.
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


CI = "concurrency ci-<workflow>-<ref>, a newer run cancels the older"
TF = "IAC_TOOL is terraform (or unset)"
CF = "IAC_TOOL is cloudformation"
HAS = "the folder has tests (hashFiles)"
DM = "ubuntu-latest, 90 min, environment dev|prod, concurrency deploy-<env> (never cancelled; shared with Destroy DEV); runs only on a manual run or when DEPLOY_ON_PUSH is 'true'"
XM = "ubuntu-latest, 120 min, environment dev, concurrency deploy-dev (shared with Deploy DEV)"
OTF = "owner is terraform"
OCF = "owner is cloudformation"
DST = "mode is destroy and owner is not none"

stages = {
    # ------------------------------------------------------------------ ci.yml
    "ci_core": stage(
        "ci.yml",
        "python-core",
        "Python core",
        "ubuntu-latest, 15 min, PostgreSQL 17 service; " + CI,
        "Checks the backend package (src/backend/calculator_core) and the service entry points against a real throwaway PostgreSQL. No AWS access.",
        [
            task(
                "Check out, set up Python",
                "Gets the code and Python 3.14 with the pip cache.",
                ["Checkout Repository", "Setup Python"],
            ),
            task(
                "Install dependencies",
                "Installs requirements-dev.txt and the package in editable mode.",
                "Install Dependencies",
            ),
            task(
                "Run ruff",
                "Lint and format check of the whole src/backend folder.",
                "Ruff (lint and format)",
            ),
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
    "ci_lambdas": stage(
        "ci.yml",
        "python-lambdas",
        "Python function",
        "ubuntu-latest, 10 min, matrix folder: scheduler, rotation (fail-fast off); " + CI,
        "One run per function folder (src/scheduler, src/rotation). Every step after the checkout runs only when the folder has tests.",
        [
            task("Check out", "Gets the code.", "Checkout Repository"),
            task(
                "Set up Python",
                "Python 3.14 with the pip cache of the folder.",
                "Setup Python",
                HAS,
            ),
            task(
                "Install dependencies",
                "Installs the requirements-dev.txt of the folder.",
                "Install Dependencies",
                HAS,
            ),
            task("Run ruff", "Lint and format check of the folder.", "Ruff (lint and format)", HAS),
            task("Run mypy strict", "Strict type check of the function.", "Mypy (strict)", HAS),
            task(
                "Run tests",
                "pytest; coverage under 85 percent fails.",
                "Pytest (coverage >= 85%)",
                HAS,
            ),
        ],
    ),
    "ci_cfn": stage(
        "ci.yml",
        "iac-cloudformation",
        "IaC CloudFormation",
        "ubuntu-latest, 15 min; " + CI,
        "Checks the CloudFormation and SAM templates, the parameter files and the deployment scripts, whatever IAC_TOOL is. No AWS access.",
        [
            task(
                "Check out, set up Python",
                "Gets the code and Python 3.14.",
                ["Checkout Repository", "Setup Python"],
            ),
            task(
                "Install cfn-lint, SAM CLI",
                "Installs the pinned cfn-lint 1.48.1 and SAM CLI 1.158.0.",
                "Install cfn-lint and SAM CLI (pinned)",
            ),
            task(
                "Run cfn-lint",
                "Checks every templates/*.yaml against the us-east-2 resource rules.",
                "cfn-lint (every template)",
            ),
            task(
                "Run sam validate",
                "sam validate --lint on every SAM template listed in templates/stacks.json (scheduler, rotation).",
                "SAM validate (lint)",
            ),
            task(
                "Compare parameter files",
                "parameters/dev.json and prod.json must have the same Parameters keys and the same Tags keys.",
                "Parameter files have the same keys",
            ),
            task(
                "Lint and test the scripts",
                "Installs scripts/requirements-dev.txt, runs ruff on scripts/ and pytest in scripts/tests: change set guard, parameters, owner guard and every diagram builder with --check.",
                "Owner guard and change set guard tests",
            ),
        ],
    ),
    "ci_tf": stage(
        "ci.yml",
        "iac",
        "IaC Terraform",
        "ubuntu-latest, 20 min; " + CI,
        "Checks the Terraform modules and the Terragrunt units. No AWS access: init runs without a backend. Checkov is commented out.",
        [
            task("Check out", "Gets the code.", "Checkout Repository"),
            task("Set up Terraform", "Terraform 1.16.2 without the wrapper.", "Setup Terraform"),
            task(
                "Install Terragrunt, tflint",
                "Terragrunt 1.1.5 and tflint 0.64.0, both checked by SHA-256.",
                ["Install Terragrunt (checksum verified)", "Install tflint (pinned checksum)"],
            ),
            task(
                "Check formatting",
                "terraform fmt -check on the whole tree, then terragrunt hcl fmt --check on environments/.",
                ["Terraform Format", "Terragrunt HCL Format"],
            ),
            task(
                "Validate each module",
                "init -backend=false and validate in every modules/* folder.",
                "Terraform Init and Validate (each module)",
            ),
            task("Run tflint", "tflint on every module.", "Tflint"),
        ],
    ),
    # ------------------------------------------------------------------ deploy.yml (one job, four parts)
    "d_guard": stage(
        "deploy.yml",
        "deploy",
        "Checks and guards",
        DM,
        "Everything that must hold before a change: the IaC switch, the branch, the configuration, the AWS account and the owner of the environment.",
        [
            task("Check out", "Gets the code of the commit being deployed.", "Checkout Repository"),
            task(
                "Validate IAC_TOOL",
                "Accepts only terraform or cloudformation; unset means terraform.",
                "Validate IAC_TOOL",
            ),
            task(
                "Validate the branch",
                "dev only from develop, prod only from main; any other pair stops before AWS.",
                "Validate branch for the environment",
            ),
            task(
                "Validate configuration",
                "Secrets ROLE_ARN, AWS_ACCOUNT_ID, SUPPORT_EMAIL; variables AWS_REGION and the Cognito ids (WAF_ACL_ARN in prod); env.hcl region; every Terragrunt unit file.",
                "Validate environment configuration",
            ),
            task(
                "Assume the OIDC role",
                "Short-lived credentials of the ROLE_ARN role; no stored keys.",
                "Configure AWS Credentials",
            ),
            task(
                "Verify the AWS account",
                "The caller account must equal AWS_ACCOUNT_ID; the number is masked in the log.",
                "Verify target AWS account",
            ),
            task(
                "Owner guard",
                "iac_owner_guard.py check: free or owned by IAC_TOOL passes; the other tool exits 2, both 3, unreadable 4.",
                "Owner guard (one IaC tool per environment)",
            ),
            task(
                "Install Terraform tools",
                "Terraform 1.16.2 and Terragrunt 1.1.5 (SHA-256 checked).",
                ["Setup Terraform", "Install Terragrunt (checksum verified)"],
                TF,
            ),
            task(
                "Install SAM CLI",
                "Python 3.14 and the pinned SAM CLI for sam build and package.",
                ["Setup Python (CloudFormation path)", "Install SAM CLI (CloudFormation path)"],
                CF,
            ),
        ],
    ),
    "d_phase1": stage(
        "deploy.yml",
        "deploy",
        "Phase 1 and NAT on",
        DM,
        "Foundation, data and cluster: security, network, scheduler, registry, storage, database, rotation, cluster. Then the NAT gateway is turned on.",
        [
            task(
                "Set the image tag",
                "IMAGE_TAG is the commit SHA for every image and task definition.",
                "Set image tag",
            ),
            task(
                "Phase 1 with Terragrunt",
                "terragrunt run --all apply on the eight units, ordered by their dependencies.",
                "Phase 1 apply (foundation, data and cluster)",
                TF,
            ),
            task(
                "Phase 1 stacks",
                "cfn_deploy.py deploy --phase 1: per stack a change set, the change set guard, execute and wait; prod stacks get termination protection.",
                "Phase 1 deploy (CloudFormation)",
                CF,
            ),
            task(
                "NAT on (Terraform)",
                "Invokes the scheduler function with action on and fails on a function error.",
                "Ensure egress (NAT on)",
                TF,
            ),
            task(
                "NAT on (CloudFormation)",
                "Same invocation; the function name comes from the scheduler stack output.",
                "Ensure egress (NAT on, CloudFormation)",
                CF,
            ),
        ],
    ),
    "d_image": stage(
        "deploy.yml",
        "deploy",
        "Images and migration",
        DM,
        "Seven arm64 images from src/backend pushed to ECR, then the one-off Fargate task that migrates the database.",
        [
            task(
                "Set up QEMU and Buildx",
                "arm64 emulation and the buildx builder.",
                ["Set up QEMU", "Set up Docker Buildx"],
            ),
            task(
                "Build, push (Terraform)",
                "Repository URLs from the registry unit; a tag that already exists is not pushed again.",
                "Build and push images",
                TF,
            ),
            task(
                "Build, push (CloudFormation)",
                "Same build; repository URLs from the registry stack outputs.",
                "Build and push images (CloudFormation)",
                CF,
            ),
            task(
                "Migration task (Terraform)",
                "run-task of the migrate family, wait until stopped; exit code not 0 fails (20 min).",
                "Run the migration task",
                TF,
            ),
            task(
                "Migration (CloudFormation)",
                "Same task run; cluster, subnets and job security group from the stack outputs.",
                "Run the migration task (CloudFormation)",
                CF,
            ),
        ],
    ),
    "d_phase2": stage(
        "deploy.yml",
        "deploy",
        "Phase 2 and smoke test",
        DM,
        "Edge, services, ingestion and alarms (CloudFormation also deploys the cache stack), then a smoke test straight to the load balancer.",
        [
            task(
                "Phase 2 with Terragrunt",
                "terragrunt run --all apply on edge, services, ingestion and alarms. There is no cache unit.",
                "Phase 2 apply (edge, services, ingestion, alarms)",
                TF,
            ),
            task(
                "Phase 2 stacks",
                "cfn_deploy.py deploy --phase 2: edge, cache, services, ingestion, alarms, with the change set guard.",
                "Phase 2 deploy (CloudFormation)",
                CF,
            ),
            task(
                "Smoke test",
                "POST without a token must give 401 and the preflight 204 or 200 with the allowed origin; 10 tries, 15 s apart.",
                "Smoke test (through the load balancer)",
            ),
        ],
    ),
    # ------------------------------------------------------------------ destroy-dev.yml (one job, two parts)
    "x_req": stage(
        "destroy-dev.yml",
        "destroy",
        "Request and owner",
        XM,
        "Checks the request, reaches the dev account and finds which IaC tool owns dev. IAC_TOOL is only printed, it never decides.",
        [
            task("Check out", "Gets the code of develop.", "Checkout Repository"),
            task(
                "Validate the request",
                "Only from develop; mode destroy needs the repository name typed in confirm.",
                "Validate the request",
            ),
            task(
                "Validate configuration",
                "AWS_REGION, ROLE_ARN and AWS_ACCOUNT_ID set; region equal to env.hcl.",
                "Validate environment configuration",
            ),
            task(
                "Assume the OIDC role",
                "Short-lived credentials of the dev role.",
                "Configure AWS Credentials",
            ),
            task(
                "Verify the AWS account",
                "The caller account must equal AWS_ACCOUNT_ID.",
                "Verify target AWS account",
            ),
            task(
                "Detect the owner",
                "iac_owner_guard.py detect writes owner=terraform, cloudformation, none or both; both or unreadable fails.",
                "Detect the deployed owner",
            ),
            task(
                "Owner and IAC_TOOL",
                "Prints both; a notice when they differ, a warning when IAC_TOOL is not valid.",
                "Owner and IAC_TOOL",
            ),
            task(
                "Nothing is deployed",
                "owner none: a line in the summary; every later step is skipped.",
                "Nothing is deployed",
                "owner is none",
            ),
        ],
    ),
    "x_run": stage(
        "destroy-dev.yml",
        "destroy",
        "Plan, destroy, verify",
        XM,
        "Plans (default) or destroys dev with the tool that owns it, then checks that nothing of this repository is left.",
        [
            task(
                "Install Terraform tools",
                "Terraform 1.16.2 and Terragrunt 1.1.5 (SHA-256 checked).",
                ["Setup Terraform", "Install Terragrunt (checksum verified)"],
                OTF,
            ),
            task(
                "Plan the destruction",
                "terragrunt run --all plan -destroy on every unit of environments/dev.",
                "Plan the destruction",
                OTF,
            ),
            task(
                "Summary of the plan",
                "Plan lines per unit and up to 150 resources to the job summary.",
                "Summary of what would be destroyed",
                OTF,
            ),
            task(
                "Terragrunt destroy",
                "run --all destroy -auto-approve, units in reverse dependency order.",
                "Destroy",
                "mode is destroy and " + OTF,
            ),
            task(
                "CloudFormation plan or destroy",
                "cfn_deploy.py destroy: lists the stacks in reverse order; in mode destroy NAT off, empty the buckets, delete each stack and wait.",
                "Plan or destroy (CloudFormation)",
                OCF,
            ),
            task(
                "Closing notice",
                "Next step for the owner: shared-resources drops the weighted record; set API_WEIGHT_ECS to 0.",
                "Closing notice for the owner",
                DST,
            ),
            task(
                "Verify nothing is left",
                "post_destroy_check.py: tagged resources plus untagged kinds, 4 passes 60 s apart; any leftover fails.",
                "Verify nothing is left behind",
                DST,
            ),
        ],
    ),
    # ------------------------------------------------------------------ custom-rules-scan.yml
    "r_scan": stage(
        "custom-rules-scan.yml",
        "custom-rules-scan",
        "Custom rules scan",
        "ubuntu-latest, 15 min; runs the rules tool of nubesegura-checkov-custom-rules at v1.2.1 (pinned by commit)",
        "Scans the repository root (templates/, modules/, environments/) with only the organization custom Checkov controls of the target environment and blocks on a failure without a valid exception. No AWS access; no deploy workflow waits for it.",
        [
            task(
                "Check out this repository",
                "Gets this repository into app/, without keeping the credentials.",
                "Check out this repository",
            ),
            task(
                "Check out rules (read token)",
                "Clones the private rules repository at the pinned commit of v1.2.1 with the secret CHECKOV_RULES_READ_TOKEN; a missing or invalid token fails here.",
                "Check out the rules",
            ),
            task(
                "Set up Python 3.12",
                "Python 3.12 with the pip cache of the rules requirements.",
                "Set up Python",
            ),
            task(
                "Install Checkov 3.4.12",
                "pip install of the requirements of the rules repository (Checkov 3.4.12).",
                "Install Checkov",
            ),
            task(
                "Resolve the environment",
                "custom_scan resolve-env: on a pull request the target branch decides, on a push the pushed branch. develop = dev, main = prod. Another branch would use dev with a notice, but these triggers only start on develop and main.",
                "Resolve the environment",
            ),
            task(
                "Scan with env controls only",
                "custom_scan scan runs Checkov on the repository root (SCAN_DIRECTORY .) with only the custom controls of the environment (dev: SC-AWS-S3-001, 003; prod: 001 to 004); built-in checks do not run. CloudFormation: 001 and 002 match the two buckets of templates/storage.yaml; Terraform: 001 to 004 match the two buckets of modules/storage. Resources inside the Fn::ForEach loops of the templates are not evaluated (no bucket is in a loop). A file Checkov cannot parse stops the scan with an error.",
                "Scan with the custom rules",
            ),
            task(
                "Match central exceptions",
                "A FAILED result, or a REJECTED-SKIP (an inline Checkov skip is not accepted), becomes EXCEPTED only with a valid entry in exceptions.yaml of the rules repository at the pinned commit; an expired entry blocks again.",
                "Scan with the custom rules",
            ),
            task(
                "Write summary, give verdict",
                "Job summary with the rules version, branch, environment and PASSED / FAILED / EXCEPTED / REJECTED-SKIP counts; any FAILED or REJECTED-SKIP left fails the job. No applicable control or no matching resource is green.",
                "Scan with the custom rules",
            ),
        ],
    ),
}

files = {
    "ci.yml": {
        "role": "Quality gates: backend, the two functions, the CloudFormation templates and the Terraform modules. It never touches AWS.",
        "triggers": [
            "every pull request",
            "push to any branch or tag (no paths filter)",
            "called by deploy-dev.yml and deploy-prod.yml",
        ],
    },
    "deploy-dev.yml": {
        "role": "Entry point of dev: runs CI, then the deployment with environment dev. Gate on the deploy job: if github.event_name == 'workflow_dispatch' || vars.DEPLOY_ON_PUSH == 'true'.",
        "triggers": [
            "push to develop (CI only, unless the repository variable DEPLOY_ON_PUSH is 'true')",
            "manual (no inputs): always deploys after CI",
        ],
    },
    "deploy-prod.yml": {
        "role": "Entry point of prod: runs CI, then the deployment with environment prod (approval in the GitHub environment, if configured). Same gate on the deploy job as Deploy DEV.",
        "triggers": [
            "push to main (CI only, unless the repository variable DEPLOY_ON_PUSH is 'true')",
            "manual (no inputs): always deploys after CI",
        ],
    },
    "deploy.yml": {
        "role": "The reusable deployment for dev and prod (one job). IAC_TOOL picks Terraform or CloudFormation.",
        "triggers": ["called by deploy-dev.yml and deploy-prod.yml after CI"],
    },
    "destroy-dev.yml": {
        "role": "Manual teardown of dev: plan by default, typed confirmation to destroy, with the tool that owns dev. prod has no destroy workflow.",
        "triggers": ["manual (inputs mode, confirm), from develop only"],
    },
    "custom-rules-scan.yml": {
        "role": "Organization custom Checkov rules on the repository root (templates/, modules/, environments/): runs the rules tool of the rules repository at v1.2.1. Separate from the deploys: nothing waits for it; it blocks a merge only if it is a required status check.",
        "triggers": ["pull request to develop or main", "push to develop or main"],
    },
}
