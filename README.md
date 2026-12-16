# Over-engineered simple calculator - container version

A deliberately over-engineered calculator backend that runs on containers: Amazon ECS Fargate for the services and Amazon RDS
for PostgreSQL for the history, built to practice good deployment and operation habits for ECS. The web page, the API host
name, the certificate and the DNS records belong to other repositories; this one publishes its load balancer target in SSM
and serves the API.

## What is here

- Five HTTP services (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`) behind one internet-facing Application Load
  Balancer. The load balancer verifies the Cognito ID token before a request reaches a service.
- A CSV ingestion job: a file dropped in `incoming/` of the ingestion bucket starts one Fargate task through EventBridge.
- A PostgreSQL database (Single-AZ, private). Services use a limited application user whose credential rotates every 3 days;
  the master user is only for administration, migrations and the rotation function.
- A NAT gateway that a scheduler removes from 22:00 to 08:00 (Panama time) to save cost.

The API answers on `/api/v1` (shared by every backend) and `/api/ecs/v1` (its own prefix): `POST /<add|sub|mul|div>` and
`GET /history`. Every method except the CORS preflight needs `Authorization: Bearer <Cognito ID token>`.

## Layout

| Path | Content |
|---|---|
| `aws/src/backend/calculator_core/` | Python package (hexagonal: domain, application, adapters, config), tests and import contracts |
| `aws/src/backend/services/<service>/` | Thin entrypoints of the containers; one `aws/src/backend/Dockerfile` with the build argument `SERVICE` |
| `aws/src/backend/migrations/` | Versioned SQL migrations |
| `aws/src/scheduler/`, `aws/src/rotation/` | Lambda functions: NAT scheduler and database credential rotation |
| `aws/terraform/` | Terraform modules and Terragrunt environments (offline reference) |
| `azure/` | Placeholder for a future Azure port |
| `scripts/` | Diagram builders and their tests |
| `docs/` | [Functional](docs/functional.md), [technical](docs/technical.md), [architecture](docs/architecture.md) (resource inventory) and [decisions](docs/adr/README.md) |

## Checks

From `aws/src/backend/calculator_core` (Python 3.14, dependencies pinned in `requirements*.txt`):

```
ruff check . && ruff format --check .
mypy
PYTHONPATH=src lint-imports
pytest            # PostgreSQL tests run when TEST_DATABASE_URL is set
```

Terraform reference: `terraform fmt -check -recursive`, `terragrunt hcl fmt --check` (from `aws/terraform/environments/`),
`terraform validate` per module and `tflint`.
