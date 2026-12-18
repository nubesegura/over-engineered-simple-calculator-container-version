# ADR 0009: Terraform kept as an offline validated reference

Status: Accepted (2026-12-17). Supersedes the Terraform part of [ADR 0007](0007-cloudformation-deploy-terraform-reference.md).

## Context

Terraform and Terragrunt definitions of the infrastructure were written to compare both tools on a real workload. The deployed definition is CloudFormation ([ADR 0008](0008-two-root-cloudformation-deployment.md)).

## Decision

`aws/terraform/` is an offline reference: the continuous integration runs `terraform fmt`, `terragrunt hcl fmt`, mandatory tag and state checks, `terraform validate` and `tflint` on every module, and nothing is planned or applied from this repository. The reference has no cache module; the ElastiCache resources exist only in CloudFormation. Names and tags of the shared resources match the CloudFormation definition.

## Consequences

The Terraform tree describes the infrastructure without the cache and is not evidence of a working deployment. A later specification can add the cache module and turn the reference into a deployable path.
