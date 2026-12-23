# Technical documentation

## Stack

- Python 3.14, Starlette 1.7 and Uvicorn, psycopg 3 with `psycopg-pool`, boto3, `cryptography`. Versions are pinned in `aws/src/backend/calculator_core/requirements*.txt`.
- Hexagonal package `aws/src/backend/calculator_core/` (`domain`, `application` use cases and ports, `adapters` inbound and outbound, `config`). The import contracts (`.importlinter`) keep the layers apart.
- One image definition, `aws/src/backend/Dockerfile`, with the build argument `SERVICE` (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`, `ingest`, `migrate`); base `python:3.14-slim-trixie` pinned by digest, arm64, non-root user (10001), code read-only with `/tmp` as the only writable volume.
- Infrastructure, written twice: Terraform with Terragrunt in `aws/terraform/` (`components/` on the shared module blocks, `environments/` with `common/` and `dev/`), which deploys `dev`; and CloudFormation in `aws/cloudformation/`, two root stacks with nested stacks, which is the definition of `prod` ([ADR 0008](adr/0008-two-root-cloudformation-deployment.md), [ADR 0009](adr/0009-terraform-offline-reference.md), [ADR 0010](adr/0010-blocks-components-and-units.md)). `azure/` is a placeholder. Region `us-east-2`, one AWS account per environment. The resource inventory is in [architecture.md](architecture.md) and the correspondence between both definitions in the [resource mapping](iac-resource-mapping.md).

Decisions: [adr/](adr/README.md).

## Deployment status

`dev` runs the 13 Terraform units, deployed by the Deploy DEV workflow. Verified there: the services behind the load balancer (401 without a token, preflight, healthy targets), the migration task, the alarms and one CSV ingestion. Not yet verified on this deployment: the cache and an authenticated request. The CloudFormation version was deployed to `dev` on 2026-12-17, verified (including an authenticated request and the destroy flow) and destroyed on 2026-12-21. `prod` has never been deployed: its parameter file, stack policies and gates exist but are untested against a real account.

## Services

Each HTTP service mounts only its routes under `/api/v1` and `/api/ecs/v1`, plus `/health`, and listens on TCP 8443 over HTTPS with a throwaway self-signed certificate generated at start (`adapters/inbound/self_signed_tls.py`, written under `TLS_DIRECTORY`; [ADR 0005](adr/0005-self-signed-target-certificates.md)). Cross-cutting behavior (correlation id, CORS headers on every response, error shape) is one ASGI middleware. A service fails fast when a required setting is missing, except with `ENVIRONMENT=local`.

Environment variables of the HTTP services: `ENVIRONMENT`, `SERVICE_NAME`, `APP_SECRET_ARN`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `ALERT_TOPIC_ARN`, `CORS_ALLOWED_ORIGIN`, `TLS_DIRECTORY`, `REDIS_HOST`, `REDIS_PORT`, `REDIS_TLS`. The ingest job needs `INGEST_BUCKET` and `INGEST_KEY` (set by the EventBridge target). The migrate task uses `MASTER_SECRET_ARN`, `APP_SECRET_ARN`, `DB_HOST`, `DB_PORT`, `DB_NAME` and `MIGRATIONS_DIRECTORY`.

## Database

PostgreSQL 17 on RDS (`db.t4g.micro`, gp3 20 GB, Single-AZ, CMK, `rds.force_ssl=1`, private subnets). Schema through versioned SQL in `aws/src/backend/migrations/` (`0001_create_calculations.sql`, `0002_application_role.sql`), applied by the `migrate` task from the pipeline; services never change the schema.

Identities: the master user (`calcadmin`, secret managed by RDS, rotated every 3 days) is read only by the migrate task, the rotation function and account administrators (secret policy). Services and the ingest job use `calc_app`, a login user that belongs to the group role `calc_app_rw` (select and insert on `calculations`). Its secret `sm-useast2-oecalc-ecs-app-<env>` is designed to rotate every 3 days with the alternating-user strategy through `aws/src/rotation/` (a Lambda in the private subnets); in Terraform `dev` the rotation schedule is off (`rotation_enabled = false`), so the application secret does not rotate today. Clients keep a pool and reconnect with the current secret version when a new connection is rejected. See [ADR 0004](adr/0004-alternating-user-rotation.md).

## Edge

The ALB listens on 443 (policy `ELBSecurityPolicy-TLS13-1-2-2021-06`, certificate read from SSM `/oecalc/<env>/api-certificate-arn`, published by shared-resources). The default action is a JSON 404. Per service there are two listener rules: a preflight rule (method `OPTIONS`, no token; priorities 10 to 50) and a token rule (priorities 110 to 150) whose first action is `jwt-validation` (issuer, JWKS of the pool, `aud`, `token_use`) and second a forward. HTTP 80 redirects to HTTPS. Target groups use HTTPS to the task port with a `/health` check.

The load balancer security group needs egress TCP 443 (egress rule of `AlbSecurityGroup` in the network nested stack; `alb_jwks` in the Terraform network component) to download the JWKS; without it the rule returns a 500 produced by the load balancer (`JWKSRequestTimeout`). See [ADR 0002](adr/0002-token-validation-at-the-load-balancer.md).

In `prod` the shared regional WAF ACL (`WAF_ACL_ARN`) is associated. The edge stack or unit publishes `/oecalc/<env>/api-backends/ecs/dns-name` and `/oecalc/<env>/api-backends/ecs/hosted-zone-id` for shared-resources.

## Network and the NAT schedule

Two public and two private subnets, an S3 gateway endpoint and one NAT gateway in AZ a. The scheduler nested stack holds an EventBridge Scheduler pair (`cron(0 22 * * ? *)` off, `cron(0 8 * * ? *)` on, `America/Panama`) that invokes a Lambda (`aws/src/scheduler/`) which creates or deletes the NAT gateway and the private default route, idempotently; the Elastic IP stays. The deployment tooling invokes it at create (NAT on) and at delete (NAT off), so the infrastructure definition never owns the NAT. The deploy script also switches the NAT on before it pushes the images. The schedules are enabled in `dev` and disabled in `prod` (parameter `NatScheduleEnabled`). The dev environment is deployed for a limited window (up to 36 hours) and then destroyed, and the deploy refuses to start within 75 minutes before the nightly NAT off time. Errors raise an alarm. See [ADR 0003](adr/0003-scheduled-nat-gateway.md).

## Cache

The calculation use case reads a result cache before computing: key `calc:global:<operation>:<a>:<b>` (operands normalized, so `2.0` and `2` share a key), TTL 3600 seconds, written only on a miss. The adapter (`adapters/outbound/redis_cache.py`) is built when `REDIS_HOST` is set (`REDIS_PORT`, default 6379, and `REDIS_TLS`, default true); without it an in-memory cache is used. The calculation is always saved to the database, hit or not. The cache holds derived data only. Infrastructure: one `cache.t4g.micro` Redis OSS node in the private subnets (`CacheStack` of the foundation root), encrypted at rest and in transit, reachable on 6379 only from the services security group. The services receive `REDIS_HOST` and `REDIS_PORT` from the foundation outputs (CloudFormation) or from the cache unit (Terraform).

## Migration task and images

Seven images come from one Dockerfile: `calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`, `ingest` (tag = commit SHA) and `migrate` (tag `migrate-<content hash>` of the SQL files, the runner and the Dockerfile). Each has its own ECR repository (`RegistryStack`), immutable tags and a lifecycle policy; the migration image goes to its own repository so a change confined to the application leaves the foundation change set empty. The migration task definition belongs to the foundation (`ClusterStack`, or the `cluster` unit); the deploy script runs it once per deploy after the images are pushed and stops on a non-zero exit code. The role migration creates the `calc_app` user without a password and the migrate task then sets its password from the application secret, so the first credential exists before the services start; afterwards the rotation function manages it, where rotation is on. On the Terraform path that first value is written by `aws/scripts/secret_seed.py` before the migration.

## Delivery

Workflows in `.github/workflows/`:

| Workflow | Trigger | Purpose |
|---|---|---|
| `ci.yml` | pull requests to `develop` and `main`; called by the deploy workflows | Jobs `governance` (no sensitive or ignored tracked files, architecture document present), `actionlint`, `docs` (ruff and pytest of the diagram builders), `aws-ci`, `azure-ci` |
| `aws-ci.yml` | called by `ci.yml` | `python-backend` (ruff, mypy strict, import linter, pytest with coverage of at least 85 % against PostgreSQL 17), `python-lambdas`, `iac` (Terraform format, tags, state, block source pins, validate, tflint), `cloudformation` (cfn-lint, SAM validate, Checkov informational, parameter tags), `identifiers` (no account ids or account ARNs in versioned files), `scripts` (ruff, mypy, pytest of `aws/scripts` and the templates) |
| `azure-ci.yml` | called by `ci.yml` | Checks that the placeholder folder exists |
| `security-scan.yml` | pull requests and pushes to `develop` and `main`, weekly, manual | Drift of the shared scan files against the template, pip-audit, Snyk when configured, gitleaks, Dependabot coverage |
| `custom-rules-scan.yml` | pushes and pull requests to `develop` and `main` | Organization custom Checkov rules, pinned commit, controls of the target environment (`develop` is dev, `main` is prod); only these rules block |
| `deploy-dev.yml`, `deploy-prod.yml` | push to `develop` / `main` (only when the repository variable `DEPLOY_ON_PUSH` is `true`) or manual | Run `ci.yml`, then the reusable `deploy.yml` with the GitHub environment of the same name |
| `deploy.yml` | called | Build, front checks, deploy (CloudFormation or Terraform), smoke test |
| `destroy-dev.yml` | manual, from `develop` | Plan or destroy dev (CloudFormation or Terraform) |

### The two deploy paths of dev

The variable `IAC_TOOL` of the GitHub environment selects the path of `deploy.yml` and `destroy-dev.yml`: unset or `cloudformation` (default), or `terraform`, which is accepted for `dev` only; any other value fails the job. `dev` currently uses `terraform`. The two paths create resources with the same names, so an environment is deployed with one of them at a time.

On both paths the job builds the functions with SAM (`cfn_build.py`) and the arm64 images (`images.py build`) before it has AWS credentials, then assumes the deploy role through OIDC and runs the front checks (`front_checks.py`: account, permissions boundary, issued certificate, Cognito values present, the start-time window of dev, prod gates; on CloudFormation also that the reserved names are free). Both end with `smoke_test.py`, which checks through the load balancer, without depending on public DNS, that a request without a token answers 401 and that a preflight carries the CORS header. Scripts print no identifiers: values read from AWS are masked before any line is written.

**CloudFormation** (`cfn_deploy.py deploy`):

1. Package (`cfn_package.py`, nested templates verified by SHA-256 against what was uploaded) and create the foundation change set; guard; execute (skipped when empty).
2. Lock the default security group of the VPC.
3. Read the foundation outputs, mask them, switch the NAT on, push the images (`images.py push`), run the migration task.
4. Create the app change set with the foundation outputs as typed parameters; guard; execute.
5. Prod only: termination protection and stack policies on both roots and selected nested stacks.

Modes `review-only` and `evidence` stop after the change sets.

**Terraform and Terragrunt** (dev):

1. Zip the two helper functions from the `sam build` output and compute the migration image tag.
2. Foundation units, one by one: `network`, `security`, `nat-scheduler`, `registry`, `storage`, `database`, `db-rotation`, `cluster`, `cache`. For each the action `tf-units` saves a plan, checks it (a delete, a replacement other than a task definition revision, or a removal from the state stops the run), applies exactly that plan and reads its outputs. It never uses `run --all`.
3. Write the first value of the application secret if it has none (`secret_seed.py`).
4. Switch the NAT on, push the images and run the migration task (`cfn_deploy.py deploy --env dev --tf-outputs`).
5. App units, the same way: `edge`, `services`, `ingestion`, `alarms`.

Mode `review-only` plans the 13 units and applies nothing; mode `evidence` exists for CloudFormation only. The state bucket belongs to the account baseline and is never created by a run.

### Destroy DEV

Manual, from `develop`, `dev` only. Mode `plan` is the default; mode `destroy` needs the repository name typed and is refused from 07:00 to 08:20 (Panama time), when the morning schedule would create the NAT gateway again.

- CloudFormation: `cfn_destroy.py` (order in [ADR 0008](adr/0008-two-root-cloudformation-deployment.md)).
- Terraform: check that the `ecs` weight is 0, NAT off, then a destroy plan per unit that may only delete, in reverse order (`alarms` to `cluster` and `cache`, then `database` to `network`), deregistration of the task definition revisions and removal of dev secrets pending deletion. **This Terraform path is written but has not been run yet**, so it is not proven.

Both paths finish a `destroy` with `post_destroy_check.py`, which looks for NAT gateways, Elastic IPs and any tagged resource that remains.

Configuration of each GitHub environment (`dev`, `prod`): secrets `ROLE_ARN`, `AWS_ACCOUNT_ID`, `SUPPORT_EMAIL`; variables `AWS_REGION`, `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID`, `IAC_TOOL`. Repository variables: `DEPLOY_ON_PUSH`, `RUN_CI_ON_GITHUB`. Values per environment are in `aws/cloudformation/parameters/<env>-us-east-2.json` and, for Terraform, in `aws/terraform/environments/dev/env.hcl`.

## Logs of the operation

The HTTP app and the ingestion job write structured JSON logs (the formatter adds `correlation_id` and `sub`; for an exception it emits the type and the frames, not the message, by design). `/health` writes nothing (the load balancer calls it all the time); the existing access log is unchanged.

| Level | Message | When |
|---|---|---|
| INFO | `Request received: method=%s path=%s request_id=%s body=%r` (`query=%r` for history) | Every API request; body and query cut at 2000 characters and written with `%r` (newlines and control characters are escaped); a body that is too large is not read (`body=<not read: too large>`) |
| INFO | `Response sent: status=%d request_id=%s body=%s` | Every API response, body cut at 2000 characters |
| WARNING | `Request rejected: code=%s reason=%s request_id=%s received=%r` | Invalid JSON, missing field, non-numeric operand, division by zero, invalid query, body too large |
| ERROR | `Internal error while processing the request: method=%s path=%s request_id=%s` (with stack trace) | Unexpected error; the client still receives the generic 500 |
| INFO | `Ingestion started: bucket=%r key=%r size_bytes=%d` | Start of the ingestion job (one `head_object`, covered by the existing `s3:GetObject`) |
| INFO / ERROR | `Ingestion finished: bucket=%r key=%r rows_read=%d rows_accepted=%d rows_rejected=%d file_rejected=%s reasons=[...]` | End of the job; at most 10 reasons (`line N: reason`); ERROR when the whole file was rejected |
| ERROR | `Ingestion failed: bucket=%r key=%r error_type=%s` (with stack trace) | Infrastructure failure of the job |

Never logged: request headers, the `Authorization` value and tokens (a test with a real-looking JWT asserts it). The request body is logged (up to 2000 characters) and kept as long as the log group retention; today it holds only two numbers and the API needs a Cognito token. The backend name is `BACKEND_NAME` in `config/settings.py` and reaches `HttpAppConfig` from the HTTP service entrypoint; only the calculation response carries `backend` (`calculation_response_to_json`), history items use `calculation_to_json`.

## Local checks

From `aws/src/backend/calculator_core`: `ruff check . && ruff format --check .`, `mypy`, `PYTHONPATH=src lint-imports`, `pytest` (PostgreSQL tests run when `TEST_DATABASE_URL` is set). Deploy scripts and templates (from `aws/scripts`): `ruff check . && ruff format --check .`, `mypy .`, `pytest`. Templates (from the repository root): `cfn-lint` and `sam validate --lint`. Terraform (from the repository root): `terraform fmt -check -recursive aws/terraform`, `terragrunt hcl fmt --check` (from `aws/terraform/environments/`), `python aws/scripts/block_pins.py`, `terraform validate` per component and `tflint`.

## Operational lessons

- A change of a force-new attribute (for example a security group `description`) on a resource in use makes the deployment delete its rules and fail with `DependencyViolation`. Review the change set for replacements before executing it.
- Security group names cannot start with `sg-`: the acronym is `sgp`.
- Terragrunt copies only the source folder of a unit: each unit takes `aws/terraform//components/<name>` and its packages are passed as inputs.
