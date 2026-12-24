# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Scenarios of the pipeline page: which stages run, in which order and how each one ends, per trigger."""

from typing import Any

from stages import files, stages

sc: list[dict[str, Any]] = []

# CI instance id -> (stage, lane, matrix run, shown name, file that runs it)
CI_JOBS = (
    ("gov", "ci_gov", 0, None, None, "ci.yml"),
    ("lint", "ci_lint", 1, None, None, "ci.yml"),
    ("docs", "ci_docs", 2, None, None, "ci.yml"),
    ("back", "a_back", 3, None, None, "aws-ci.yml"),
    ("sched", "a_lam", 4, "scheduler", "AWS Python scheduler", "aws-ci.yml"),
    ("rot", "a_lam", 5, "rotation", "AWS Python rotation", "aws-ci.yml"),
    ("tf", "a_iac", 6, None, None, "aws-ci.yml"),
    ("cfn", "a_cfn", 7, None, None, "aws-ci.yml"),
    ("ids", "a_ids", 8, None, None, "aws-ci.yml"),
    ("scr", "a_scr", 9, None, None, "aws-ci.yml"),
    ("az", "z_ph", 10, None, None, "azure-ci.yml"),
)
CI_IDS = tuple(c[0] for c in CI_JOBS)


def ci(
    via: str,
    fail: str | None = None,
    at: int | None = None,
    note: str | None = None,
    off: bool = False,
    prefix: str = "",
) -> list[dict[str, Any]]:
    """The eleven CI jobs, in parallel. `via` names the caller chain; `off` = all skipped by their if."""
    out: list[dict[str, Any]] = []
    for i, s, lane, run, name, f in CI_JOBS:
        chain = via if f == "ci.yml" else f"{via} > {f}"
        d: dict[str, Any] = {"id": prefix + i, "stage": s, "lane": lane, "via": chain}
        if run:
            d["run"] = run
            d["name"] = name
        if off:
            d.update(
                outcome="skipped",
                note="Skipped by the if of the job: the repository variable RUN_CI_ON_GITHUB is 'false'.",
            )
        if i == fail:
            d.update(outcome="failed", failAt=at, note=note)
        out.append(d)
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


# ====================================================================== CI (pull requests)
def c(id: str, title: str, desc: str, res: str, st: list[dict[str, Any]]) -> None:
    add(
        id,
        "Pull requests (CI)",
        title,
        desc,
        res,
        "pr",
        "Pull request",
        "develop or main",
        [],
        "ci.yml",
        st,
    )


c(
    "ci-pr",
    "Pull request, all green",
    "A pull request to develop or main. ci.yml runs its three jobs and calls aws-ci.yml and azure-ci.yml: eleven jobs in parallel, none needs another. A newer push to the pull request cancels the older run.",
    "All gates green. Nothing is deployed. security-scan and the custom rules scan run as separate workflows on the same pull request.",
    ci("ci.yml"),
)
c(
    "ci-back",
    "Backend tests fail",
    "A backend test fails or coverage drops under 85 percent.",
    "Red. The other ten jobs still finish (no needs between them).",
    ci("ci.yml", "back", 5, "pytest fails; the job stops."),
)
c(
    "ci-cfn",
    "A template does not pass cfn-lint",
    "A root or nested template breaks a cfn-lint rule for us-east-2.",
    "Red; sam validate and the later steps of this job do not run. Checkov findings alone never fail the job (soft fail).",
    ci("ci.yml", "cfn", 2, "cfn-lint reports the error; the job stops."),
)
c(
    "ci-docs",
    "A diagram is stale",
    "A template or a workflow changed but the diagram builders were not run again.",
    "Red: the builder --check of that diagram fails. Run the builder, look at the result and commit it with the change.",
    ci("ci.yml", "docs", 3, "A builder --check reports a stale output."),
)
c(
    "ci-off",
    "CI switched off",
    "The repository variable RUN_CI_ON_GITHUB is 'false' (to save minutes).",
    "Every job is skipped by its if and the run is green without checking anything. The local checks must be run by hand.",
    ci("ci.yml", off=True),
)


