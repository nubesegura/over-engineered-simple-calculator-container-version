# Over-engineered simple calculator - container version

A deliberately over-engineered calculator backend that runs on containers: Amazon ECS Fargate for the services and Amazon RDS
for PostgreSQL or Amazon DynamoDB for the history, built to practice good deployment and operation habits for ECS. The web page, the API host
name, the certificate and the DNS records belong to other repositories; this one publishes its load balancer target in SSM
and serves the API.

## Status

- `dev`: deployed with Terraform and Terragrunt with `DATA_STORE=dynamodb`. The services (401 without a token) and a CSV ingestion of 10,000 rows sent twice without duplicates are verified. `dev` API traffic has not been moved to this backend (weights kept in shared-resources).
- Not proven yet: the first night stop (evening of 2026-12-24), calls with a real user, and the return to PostgreSQL and Redis with this version.
- CloudFormation: four root stacks in `dev`, three in `prod`; built and tested offline, **never deployed** in this version.
- `prod`: never deployed; defined in CloudFormation.

## What is here

- Five HTTP services (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`) behind one internet-facing Application Load
  Balancer. The load balancer verifies the Cognito ID token before a request reaches a service.
- A history store chosen by `DATA_STORE`: PostgreSQL (default), with a read cache of results (ElastiCache for Redis, one node), or DynamoDB without cache (`dev` only). See the [runbook](docs/technical.md#runbook-return-to-postgresql-and-redis-and-back-to-dynamodb) to change between them.
- A CSV ingestion job: a file dropped in `incoming/` of the ingestion bucket starts one Fargate task through EventBridge.
- With PostgreSQL: a private Single-AZ database. Services use a limited application user whose credential rotates every 3 days; the
  master user is only for administration, migrations and the rotation function. A one-off migration task, with its own image
  repository, applies the SQL migrations before the application is deployed.
- With DynamoDB: a table with its own key, kept when `dev` is destroyed.
- A NAT gateway that a scheduler removes from 22:00 to 08:00 (Panama time) and, in `dev`, services stopped from 21:50 to 08:15, to save cost.

The infrastructure is written twice. `dev` is deployed with Terraform and Terragrunt (`aws/terraform/`) on shared module
blocks; CloudFormation (root stacks: history in `dev`, foundation, postgres and app) is the default of the workflows and the definition of `prod`. The
`dev` environment variable `IAC_TOOL` selects the path. See the [resource mapping](docs/iac-resource-mapping.md),
[technical documentation](docs/technical.md#delivery), [ADR 0009](docs/adr/0009-terraform-offline-reference.md),
[ADR 0010](docs/adr/0010-blocks-components-and-units.md), [ADR 0011](docs/adr/0011-data-store-switch-and-night-stop.md) and
[ADR 0012](docs/adr/0012-four-cloudformation-roots.md).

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
| `aws/cloudformation/` | Root templates (`root-history.yaml`, `root-foundation.yaml`, `root-postgres.yaml`, `root-app.yaml`), nested templates, stack registry and parameter files per environment |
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
