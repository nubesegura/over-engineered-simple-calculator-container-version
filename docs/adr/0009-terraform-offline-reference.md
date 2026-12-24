# ADR 0009: Terraform and Terragrunt deploy dev; started as an offline reference

Status: Accepted (2026-12-17), amended 2026-12-22 and, on unit count, rotation and destroy, by [ADR 0011](0011-data-store-switch-and-night-stop.md). Supersedes the Terraform part of [ADR 0007](0007-cloudformation-deploy-terraform-reference.md).

## Context

Terraform and Terragrunt definitions of the infrastructure were written to compare both tools on a real workload, while CloudFormation was the deployed definition ([ADR 0008](0008-two-root-cloudformation-deployment.md)). At first they were an offline reference: the continuous integration checked them and nothing was planned or applied. After the CloudFormation `dev` environment was destroyed (2026-12-21), the next `dev` deployment was to use Terraform on shared central modules.

## Decision

- `dev` is deployed with Terraform and Terragrunt: 13 units, applied one at a time by the Deploy DEV workflow when the `dev` environment variable `IAC_TOOL` is `terraform`.
- CloudFormation stays as the default value of `IAC_TOOL` and as the only definition of `prod`.
- Both definitions use the same resource names and tags.
- The offline checks remain: `terraform fmt`, `terragrunt hcl fmt`, mandatory tag and state checks, block source pins, `terraform validate` and `tflint`.

## Consequences

Two definitions must be kept in step; the [resource mapping](../iac-resource-mapping.md) records the correspondence and the differences, among them that the application secret does not rotate in Terraform `dev` today. An environment is deployed with one tool at a time. The Terraform destroy of Destroy DEV is written and has not been run yet.
