# Over-engineered simple calculator - container version

A deliberately over-engineered calculator backend that runs on containers: Amazon ECS Fargate for the services and Amazon RDS
for PostgreSQL for the history, built to practice good deployment and operation habits for ECS. The web page, the API host
name, the certificate and the DNS records belong to other repositories; this one publishes its load balancer target in SSM
and serves the API.

## Status

- `dev`: deployed with Terraform and Terragrunt (13 units, alarms included). The services, the database migration and a CSV ingestion are verified; the cache and an authenticated request are not yet. The application secret does not rotate in `dev` today. `dev` API traffic has not been moved to this backend (weights kept in shared-resources).
- `prod`: never deployed; defined in CloudFormation.
- The Terraform destroy of the Destroy DEV workflow is written but has not been run yet.

## What is here

- Five HTTP services (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`) behind one internet-facing Application Load
  Balancer. The load balancer verifies the Cognito ID token before a request reaches a service.
- A read cache of calculation results (ElastiCache for Redis, one node) used by the calculation services.
- A CSV ingestion job: a file dropped in `incoming/` of the ingestion bucket starts one Fargate task through EventBridge.
- A PostgreSQL database (Single-AZ, private). Services use a limited application user whose credential is designed to rotate every 3 days (off in Terraform `dev` today);
  the master user is only for administration, migrations and the rotation function.
- A one-off migration task, with its own image repository, that applies the SQL migrations before the application is deployed.
- A NAT gateway that a scheduler removes from 22:00 to 08:00 (Panama time) to save cost.

The infrastructure is written twice. `dev` is deployed with Terraform and Terragrunt (`aws/terraform/`) on shared module
blocks; CloudFormation (two root stacks per environment) is the default of the workflows and the definition of `prod`. The
`dev` environment variable `IAC_TOOL` selects the path. See the [resource mapping](docs/iac-resource-mapping.md),
[technical documentation](docs/technical.md#delivery), [ADR 0009](docs/adr/0009-terraform-offline-reference.md) and
[ADR 0010](docs/adr/0010-blocks-components-and-units.md).

Diagrams: [layers](docs/architect_layers.png), [components](docs/architect_components.png), [architecture scenarios](docs/architecture-scenarios.html), [workflows animation](docs/workflows-flow-animation.html), [security groups](docs/security-groups-flow.html) and [HTTP status codes](docs/http-status-codes-flow-animation.html).

The API answers on `/api/v1` (shared by every backend) and `/api/ecs/v1` (its own prefix): `POST /<add|sub|mul|div>` and
`GET /history`. Every method except the CORS preflight needs `Authorization: Bearer <Cognito ID token>`.

## Layout

| Path | Content |
|---|---|
| `aws/src/backend/calculator_core/` | Python package (hexagonal: domain, application, adapters, config), tests and import contracts |
| `aws/src/backend/services/<service>/` | Thin entrypoints of the containers; one `aws/src/backend/Dockerfile` with the build argument `SERVICE` |
| `aws/src/backend/migrations/` | Versioned SQL migrations |
| `aws/src/scheduler/`, `aws/src/rotation/` | Lambda functions: NAT scheduler and database credential rotation |
| `aws/cloudformation/` | Root templates (`root-foundation.yaml`, `root-app.yaml`), nested templates, stack registry and parameter files per environment |
| `aws/scripts/` | Deploy, destroy, change set guard, image and smoke test scripts, with their tests |
| `aws/terraform/` | Terraform components and Terragrunt units of `dev`, on the shared module blocks |
| `.github/workflows/` | CI, security scan, custom rules scan, deploy and destroy workflows |
| `azure/` | Placeholder for a future Azure port |
| `scripts/` | Diagram builders, CI helper scripts and their tests |
| `docs/` | [Functional](docs/functional.md), [technical](docs/technical.md), [architecture](docs/architecture.md) (resource inventory) and [decisions](docs/adr/README.md) |

## Checks

From `aws/src/backend/calculator_core` (Python 3.14, dependencies pinned in `requirements*.txt`):

```
ruff check . && ruff format --check .
mypy
PYTHONPATH=src lint-imports
pytest            # PostgreSQL tests run when TEST_DATABASE_URL is set
```

Deploy scripts and templates: from `aws/scripts`, `ruff check . && ruff format --check .`, `mypy .` and `pytest`; from the
repository root `cfn-lint` on the templates.

Terraform: `terraform fmt -check -recursive`, `terragrunt hcl fmt --check` (from `aws/terraform/environments/`),
`terraform validate` per component and `tflint`.