# ====================================================================== Deploy DEV / PROD
def dep(
    via: str,
    env: str,
    mode: str = "deploy",
    fail: tuple[str, int, str] | None = None,
    notes: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """CI, then the three parts of the deploy job."""
    out = ci(via, prefix="c_")
    prev = [d["id"] for d in out]
    skips = {
        "prep": [],
        "front": [],
        "run": ([6] if env == "dev" else [8]) if mode == "deploy" else [1, 2, 3, 4, 6, 7, 8],
    }
    dead = False
    for n in ("prep", "front", "run"):
        d: dict[str, Any] = {
            "id": "d" + n,
            "stage": "d_" + n,
            "lane": 0,
            "after": prev,
            "via": f"{via} > deploy.yml",
        }
        if dead:
            d.update(outcome="skipped", note="Skipped: an earlier step of the job failed.")
        else:
            if skips[n]:
                d["skip"] = skips[n]
            if notes and n in notes:
                d["note"] = notes[n]
            if fail and fail[0] == n:
                d.update(outcome="failed", failAt=fail[1], note=fail[2])
                d.pop("skip", None)
                dead = True
        out.append(d)
        prev = [d["id"]]
    return out


def gated(via: str) -> list[dict[str, Any]]:
    """A push while DEPLOY_ON_PUSH is not 'true': both jobs of the caller are skipped by their if."""
    out = ci(via, prefix="c_")
    for d in out:
        d.update(
            outcome="skipped",
            note="Skipped by the if of the ci job of the caller: the run is a push and DEPLOY_ON_PUSH is not 'true'.",
        )
    prev = [d["id"] for d in out]
    for n in ("prep", "front", "run"):
        out.append(
            {
                "id": "d" + n,
                "stage": "d_" + n,
                "lane": 0,
                "after": prev,
                "via": f"{via} > deploy.yml",
                "outcome": "skipped",
                "note": "Skipped by the same if on the deploy job. Nothing reaches AWS.",
            }
        )
        prev = ["d" + n]
    return out


D, P = "deploy-dev.yml", "deploy-prod.yml"


def dd(
    id: str, title: str, desc: str, res: str, st: list[dict[str, Any]], mode: str = "deploy"
) -> None:
    add(
        id,
        "Deploy DEV",
        title,
        desc,
        res,
        "manual",
        "Run Deploy DEV",
        "develop",
        [f"mode = {mode}"],
        D,
        st,
    )


dd(
    "dev-deploy",
    "Manual deploy of dev",
    "Run Deploy DEV from develop with the default mode deploy. CI runs first; then one deploy job in the dev GitHub environment. A Destroy DEV in progress makes it wait (same concurrency group).",
    "dev is up to date: foundation root, postgres root and migration, app root, smoke test green, prod nested policies rehearsed on dev.",
    dep(
        D,
        "dev",
        notes={"run": "Order of cfn_deploy.py; the prod-only protection is skipped in dev."},
    ),
)
dd(
    "dev-review",
    "Review-only run of dev",
    "Run Deploy DEV with mode review-only (or evidence, which adds one count line per root). The change sets are created, checked by the guard and deleted.",
    "Green with the change summaries (logical id, type, action, replacement) in the log; nothing is executed, no NAT, image or migration step runs. Before the first deploy the app change set cannot be built and the run says so.",
    dep(D, "dev", "review-only", notes={"run": "Only the two change set reviews run."}),
    "review-only",
)
dd(
    "dev-guard",
    "The guard refuses a change set",
    "The foundation change set would remove or replace a resource outside the allow-list (for example a security group).",
    "Red before anything changes: the change set is deleted and the causes (names only) are printed. Nothing was executed.",
    dep(D, "dev", fail=("run", 0, "cfn_guard refuses the change set and deletes it.")),
)
dd(
    "dev-late",
    "Too close to the NAT off time",
    "Deploy DEV starts less than 100 minutes before 22:00 Panama time.",
    "Red at the front checks: the NAT would be deleted in the middle of the release. Run it again in the morning.",
    dep(D, "dev", fail=("front", 4, "front_checks.py refuses the start window.")),
)
dd(
    "dev-mig",
    "The migration fails",
    "The migrate task exits with a code other than 0 (for example a broken SQL file).",
    "Red after the foundation and the images: the app root is not touched, so the running services keep the old version.",
    dep(D, "dev", fail=("run", 4, "Exit code and stop reason only; the deploy stops.")),
)
dd(
    "dev-smoke",
    "The smoke test fails",
    "Everything is deployed, but POST without a token does not get 401, or the preflight has no allowed origin, within 10 tries.",
    "Red after the deploy: the stacks are already updated. Look at the services and the load balancer; the rehearsal step does not run.",
    dep(D, "dev", fail=("run", 7, "smoke_test.py prints only status codes.")),
)
add(
    "dev-push",
    "Deploy DEV",
    "Push to develop, gate closed",
    "A push or merge to develop while the repository variable DEPLOY_ON_PUSH is not 'true' (today's setting).",
    "Nothing runs in Deploy DEV: both jobs are skipped. The pull request before the merge already ran CI; security-scan and the custom rules scan run on the push.",
    "push",
    "Push to develop",
    "develop",
    [],
    D,
    gated(D),
)
add(
    "dev-push-on",
    "Deploy DEV",
    "Push to develop, gate open",
    "A push to develop while DEPLOY_ON_PUSH is 'true' and RUN_CI_ON_GITHUB is not 'false'.",
    "Same as a manual deploy with mode deploy.",
    "push",
    "Push to develop",
    "develop",
    [],
    D,
    dep(D, "dev"),
)


def pp(id: str, title: str, desc: str, res: str, st: list[dict[str, Any]]) -> None:
    add(id, "Deploy PROD", title, desc, res, "manual", "Run Deploy PROD", "main", [], P, st)


pp(
    "prod-deploy",
    "Manual deploy of prod",
    "Run Deploy PROD from main (mode deploy, no inputs). Required reviewers, if any, are set in the prod GitHub environment, not in this repository.",
    "prod is up to date and protected: termination protection and stack policies on every root and the listed nested stacks.",
    dep(P, "prod", notes={"run": "The dev-only rehearsal step is skipped."}),
)
pp(
    "prod-gate",
    "A prod gate is missing",
    "The variable PROD_FINOPS_BUDGET_RECORD or PROD_NESTED_POLICY_REHEARSAL is empty, or the web ACL is still empty after 2027-03-31.",
    "Red at the front checks; nothing is changed in prod.",
    dep(P, "prod", fail=("front", 4, "front_checks.py names the missing gate.")),
)
add(
    "prod-push",
    "Deploy PROD",
    "Push to main, gate closed",
    "A merge of develop into main while DEPLOY_ON_PUSH is not 'true'.",
    "Nothing runs in Deploy PROD: both jobs are skipped.",
    "push",
    "Push to main",
    "main",
    [],
    P,
    gated(P),
)

# ====================================================================== Destroy DEV
X = "destroy-dev.yml"


def ds(
    id: str,
    title: str,
    desc: str,
    res: str,
    mode: str = "plan",
    rf: tuple[int, str] | None = None,
    xf: tuple[int, str] | None = None,
    xnote: str | None = None,
) -> None:
    a: dict[str, Any] = {"id": "xr", "stage": "x_req", "lane": 0, "via": X}
    b: dict[str, Any] = {"id": "xx", "stage": "x_run", "lane": 0, "after": ["xr"], "via": X}
    if rf:
        a.update(outcome="failed", failAt=rf[0], note=rf[1])
        b.update(outcome="skipped", note="Skipped: the request checks failed.")
    else:
        b["skip"] = [2, 3, 4, 5, 6, 7, 8] if mode == "plan" else [1, 7]
        if xnote:
            b["note"] = xnote
        if xf:
            b.update(outcome="failed", failAt=xf[0], note=xf[1])
    inputs = ["mode = " + mode] + (["confirm = <repository name>"] if mode == "destroy" else [])
    add(
        id,
        "Destroy DEV",
        title,
        desc,
        res,
        "manual",
        "Run Destroy DEV",
        "develop",
        inputs,
        X,
        [a, b],
    )


ds(
    "x-plan",
    "Plan only (default)",
    "Default mode plan from develop.",
    "Green. The log lists what destroy would do; nothing is touched.",
    xnote="cfn_destroy.py --mode plan runs only the read-only weight check and prints the plan.",
)
ds(
    "x-destroy",
    "Destroy dev",
    "mode destroy and the repository name typed in confirm. Waits for a running deploy of dev (same concurrency group).",
    "dev is empty: NAT off, bucket emptied, app, postgres and foundation roots deleted (history kept), pending secrets freed, leftover check green.",
    "destroy",
)
ds(
    "x-confirm",
    "Wrong confirmation",
    "mode destroy, but confirm is empty or not the repository name.",
    "Red before any AWS call; nothing is touched.",
    "destroy",
    rf=(2, "Validate the request fails."),
)
ds(
    "x-weight",
    "The shared record still points here",
    "shared-resources still gives the ecs backend a weight above 0 in dev.",
    "Red before anything is deleted: set the weight to 0 in shared-resources first, then run Destroy DEV again.",
    "destroy",
    xf=(0, "cfn_destroy.py refuses while the weight is above 0."),
)
ds(
    "x-left",
    "Leftovers found",
    "Everything was deleted, but tagged resources, a NAT gateway or an Elastic IP remain after 4 passes.",
    "Red; the leftovers are listed in the log by type only. Keys and secrets pending deletion are labelled, not counted.",
    "destroy",
    xf=(8, "post_destroy_check.py exits 1 (or 2 when a read fails)."),
)

# ====================================================================== security-scan
S = "security-scan.yml"


def ss(
    id: str,
    title: str,
    desc: str,
    res: str,
    t: str,
    tt: str,
    ref: str,
    snyk: bool = False,
    drift: dict[str, Any] | None = None,
    audit: dict[str, Any] | None = None,
) -> None:
    st: list[dict[str, Any]] = [
        {"id": "drift", "stage": "s_drift", "lane": 0, "via": S, **(drift or {})},
        {"id": "audit", "stage": "s_audit", "lane": 1, "via": S, **(audit or {})},
        {"id": "leaks", "stage": "s_leaks", "lane": 2, "via": S},
        {"id": "dep", "stage": "s_dep", "lane": 3, "via": S},
    ]
    snyk_i: dict[str, Any] = {
        "id": "snyk",
        "stage": "s_snyk",
        "lane": 1,
        "after": ["audit"],
        "via": S,
    }
    if not snyk:
        snyk_i.update(
            outcome="skipped", note="Skipped: SKIP_SNYK is not 'false' (today's setting)."
        )
    elif st[1].get("outcome") == "failed":
        snyk_i.update(outcome="skipped", note="Skipped: pip-audit failed.")
    else:
        st[1]["skip"] = [3]
    st.append(snyk_i)
    add(id, "Security scan", title, desc, res, t, tt, ref, [], S, st)


ss(
    "s-pr",
    "Pull request, green",
    "A pull request to develop or main with the rules token available.",
    "Green; Snyk is skipped and a notice says so.",
    "pr",
    "Pull request",
    "develop or main",
)
ss(
    "s-bot",
    "Dependabot pull request",
    "A pull request opened by Dependabot (or from a fork): the rules token is not given to it.",
    "Green with a warning: the drift check is skipped and runs again after the merge.",
    "pr",
    "Pull request (Dependabot)",
    "develop",
    drift={"skip": [1, 2, 3], "note": "No token: warning, the drift steps are skipped."},
)
ss(
    "s-week",
    "Weekly scan",
    "Monday 06:00 UTC on the default branch, with no code change.",
    "Green unless a new advisory affects a pinned dependency.",
    "schedule",
    "Weekly schedule",
    "default branch",
)
ss(
    "s-vuln",
    "A vulnerable dependency",
    "pip-audit finds a known vulnerability in a pinned dependency.",
    "Red. Update the pin (Dependabot usually opens the pull request) or record an accepted risk.",
    "push",
    "Push",
    "develop or main",
    snyk=True,
    audit={"outcome": "failed", "failAt": 2, "note": "pip-audit lists the advisory."},
)
ss(
    "s-snyk",
    "Snyk switched on",
    "The repository variable SKIP_SNYK is 'false' and the secret SNYK_TOKEN is set.",
    "Snyk runs after a green pip-audit, never in parallel.",
    "push",
    "Push",
    "develop or main",
    snyk=True,
)
ss(
    "s-hand",
    "Workflow edited by hand",
    "security-scan.yml was changed in this repository instead of in the template of the rules repository.",
    "Red: the drift job reports the difference. Regenerate the file from the template at the pinned commit.",
    "push",
    "Push",
    "develop",
    drift={"outcome": "failed", "failAt": 3, "note": "generate --check finds a difference."},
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
    skipped: bool = False,
) -> None:
    a: dict[str, Any] = {"id": "scan", "stage": "r_scan", "lane": 0, "via": R, "note": note}
    if f is not None:
        a.update(outcome="failed", failAt=f)
    if skipped:
        a.update(outcome="skipped")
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
    "PR to develop: dev controls",
    "A pull request to develop. The target branch develop maps to dev, so only the dev controls run.",
    "Green when every dev control passes or has a valid exception.",
    "pr",
    "develop",
    "Environment dev.",
)
rs(
    "r-push-main",
    "Push to main: prod controls",
    "The merge of develop into main. The pushed branch main maps to prod. Deploy PROD does not wait for this scan.",
    "Green when every prod control passes or has a valid exception; the result does not stop a deploy.",
    "push",
    "main",
    "Environment prod.",
)
rs(
    "r-fail",
    "Failed control, no exception",
    "A change breaks a control of the environment and the central exceptions file has no valid entry for it. Deduced from the workflow, not run.",
    "Red. The merge is blocked only if the check is required in the branch rules.",
    "pr",
    "main",
    "A control fails without an exception.",
    f=5,
)
rs(
    "r-token",
    "Read token missing or invalid",
    "The secret CHECKOV_RULES_READ_TOKEN is not set, has expired or cannot read the rules repository. Deduced from the workflow, not run.",
    "Red before any scan: the rules cannot be checked out.",
    "push",
    "develop",
    "The checkout of the private rules repository fails.",
    f=1,
)
rs(
    "r-bot",
    "Dependabot pull request",
    "A pull request opened by Dependabot or from a fork gets no secrets.",
    "The job is skipped by its if; the push after the merge runs the scan.",
    "pr",
    "develop",
    "Skipped by the if of the job.",
    skipped=True,
)

DATA: dict[str, Any] = {
    "title": "Calculator, ECS version: GitHub Actions pipelines",
    "subtitle": "Nine workflow files: CI with the AWS and Azure gates, Deploy DEV, Deploy PROD, the reusable deployment, Destroy DEV, the security scan and the custom rules scan",
    "asOf": "2026-12-23",
    "source": ".github/workflows/*.yml, .github/actions/*/action.yml and aws/scripts/ (working tree); the tools of the private rules repository are not read by the page build",
    "files": files,
    "stages": stages,
    "scenarios": sc,
}
