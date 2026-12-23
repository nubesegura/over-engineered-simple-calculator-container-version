# ADR 0010: Terraform in three layers: blocks, components and units

Status: Accepted (2026-12-22)

## Context

The same kinds of resources are needed by several repositories, and each environment needs its own values and its own state without copying resource code.

## Decision

- **Blocks** live in the shared repository `nubesegura-terraform-modules`, one per kind of resource. A component references a block by release tag (`?ref=vX.Y.Z`); the tag and its commit are recorded in `aws/terraform/block-pins.txt` and the continuous integration fails when they differ.
- **Components** (`aws/terraform/components/`) compose blocks, plus the few plain resources no block covers, into one capability of this application, named after the matching CloudFormation nested stack.
- **Units** (`aws/terraform/environments/dev/<name>/`) are the Terragrunt instances of the components. Shared wiring is in `environments/common/<name>.hcl`, every environment value in `environments/dev/env.hcl`, and state and provider settings in `environments/root.hcl`. Each unit has its own state and receives values from other units only through `dependency` blocks.

## Consequences

A change inside a block needs a release of the modules repository before it can be pinned here. Units are planned and applied in a fixed order, listed in the workflows, never with `run --all`. A new unit must be added to the deploy and destroy lists.
