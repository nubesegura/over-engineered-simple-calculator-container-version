# ADR 0008: CloudFormation only, two root stacks, guarded change sets

Status: Accepted (2026-12-17). Supersedes the deployment part of [ADR 0007](0007-cloudformation-deploy-terraform-reference.md). Amended 2026-12-22 by [ADR 0009](0009-terraform-offline-reference.md): `dev` can use, and uses, Terraform; this decision still holds for the CloudFormation path and for `prod`. Amended 2026-12-24 by [ADR 0012](0012-four-cloudformation-roots.md): there are now up to four root stacks, and `IAC_TOOL` may be `terraform` in `dev`.

## Context

The infrastructure has slow-changing parts (network, database, key, registry, cluster, cache) and parts that change with every release (load balancer rules, services, ingestion, alarms). Deploying everything as one stack would put the database and the network in every change set, and a nested stack output that is unknown at change set time can make a harmless change look like a replacement.

## Decision

- CloudFormation (SAM for the two Lambda functions) is the only deployed tool; `IAC_TOOL` must be unset or `cloudformation`.
- Two root stacks per environment. The foundation root (`SecurityStack`, `NetworkStack`, `SchedulerStack`, `RegistryStack`, `StorageStack`, `DatabaseStack`, `RotationStack`, `ClusterStack`, `CacheStack`) is deployed first. The app root (`EdgeStack`, `ServicesStack`, `IngestionStack`, `AlarmsStack`) follows once the images are pushed and the migration task has succeeded. Foundation outputs reach the app root as typed parameters read by the deploy script; there are no exports.
- Every change set, of the root and of each nested stack, goes through a guard (`aws/scripts/cfn_guard.py`): additions and in-place modifications pass; removals, replacements and anything it cannot classify refuse the whole change set. A VPC, a subnet or a security group is never removed or replaced. The only exceptions are a closed allow-list (`aws/scripts/guard_allowlist.json`): replacement of an ECS task definition, and the master secret policy of the cluster stack when its only cause is the secret ARN parameter.
- The deploy workflow has three modes: `deploy` (default), `review-only` and `evidence` (dev only); the last two create, check and delete the change sets and execute nothing. The migration task runs between the two roots; the NAT gateway is switched on before the images are pushed.
- Destroy exists for dev only (`Destroy DEV`, mode `plan` by default, `destroy` needs the repository name typed). Order: check that the `ecs` weight is 0, NAT off, empty the ingestion bucket, delete the app root, delete the foundation root, remove dev secrets pending deletion, then a read-only check for leftovers (NAT gateways, Elastic IPs and tagged resources).

## Consequences

Application releases touch only the app root and an unchanged foundation produces an empty change set that is skipped. The guard may refuse a legitimate change that needs a replacement; it is then handled deliberately, never by relaxing the protected types. Prod has no destroy workflow.
