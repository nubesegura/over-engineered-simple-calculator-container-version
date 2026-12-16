# Architecture scenarios page generator

Sources of `docs/architecture-scenarios.html`, the offline page that animates what is built today: the API request
with the cache, the CSV ingestion, the rejected requests, internal failures and alarms, task replacement and
rollback, the NAT schedule with the secret rotation, a release, and the CloudFormation stacks with a table of every
resource of the templates.

| File | What it holds |
|---|---|
| `layout.py` | Canvas size, the shared zones (other repositories, AWS account, VPC, public and private subnets, ECS cluster) and the slots where nodes may sit. |
| `scenes.py` | Nodes, edges and steps of scenes 1 to 7. Each node and edge belongs to one scene; the build hides the others. |
| `stacks.py` | Stacks scene (placement, step texts) and the purpose of every resource of every template, with the node that shows it. |
| `icons/` | Official AWS Architecture Icons, copied byte for byte from the icon registry; file name = registry key. Never edit, recolour or crop them. |
| `engine.html` | The scenario animation engine (layout, playback, themes, resource table). Vendored as is; the data is injected. |
| `build.py` | Checks the data against `templates/stacks.json` and the templates, and writes the page. |

## Regenerate

From the repository root, with PyYAML installed (it comes with cfn-lint and the SAM CLI):

```bash
python scripts/diagrams/architecture/build.py          # writes docs/architecture-scenarios.html
python scripts/diagrams/architecture/build.py --check  # exit 1 if the committed page differs from what the sources give
```

The output is deterministic. The build fails (and writes nothing) when a template resource has no row in `stacks.py`
(`Fn::ForEach` loops are expanded first) or a row names a resource that no longer exists, when a stack imports from
a stack deployed after it, when a step names a node or edge of another scene, when a scene passes 14 nodes or 9
steps, when a box text does not fit, when an icon file is missing or unused, or when the data holds a 12-digit
number, an e-mail address or an ARN with an account. The imports drawn in the Stacks scene are read from the
`Fn::ImportValue` names of the templates. `scripts/tests/test_diagrams.py` runs `--check` in CI.

## When to update

- A resource added, removed or renamed in `templates/`: the build fails until `stacks.py` describes it.
- A change in `src/`, the deploy workflows or `scripts/cfn_deploy.py`: read the changed code and update the captions
  in `scenes.py`. The build cannot check prose.
- Set `AS_OF` in `build.py` to the date of the change, run the build, open the page in a browser, look at the changed
  scenes (light and dark), then commit the sources and the page together.

## Rules for the data

- Draw only what the code says. A claim that is only in documentation, or only in another repository, stays out or is
  marked as such (the deploy role is "not in repo"; the owner of the shared DNS record is named as the sources
  disagree).
- The stacks are the CloudFormation path (`IAC_TOOL=cloudformation`); the Terraform path builds the same resources
  in 12 Terragrunt units, without the cache.
- Plain English; at most two or three sentences per step; one idea per step.
- No account ids, e-mail addresses, ARNs with account numbers, IP addresses or secret values: use `<env>` and
  `<account-id>` placeholders.
- New icon: `python <diagram-standards skill>/scripts/icons.py path <key> --cloud aws`, copy that file to
  `icons/<key>.svg`. GitHub has no official AWS icon: a generic AWS icon is used and named in the node detail.
