# Over-engineered simple calculator - container version

A deliberately over-engineered calculator backend that runs on containers: Amazon ECS Fargate for the services and Amazon RDS
for PostgreSQL for the history, built to practice good deployment and operation habits for ECS. The web page, the API host
name, the certificate and the DNS records belong to other repositories; this one publishes its load balancer target in SSM
and serves the API.

## Status

- `dev`: deployed with CloudFormation on 2026-12-17, verified end to end, and destroyed with the Destroy DEV workflow on 2026-12-21. Nothing of this repository is running in `dev` now, and `dev` API traffic goes to the `sls` backend (weights kept in shared-resources).
- `prod`: never deployed.
- Next: the following deployment is planned with Terraform and Terragrunt on shared central modules, as a separate spec; the CloudFormation templates here describe what was deployed and verified.

## What is here

- Five HTTP services (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`) behind one internet-facing Application Load
  Balancer. The load balancer verifies the Cognito ID token before a request reaches a service.
- A read cache of calculation results (ElastiCache for Redis, one node) used by the calculation services.
- A CSV ingestion job: a file dropped in `incoming/` of the ingestion bucket starts one Fargate task through EventBridge.
- A PostgreSQL database (Single-AZ, private). Services use a limited application user whose credential rotates every 3 days;
  the master user is only for administration, migrations and the rotation function.
- A one-off migration task, with its own image repository, that applies the SQL migrations before the application stack is deployed.
- A NAT gateway that a scheduler removes from 22:00 to 08:00 (Panama time) to save cost.

The infrastructure is deployed with CloudFormation from two root stacks per environment (foundation, then application) by
GitHub Actions workflows; every change set passes a guard against unexpected replacements. Terraform with Terragrunt
(`aws/terraform/`, cache included) is a second deployment path for `dev` only; the
[resource mapping](docs/iac-resource-mapping.md) relates both definitions. See [technical documentation](docs/technical.md#delivery) and
[ADR 0008](docs/adr/0008-two-root-cloudformation-deployment.md).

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
