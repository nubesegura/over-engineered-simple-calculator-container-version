# ADR 0009: Terraform kept as an offline validated reference

Status: Accepted (2026-12-17). Supersedes the Terraform part of [ADR 0007](0007-cloudformation-deploy-terraform-reference.md).

## Context

Terraform and Terragrunt definitions of the infrastructure were written to compare both tools on a real workload. The deployed definition is CloudFormation ([ADR 0008](0008-two-root-cloudformation-deployment.md)).

## Decision

`aws/terraform/` is an offline reference: the continuous integration runs `terraform fmt`, `terragrunt hcl fmt`, mandatory tag and state checks, `terraform validate` and `tflint` on every module, and nothing is planned or applied from this repository. Names and tags of the shared resources match the CloudFormation definition.

## Consequences

The offline checks are not evidence of a working deployment.

Update: the Terraform tree now has a cache module, and `dev` can be deployed with Terraform and Terragrunt (see [architecture](../architecture.md)).
