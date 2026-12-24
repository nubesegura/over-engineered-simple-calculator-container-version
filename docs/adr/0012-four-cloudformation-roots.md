# ADR 0012: Four CloudFormation root stacks and a kept history

Status: Accepted (2026-12-24). Amends [ADR 0008](0008-two-root-cloudformation-deployment.md). Built and tested offline,
never deployed.

## Context

CloudFormation must give the same result as Terraform in `dev` ([ADR 0011](0011-data-store-switch-and-night-stop.md)): two
stores, a history that survives, a night stop and two destroy scopes. Optional parts inside the foundation stack would make
every switch delete resources in an ordinary deploy, against the change set guard.

## Decision

- Four root stacks in `dev`, three in `prod`, deployed in this order: `history` (`dev`; table, key, alias), `foundation`,
  `postgres` (database and its alarms, rotation, migration, cache; absent with `dynamodb`) and `app`. Values pass as
  parameters read by the deploy script; there are no exports, so the postgres stack can be deleted on its own.
- The history resources are retained (`RetainExceptOnCreate`; `UpdateReplacePolicy: Retain`) and no workflow deletes their
  stack. Both tools use the same names, so only one owns them: the deploy stops when the other does, and moving them is a
  manual [procedure](../technical.md#runbook-move-the-history-table-and-key-between-tools), not run yet.
- Decision D1, `dev` only: the environment key gives EventBridge a separate statement without the `aws:SourceAccount`
  condition, as Terraform does, because AWS does not document that condition as supported for EventBridge publishing to an
  encrypted topic. The topic policy still limits who publishes. Delivery is not proven on CloudFormation.
- The `prod` key statement is unchanged. **Before the first `prod` deploy, the owner decides how EventBridge publishes to the
  encrypted topic there** (the `dev` statement, or an execution role on the topic targets).

## Consequences

A switch changes only the app stack, plus creating the postgres stack when going back. CloudFormation would allow deleting the
postgres stack while the app uses it, so the destroy script checks it first. The stack policies of the database and rotation
resources move to the postgres root, and an earlier rehearsal of the prod policies is void. The first CloudFormation deploy of
this layout is also its first real test.
