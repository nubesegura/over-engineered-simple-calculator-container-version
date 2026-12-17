# Workflow pipeline page generator

Sources of `docs/workflows-flow-animation.html`, the offline page that shows every GitHub Actions workflow of this
repository as release pipelines (jobs, steps and every scenario the YAML supports: pull request, push, Deploy DEV in
its modes, Deploy PROD, Destroy DEV in plan and destroy mode, the security scan, the custom rules scan, failures).

| File | What it holds |
|---|---|
| `stages.py` | The workflow files (role, triggers) and the stages: one stage is one job, or a part of a long job, with its tasks. Each task names the YAML steps it covers; the steps of the local composite actions are described in the task of the step that uses them. |
| `scenarios.py` | The scenarios: trigger, which stages run, in which order (`after`), and how each ends (`outcome`, `failAt`, `skip`). |
| `engine.html` | The page engine (layout, playback, themes). Vendored as is; the data is injected, the engine is never edited by hand. |
| `build.py` | Checks the data against the real `.github/workflows/*.yml` and writes the page with the YAML line of every step. |

## Regenerate

From the repository root, with PyYAML installed (`python -m pip install -r scripts/requirements-dev.txt`):

```bash
python scripts/diagrams/workflows/build.py          # writes docs/workflows-flow-animation.html
python scripts/diagrams/workflows/build.py --check  # exit 1 if the committed page differs from what the sources give
```

The output is deterministic. The build fails (and writes nothing) when a stage names a job or step that does not
exist, when a YAML step is not covered by any task, or when a scenario is inconsistent.
`scripts/tests/test_diagrams.py` runs `--check` in CI (job `docs` of `ci.yml`).

## When to update

After any change in `.github/workflows/`, `.github/actions/` or in a script those workflows call (`aws/scripts/*.py`):

1. Edit `stages.py` (tasks and step names, in execution order) and `scenarios.py`. Read what the called scripts
   really do before writing a task description.
2. Set `asOf` in `scenarios.py` to the date of the change.
3. Run the build, open the page in a browser and look at the changed scenarios, then commit the sources and the page
   together. A change that only moves YAML lines still changes the page (line numbers).

`custom-rules-scan.yml` runs the rules tool of the private `nubesegura-checkov-custom-rules` repository at the commit
pinned in its `RULES_COMMIT`. Its steps are local and checked like the others, but what the tool does is not: when
`RULES_COMMIT` moves, read the rules repository at the new commit and update the tasks of `r_scan` and the scenarios.
`security-scan.yml` is generated from a template of the same repository; the same applies to its stages.

## Rules for the data

- Plain English, no account ids, e-mail addresses, secret values or personal names (the build rejects 12-digit numbers
  and e-mail addresses).
- Stage name at most 28 characters, task label at most 34, at most 9 tasks per stage (split a long job in parts).
- `after` follows the real `needs`; parallel stages use different lanes; matrix runs use `run` and `name`.
- `skip` lists the 0-based tasks whose `if` is false in that scenario (for deploy.yml: what a review-only run or the
  other environment does not do); tasks after `failAt` are shown as skipped unless the task has `always`.
- Required reviewers of the prod environment live in the GitHub environment settings, not in this repository; the
  page does not draw an approval.
