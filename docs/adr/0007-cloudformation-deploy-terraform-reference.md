# ADR 0007: CloudFormation deployment, Terraform reference

Status: Superseded by [ADR 0008](0008-two-root-cloudformation-deployment.md) (deployment) and [ADR 0009](0009-terraform-offline-reference.md) (Terraform reference)

## Context

The deployed infrastructure is described with CloudFormation (SAM for the two Lambda functions) as one foundation root stack and one application root stack with nested stacks. The Terraform and Terragrunt definition of the same resources is kept in `aws/terraform/` to compare both tools on a real workload.

## Decision

- CloudFormation is the only deployed tool. The Terraform code is checked offline (format, validate, lint) and is never applied from this repository.
- Both definitions use the same resource names and tags.
- Nested templates and Lambda code are packaged with `sam package` to the account artifacts bucket; every change set is guarded against unexpected replacements and deletions.

## Consequences

Two definitions of the same infrastructure must be kept in step, and offline checks cover the Terraform side. Some Terraform behaviors have no CloudFormation equivalent (the VPC default security group, the bucket `force_destroy`, the secret recovery window, the NAT function invocations); they are covered by pipeline steps or documented differences.
