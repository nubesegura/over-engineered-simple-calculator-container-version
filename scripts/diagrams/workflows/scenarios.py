# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Scenarios of the pipeline page: which stages run, in which order and how each one ends, per trigger."""

from typing import Any

from stages import files, stages

sc: list[dict[str, Any]] = []

# CI instance id -> (stage, lane, matrix run, shown name)
CI_JOBS = (
    ("core", "ci_core", 0, None, None),
    ("sched", "ci_lambdas", 1, "scheduler", "Python scheduler"),
    ("rot", "ci_lambdas", 2, "rotation", "Python rotation"),
    ("cfn", "ci_cfn", 3, None, None),
    ("tf", "ci_tf", 4, None, None),
)
CI_IDS = tuple(c[0] for c in CI_JOBS)
CANCEL_NAME = {
    "core": "Python core (cancelled)",
    "sched": "Scheduler (cancelled)",
    "rot": "Rotation (cancelled)",
    "cfn": "IaC CFN (cancelled)",
    "tf": "IaC Terraform (cancelled)",
}
CANCEL_SKIP = {"core": [3, 4, 5], "sched": [5], "rot": [5], "cfn": [3, 4, 5], "tf": [4, 5]}


def ci(
    via: str,
    fail: str | None = None,
    at: int | None = None,
    note: str | None = None,
    cancel: bool = False,
    notests: bool = False,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, s, lane, run, name in CI_JOBS:
        d: dict[str, Any] = {"id": i, "stage": s, "lane": lane, "via": via}
        if run:
            d["run"] = run
            d["name"] = name
        if cancel:
            d.update(
                outcome="canceled",
                skip=CANCEL_SKIP[i],
                note="Cancelled: a newer run of the same workflow and ref replaced this one.",
            )
            d["name"] = CANCEL_NAME[i]
        if i == fail:
            d.update(outcome="failed", failAt=at, note=note)
        if notests and i == "rot":
            d.update(
                skip=[1, 2, 3, 4, 5],
                note="No test file under src/rotation/tests: every step after the checkout is skipped and the job is green.",
            )
        out.append(d)
    return out


def dep(
    via: str,
    tool: str = "terraform",
    fail: str | None = None,
    at: int | None = None,
    note: str | None = None,
    skipped: bool = False,
    approval: str | None = None,
    rejected: bool = False,
    notes: dict[str, str] | None = None,
    gated: bool = False,
    gate: str = "manual run",
) -> list[dict[str, Any]]:
    """The four parts of the deploy job, on the Terraform or the CloudFormation path.

    gated: a push while DEPLOY_ON_PUSH is not 'true', so the `if` of the deploy job is false and it is skipped.
    gate: why the `if` of the deploy job is true (shown on the first part when the job runs).
    """
    tf = tool == "terraform"
    skips = {
        "guard": [8] if tf else [7],
        "phase1": [2, 4] if tf else [1, 3],
        "image": [2, 4] if tf else [1, 3],
        "phase2": [1] if tf else [0],
    }
    out: list[dict[str, Any]] = []
    prev = list(CI_IDS)
    dead = skipped or gated
    for n in ("guard", "phase1", "image", "phase2"):
        d: dict[str, Any] = {"id": "d" + n, "stage": "d_" + n, "lane": 0, "after": prev, "via": via}
        if not dead:
            d["skip"] = skips[n]
        if n == "guard" and approval:
            d["approval"] = approval
        if notes and n in notes:
            d["note"] = notes[n]
        if dead:
            d.update(outcome="skipped", note="Skipped: an earlier part of the run did not succeed.")
            if n == "guard" and skipped:
                d["note"] = "Skipped: deploy needs ci, and CI is red."
            elif n == "guard" and gated:
                d["note"] = (
                    "Skipped by the if of the deploy job: the run is a push and DEPLOY_ON_PUSH is not 'true'. Nothing reaches AWS."
                )
        elif rejected and n == "guard":
            d.update(
                outcome="rejected",
                note="The reviewer rejected the deployment in the prod environment: the job never starts.",
            )
            d.pop("skip", None)
            dead = True
        elif fail == n:
            d.update(outcome="failed", failAt=at, note=note)
            dead = True
        if n == "guard" and not dead or (n == "guard" and fail == "guard"):
            d["note"] = f"Gate passed ({gate}). " + (d.get("note") or "")
        out.append(d)
        prev = [d["id"]]
    return out


def add(
    id: str,
    group: str,
    title: str,
    desc: str,
    res: str,
    ttype: str,
    tt: str,
    ref: str,
    inputs: list[str],
    entry: str,
    st: list[dict[str, Any]],
) -> None:
    sc.append(
        dict(
            id=id,
            group=group,
            title=title,
            desc=desc,
            result=res,
            trigger=dict(type=ttype, title=tt, ref=ref, inputs=inputs, entry=entry),
            stages=st,
        )
    )


# ====================================================================== CI
def c(id: str, title: str, desc: str, res: str, st: list[dict[str, Any]], t: str = "pr") -> None:
    add(
        id,
        "Pull requests and pushes (CI)",
        title,
        desc,
        res,
        t,
        "Pull request" if t == "pr" else "Push",
        "any branch",
        [],
        "ci.yml",
        st,
    )


c(
    "ci-pr",
    "Pull request, all green",
    "Any pull request. The five jobs run in parallel; none needs another. A branch pushed in this repository also starts the push run, so CI runs twice.",
    "All gates green. Nothing is deployed.",
    ci("ci.yml"),
)
c(
    "ci-push",
    "Push to any branch or tag, green",
    "Any push, also docs-only changes: there is no paths filter. A push to develop or main also starts Deploy DEV or Deploy PROD, which run CI once more as their first job.",
    "All gates green. Nothing is deployed by this workflow.",
    ci("ci.yml"),
    "push",
)
c(
    "ci-core",
    "Backend tests fail",
    "A backend test fails or coverage drops under 85 percent.",
    "Red. The other four jobs still finish (no needs between them).",
    ci("ci.yml", "core", 5, "pytest fails; the job stops."),
)
c(
    "ci-layers",
    "Layer rule broken",
    "Code in an inner layer imports an adapter (the import contracts of .importlinter).",
    "Red; the tests of this job do not run.",
    ci("ci.yml", "core", 4, "lint-imports reports the forbidden import."),
)
c(
    "ci-lambda",
    "One function fails, the other runs",
    "The rotation function loses coverage or a type check.",
    "Red. fail-fast is off, so the scheduler run of the matrix still finishes.",
    ci("ci.yml", "rot", 5, "pytest of src/rotation fails."),
)
c(
    "ci-cfn",
    "Bad template: cfn-lint fails",
    "A template breaks a cfn-lint rule.",
    "Red; sam validate and the script tests of this job do not run.",
    ci("ci.yml", "cfn", 2, "cfn-lint rejects a template."),
)
c(
    "ci-params",
    "Parameter files differ",
    "A key was added to parameters/dev.json but not to prod.json (or a tag key differs).",
    "Red: diff prints the missing key.",
    ci("ci.yml", "cfn", 4, "The two key lists differ."),
)
c(
    "ci-unit",
    "Script test or stale page fails",
    "Ruff finds a lint or format problem in scripts/, a change set guard or owner guard test fails, or a diagram under docs/ no longer matches its builder.",
    "Red. Regenerate the diagram with its builder in scripts/diagrams/, or fix the script.",
    ci("ci.yml", "cfn", 5, "ruff or pytest in scripts/ fails."),
)
c(
    "ci-tf",
    "Terraform not formatted",
    "terraform fmt or terragrunt hcl fmt finds a file to reformat.",
    "Red; validate and tflint do not run.",
    ci("ci.yml", "tf", 3, "The format check fails."),
)
c(
    "ci-notests",
    "Function folder without tests",
    "A branch where a function folder has no test file (the hashFiles condition of every step).",
    "Green, but nothing was checked for that function.",
    ci("ci.yml", notests=True),
)
c(
    "ci-cancel",
    "Newer push cancels this run",
    "A second push to the same ref arrives while CI runs (cancel-in-progress).",
    "Cancelled; the newer run gives the verdict.",
    ci("ci.yml", cancel=True),
    "push",
)

# ====================================================================== Deploy DEV
V = "deploy-dev.yml > "


def dev(
    id: str,
    title: str,
    desc: str,
    res: str,
    ttype: str = "manual",
    ref: str = "develop",
    cst: list[dict[str, Any]] | None = None,
    flag: str | None = None,
    **k: Any,
) -> None:
    if ttype == "push":
        k.setdefault("gate", "push and DEPLOY_ON_PUSH is 'true'")
        k["gated"] = flag != "true"
    st = (cst or ci(V + "ci.yml")) + dep(V + "deploy.yml", **k)
    tt = "Push to develop" if ttype == "push" else "Run Deploy DEV"
    tool = k.get("tool", "terraform")
    inputs = ["IAC_TOOL = " + tool] + (
        ["DEPLOY_ON_PUSH = " + (flag or "false")] if ttype == "push" else []
    )
    add(id, "Deploy DEV", title, desc, res, ttype, tt, ref, inputs, "deploy-dev.yml", st)


OK_TF = {
    "guard": "Every check passes; the environment is free or owned by Terraform.",
    "phase2": "The smoke test gets 401 without a token and the allowed origin on the preflight.",
}
OK_CF = {
    "guard": "Every check passes; the environment is free or owned by CloudFormation.",
    "phase2": "Five stacks of phase 2, cache included, then the same smoke test.",
}
dev(
    "dev-push",
    "Push to develop: CI only",
    "A merge into develop while the repository variable DEPLOY_ON_PUSH is not 'true' (today it is false). CI runs as the first job.",
    "CI green; the deploy job is skipped by its if. Nothing is deployed: run Deploy DEV by hand to deploy.",
    "push",
)
dev(
    "dev-pushon",
    "Push to develop, DEPLOY_ON_PUSH true",
    "A merge into develop after the owner set DEPLOY_ON_PUSH to 'true'. No approvers in dev. Waits while another deploy or a destroy of dev runs (concurrency deploy-dev, never cancelled).",
    "dev deployed with Terragrunt, as in a manual run.",
    "push",
    flag="true",
    notes=OK_TF,
)
dev(
    "dev-tf",
    "Manual run, Terraform",
    "Run Deploy DEV by hand on develop (no inputs): a manual run always deploys after CI. IAC_TOOL terraform or unset.",
    "dev deployed with Terragrunt. The NAT goes down again at 22:00 Panama time.",
    notes=OK_TF,
)
dev(
    "dev-cfn",
    "Manual run, CloudFormation",
    "Same manual run with IAC_TOOL cloudformation: SAM and CloudFormation stacks of templates/stacks.json instead of the Terragrunt units.",
    "dev deployed as 13 stacks, including the cache stack that Terraform does not have.",
    tool="cloudformation",
    notes=OK_CF,
)
dev(
    "dev-branch",
    "Manual run from another branch",
    "Run Deploy DEV by hand on a feature branch. CI runs on that branch first.",
    "Red before AWS: dev deploys only from develop.",
    "manual",
    "feature branch",
    fail="guard",
    at=2,
    note="The branch check refuses refs/heads/<branch> for dev; no role is assumed.",
)
dev(
    "dev-ci",
    "CI is red: no deployment",
    "A manual run on develop where a CI gate fails.",
    "Red; the deploy job is skipped; AWS is never reached.",
    cst=ci(V + "ci.yml", "core", 5, "pytest fails."),
    skipped=True,
)
dev(
    "dev-tool",
    "IAC_TOOL has a bad value",
    "The variable is set to something other than terraform or cloudformation.",
    "Red before anything else.",
    fail="guard",
    at=1,
    note="The value is printed with the two accepted ones.",
    tool="<other>",
)
dev(
    "dev-conf",
    "Missing variable or secret",
    "A secret, AWS_REGION or a Cognito id is missing in the dev environment, the region differs from env.hcl, or a unit file is missing.",
    "Red before the AWS login; every missing name is listed.",
    fail="guard",
    at=3,
    note="The missing names are printed and the job stops before AWS.",
)
dev(
    "dev-acct",
    "Wrong AWS account",
    "The role belongs to another account than AWS_ACCOUNT_ID says.",
    "Red, nothing changed.",
    fail="guard",
    at=5,
    note="The caller account differs from AWS_ACCOUNT_ID.",
)
dev(
    "dev-owner",
    "dev owned by the other tool",
    "IAC_TOOL was switched but dev still holds the other tool's stacks or state (exit 2); also both tools (exit 3) or an unreadable owner (exit 4).",
    "Red, nothing changed. Destroy DEV first, then deploy with the new tool.",
    fail="guard",
    at=6,
    note="The owner guard stops the job (fail closed).",
    tool="cloudformation",
)
dev(
    "dev-tfapply",
    "Terragrunt apply fails",
    "A unit of phase 1 fails to apply.",
    "Red. Units already applied stay; run again after fixing.",
    fail="phase1",
    at=1,
    note="terragrunt run --all apply fails; NAT, images and phase 2 do not run.",
)
dev(
    "dev-cs",
    "Change set would remove or replace",
    "A template change removes a resource or replaces one that is not a task definition.",
    "Red. Earlier stacks stay deployed; the change set is left for review, not executed.",
    tool="cloudformation",
    fail="phase1",
    at=2,
    note="The change set guard refuses; later stacks and steps do not run.",
)
dev(
    "dev-stack",
    "A stack is stuck or fails",
    "A stack is in ROLLBACK_COMPLETE, ROLLBACK_FAILED, DELETE_FAILED or *_IN_PROGRESS, or ends in another status than *_COMPLETE.",
    "Red. A stuck stack must be looked at by hand: the driver does not delete it.",
    tool="cloudformation",
    fail="phase1",
    at=2,
    note="The failed events are printed; no later stack runs.",
)
dev(
    "dev-nat",
    "NAT does not come up",
    "The scheduler function returns an error when turning the NAT on.",
    "Red. Phase 1 is deployed; no image is built. The function error alarm also fires.",
    fail="phase1",
    at=3,
    note="FunctionError is not None.",
)
dev(
    "dev-img",
    "Image build or push fails",
    "docker buildx fails, or ECR cannot be read for an existing tag.",
    "Red. The running services keep their old images.",
    fail="image",
    at=1,
    note="The loop stops at the failing image; no migration runs.",
)
dev(
    "dev-mig",
    "Database migration fails",
    "The migrate task cannot start, or it stops with an exit code other than 0 (or after 20 minutes).",
    "Red. Phase 2 does not run: services keep the previous release. The log group name is in the error.",
    tool="cloudformation",
    fail="image",
    at=4,
    note="The exit code and the stop reason are printed.",
)
dev(
    "dev-svc",
    "Services do not become healthy",
    "New tasks fail their health check: the ECS circuit breaker rolls the service back and the services stack fails.",
    "Red. CloudFormation rolls the services stack back; ingestion and alarms are not updated.",
    tool="cloudformation",
    fail="phase2",
    at=1,
    note="The failed events of the services stack are printed.",
)
dev(
    "dev-smoke",
    "Smoke test fails",
    "After 10 tries the load balancer still does not answer 401 without a token, or the preflight lacks the allowed origin.",
    "Red. Everything is deployed; the failure says what to look at.",
    fail="phase2",
    at=2,
    note="Every attempt prints the two status codes and the origin received.",
)

# ====================================================================== Deploy PROD
P = "deploy-prod.yml > "
APPROVAL = "required reviewers of the prod GitHub environment, if the owner configured them (not in this repository)"


def prod(
    id: str,
    title: str,
    desc: str,
    res: str,
    ttype: str = "manual",
    ref: str = "main",
    cst: list[dict[str, Any]] | None = None,
    tool: str = "terraform",
    flag: str | None = None,
    **k: Any,
) -> None:
    if ttype == "push":
        k.setdefault("gate", "push and DEPLOY_ON_PUSH is 'true'")
        k["gated"] = flag != "true"
    k.setdefault("approval", None if k.get("skipped") or k.get("gated") else APPROVAL)
    st = (cst or ci(P + "ci.yml")) + dep(P + "deploy.yml", tool=tool, **k)
    inputs = ["IAC_TOOL = " + tool] + (
        ["DEPLOY_ON_PUSH = " + (flag or "false")] if ttype == "push" else []
    )
    add(
        id,
        "Deploy PROD",
        title,
        desc,
        res,
        ttype,
        "Push to main" if ttype == "push" else "Run Deploy PROD",
        ref,
        inputs,
        "deploy-prod.yml",
        st,
    )


prod(
    "prod-push",
    "Push to main: CI only",
    "A merge of develop into main while DEPLOY_ON_PUSH is not 'true' (today it is false).",
    "CI green; the deploy job is skipped by its if, so nobody is asked to approve. Run Deploy PROD by hand to deploy.",
    "push",
)
prod(
    "prod-pushon",
    "Push to main, DEPLOY_ON_PUSH true",
    "A merge into main after the owner set DEPLOY_ON_PUSH to 'true'. The deploy job waits for the approval of the prod environment, if one is configured.",
    "prod deployed with Terragrunt, as in a manual run.",
    "push",
    flag="true",
    notes={"guard": "WAF_ACL_ARN is required in prod; everything else as in dev."},
)
prod(
    "prod-tf",
    "Manual run, Terraform",
    "Run Deploy PROD by hand on main: a manual run always deploys after CI. It waits for the approval of the prod environment, if one is configured, then runs the same steps as dev with prod values. prod was never deployed so far.",
    "prod deployed with Terragrunt.",
    notes={"guard": "WAF_ACL_ARN is required in prod; everything else as in dev."},
)
prod(
    "prod-cfn",
    "Manual run, CloudFormation",
    "Same manual run with IAC_TOOL cloudformation in the prod environment.",
    "prod deployed as 13 stacks; every stack gets termination protection.",
    tool="cloudformation",
    notes={"phase1": "Each stack is deployed, then termination protection is turned on."},
)
prod(
    "prod-branch",
    "Manual run from another branch",
    "Run Deploy PROD by hand on any branch other than main.",
    "Red before AWS, after the approval wait: prod deploys only from main.",
    "manual",
    "not main",
    fail="guard",
    at=2,
    note="The branch check refuses the pair prod and this ref.",
)
prod(
    "prod-reject",
    "Approval rejected",
    "The reviewer rejects the deployment in the prod environment.",
    "The deploy job does not run. CI is green; nothing changed in AWS.",
    rejected=True,
)
prod(
    "prod-ci",
    "CI is red: no deployment",
    "A manual run on main where a CI gate fails.",
    "Red; the deploy job is skipped and nobody is asked to approve.",
    cst=ci(P + "ci.yml", "tf", 4, "terraform validate fails."),
    skipped=True,
)
prod(
    "prod-waf",
    "WAF ACL missing in prod",
    "WAF_ACL_ARN is not set in the prod environment.",
    "Red before the AWS login.",
    fail="guard",
    at=3,
    note="prod must associate the shared regional WAF ACL.",
)
prod(
    "prod-owner",
    "Switching the tool in prod",
    "IAC_TOOL of prod was changed after the first deployment.",
    "Red, nothing changed: switching prod is not supported without a data migration plan, and there is no Destroy PROD.",
    tool="cloudformation",
    fail="guard",
    at=6,
    note="The owner guard exits 2 and says so.",
)

# ====================================================================== Destroy DEV
X = "destroy-dev.yml"
TOOL_SKIP = {
    ("plan", "terraform"): [3, 4, 5, 6],
    ("plan", "cloudformation"): [0, 1, 2, 3, 5, 6],
    ("destroy", "terraform"): [4],
    ("destroy", "cloudformation"): [0, 1, 2, 3],
    ("plan", "none"): [0, 1, 2, 3, 4, 5, 6],
    ("destroy", "none"): [0, 1, 2, 3, 4, 5, 6],
}


def ds(
    id: str,
    title: str,
    desc: str,
    res: str,
    mode: str = "plan",
    owner: str = "terraform",
    rf: tuple[int, str] | None = None,
    xf: tuple[int, str] | None = None,
    rnote: str | None = None,
    xnote: str | None = None,
    ref: str = "develop",
) -> None:
    a: dict[str, Any] = {
        "id": "xr",
        "stage": "x_req",
        "lane": 0,
        "via": X,
        "skip": [] if owner == "none" else [7],
    }
    b: dict[str, Any] = {"id": "xx", "stage": "x_run", "lane": 0, "after": ["xr"], "via": X}
    if rnote:
        a["note"] = rnote
    if rf:
        a.update(outcome="failed", failAt=rf[0], note=rf[1])
        a.pop("skip")
        b.update(outcome="skipped", note="Skipped: the request or the owner check failed.")
    else:
        b["skip"] = TOOL_SKIP[(mode, owner)]
        if xnote:
            b["note"] = xnote
        if xf:
            b.update(outcome="failed", failAt=xf[0], note=xf[1])
    inputs = ["mode = " + mode] + (["confirm = <repository name>"] if mode == "destroy" else [])
    add(id, "Destroy DEV", title, desc, res, "manual", "Run Destroy DEV", ref, inputs, X, [a, b])


ds(
    "x-plan-tf",
    "Plan only, Terraform owner",
    "Default mode plan. dev was deployed with Terraform.",
    "Green. The plan summary lists what would be destroyed; nothing is touched.",
    xnote="terragrunt plan -destroy for every unit; the summary is written to the job page.",
)
ds(
    "x-plan-cf",
    "Plan only, CloudFormation owner",
    "Default mode plan. dev was deployed with CloudFormation.",
    "Green. Every stack in reverse order with its status, resources, what it would retain and what blocks a delete.",
    owner="cloudformation",
    xnote="cfn_deploy.py destroy --mode plan writes the list to the summary and deletes nothing.",
)
ds(
    "x-tf",
    "Destroy, Terraform owner",
    "mode destroy and the repository name typed in confirm. Waits for a running deploy of dev (same concurrency group).",
    "dev is empty: Terragrunt destroyed every unit (the scheduler unit turns the NAT off first). Then the owner must update shared-resources.",
    "destroy",
    xnote="Plan, destroy, closing notice and the leftover check.",
)
ds(
    "x-cf",
    "Destroy, CloudFormation owner",
    "mode destroy with the confirmation. IAC_TOOL may say terraform: the detected owner decides, a notice says so.",
    "Every stack deleted in reverse deploy order; the leftover check is green.",
    "destroy",
    "cloudformation",
    rnote="Owner cloudformation; a notice when IAC_TOOL differs.",
    xnote="Per stack: protection off, NAT off before the scheduler stack, buckets emptied, delete-stack and wait.",
)
ds(
    "x-none",
    "Nothing is deployed",
    "Any mode; no stack exists and no Terraform state holds resources.",
    "Green, nothing to do.",
    owner="none",
    rnote="owner=none: a line in the summary.",
)
ds(
    "x-branch",
    "Run from another branch",
    "Destroy DEV started on a branch other than develop.",
    "Red before AWS.",
    "destroy",
    rf=(1, "Only develop can destroy dev."),
    ref="not develop",
)
ds(
    "x-confirm",
    "Confirmation missing or wrong",
    "mode destroy without the exact repository name in confirm.",
    "Red before AWS; nothing touched.",
    "destroy",
    rf=(1, "The confirm input does not match the repository name."),
)
ds(
    "x-acct",
    "Wrong AWS account",
    "The role points to another account than AWS_ACCOUNT_ID.",
    "Red, nothing touched.",
    "destroy",
    rf=(4, "The caller account differs from AWS_ACCOUNT_ID."),
)
ds(
    "x-both",
    "Owner is both or unreadable",
    "dev holds resources of both tools (exit 3), or the stacks or the state cannot be read (exit 4).",
    "Red (fails closed). Fix by hand; nothing touched.",
    "destroy",
    rf=(5, "detect fails; the step output has no usable owner."),
)
ds(
    "x-tffail",
    "Terragrunt destroy fails",
    "A unit cannot be destroyed (for example a resource still in use).",
    "Red. Some units may be gone; run again after fixing. No closing notice, no leftover check.",
    "destroy",
    xf=(3, "terragrunt run --all destroy fails."),
)
ds(
    "x-cffail",
    "A stack cannot be deleted",
    "A stack ends in DELETE_FAILED, a bucket cannot be emptied or the NAT cannot be removed.",
    "Red. The stacks not yet reached stay; run again after fixing.",
    "destroy",
    "cloudformation",
    xf=(4, "The failed events are printed and the loop stops."),
)
ds(
    "x-left",
    "Leftovers found",
    "Everything was destroyed, but tagged or known untagged resources remain after 4 passes.",
    "Red; the list is in the summary. Keys and secrets pending deletion are labelled, not counted.",
    "destroy",
    "cloudformation",
    xf=(6, "post_destroy_check.py exits 1 (or 2 when a read fails)."),
)

# ====================================================================== Custom rules scan
R = "custom-rules-scan.yml"


def rs(
    id: str,
    title: str,
    desc: str,
    res: str,
    t: str,
    ref: str,
    note: str,
    f: int | None = None,
    skip: list[int] | None = None,
) -> None:
    a: dict[str, Any] = {"id": "scan", "stage": "r_scan", "lane": 0, "via": R, "note": note}
    if f is not None:
        a.update(outcome="failed", failAt=f)
    if skip:
        a["skip"] = skip
    add(
        id,
        "Custom rules scan",
        title,
        desc,
        res,
        t,
        ("Pull request to " if t == "pr" else "Push to ") + ref,
        ref,
        [],
        R,
        [a],
    )


rs(
    "r-pr-dev",
    "PR to develop: dev controls pass",
    "A pull request to develop. The target branch develop maps to dev, so only SC-AWS-S3-001 and SC-AWS-S3-003 run. CI starts at the same time as a separate workflow.",
    "Green: PASSED 6, FAILED 0 (001 on the two buckets of storage.yaml and the two of modules/storage; 003 is Terraform only, on the two of modules/storage). Same counts as a local run on the develop tree on 2026-12-03.",
    "pr",
    "develop",
    "Environment dev; the summary shows PASSED 6, FAILED 0, EXCEPTED 0, REJECTED-SKIP 0.",
)
rs(
    "r-push-dev",
    "Push to develop: dev controls pass",
    "The merge of a pull request, or a direct push, to develop. The pushed branch decides: dev. The same push starts CI and Deploy DEV (CI only unless DEPLOY_ON_PUSH is 'true'); none of them waits for this scan.",
    "Green: PASSED 6, FAILED 0. Deploy DEV is not affected by this run, whatever its result.",
    "push",
    "develop",
    "Environment dev; PASSED 6, FAILED 0.",
)
rs(
    "r-pr-main",
    "PR to main: prod controls pass",
    "A pull request from develop to main. The target branch main maps to prod: SC-AWS-S3-001 to 004 run.",
    "Green: PASSED 12, FAILED 0 (CloudFormation: 001 and 002 on the two buckets of storage.yaml; Terraform: 001 to 004 on the two buckets of modules/storage). Same counts as the local run of 2026-12-03.",
    "pr",
    "main",
    "Environment prod; the summary shows PASSED 12, FAILED 0, EXCEPTED 0, REJECTED-SKIP 0.",
)
rs(
    "r-push-main",
    "Push to main: prod controls pass",
    "The merge of develop into main. The same push also starts Deploy PROD and CI; they run in parallel and none of them waits for this scan.",
    "Green: PASSED 12, FAILED 0. Deploy PROD is not affected by this run, whatever its result.",
    "push",
    "main",
    "Environment prod; PASSED 12, FAILED 0.",
)
rs(
    "r-fail",
    "Failed control, no exception",
    "Example: a pull request to main turns off versioning on a bucket of storage.yaml. SC-AWS-S3-002 is a prod control, so the same change passes on a pull request to develop. Deduced from the code, not run.",
    "Red: FAILED 1 with the resource in the blocking table. The merge is blocked only if the check is required in the branch rules of main; after a merge the scan of the push to main is red too, but Deploy PROD still runs.",
    "pr",
    "main",
    "SC-AWS-S3-002 fails on one bucket and exceptions.yaml has no entry for it.",
    f=7,
)
rs(
    "r-skip",
    "Inline skip is rejected",
    "A Metadata skip of a custom control is added to a bucket in storage.yaml instead of asking for an exception. Deduced from the code, not run.",
    "Red: REJECTED-SKIP 1 blocks like a failure. The way out is a reviewed entry in exceptions.yaml of the rules repository and a new pin.",
    "pr",
    "develop",
    "The skip is not honoured: the result counts as REJECTED-SKIP.",
    f=7,
)
rs(
    "r-exc",
    "Failure with a valid exception",
    "A control fails on one bucket, and exceptions.yaml of the pinned rules release has an unexpired entry for this repository, branch, control and resource. Deduced from the code, not run.",
    "Green: EXCEPTED 1, with the reason and expiry date in the summary.",
    "pr",
    "main",
    "The failure is accepted by the exception and shown as EXCEPTED.",
)
rs(
    "r-expired",
    "Exception expired",
    "Same as above, after the expiry date of the entry (valid through that day, UTC). Deduced from the code, not run.",
    "Red: FAILED again, with a note naming the expiry date. A renewed entry needs a new release of the rules and a new pin here.",
    "push",
    "develop",
    "The entry no longer applies; the failure blocks again.",
    f=7,
)
rs(
    "r-token",
    "Read token missing or invalid",
    "The secret CHECKOV_RULES_READ_TOKEN is not set in this repository or the organization, has expired, or cannot read the rules repository. Deduced from the code, not run.",
    "Red before any scan: the rules cannot be checked out. Set or renew the read-only token.",
    "pr",
    "develop",
    "The checkout of the private rules repository fails without a valid token.",
    f=1,
)
rs(
    "r-parse",
    "A file cannot be parsed",
    "A template or Terraform file of the repository is broken or otherwise unreadable for Checkov (for example a short !Ref tag over a mapping in a template). Deduced from the code, not run.",
    "Red with an error (fails closed): an unreadable file cannot hide a failure. No summary counts.",
    "pr",
    "develop",
    "Checkov reports a parsing error; the scan stops with an error.",
    f=5,
)

DATA: dict[str, Any] = {
    "title": "ECS version: GitHub Actions pipelines",
    "subtitle": "Six workflows: CI, Deploy DEV, Deploy PROD, the reusable deployment (Terraform or CloudFormation), Destroy DEV and the custom rules scan",
    "asOf": "2026-12-03",
    "source": ".github/workflows/*.yml and scripts/ (working tree, develop); the rules tool of nubesegura-checkov-custom-rules at v1.2.1 (not read by the page build)",
    "files": files,
    "stages": stages,
    "scenarios": sc,
}
