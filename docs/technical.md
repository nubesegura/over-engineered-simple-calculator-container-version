# Technical documentation

## Stack

- Python 3.14, Starlette 1.7 and Uvicorn, psycopg 3 with `psycopg-pool`, boto3, `cryptography`. Versions are pinned in `aws/src/backend/calculator_core/requirements*.txt`.
- Hexagonal package `aws/src/backend/calculator_core/` (`domain`, `application` use cases and ports, `adapters` inbound and outbound, `config`). The import contracts (`.importlinter`) keep the layers apart.
- One image definition, `aws/src/backend/Dockerfile`, with the build argument `SERVICE` (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`, `ingest`, `migrate`); base `python:3.14-slim-trixie` pinned by digest, arm64, non-root user (10001), code read-only with `/tmp` as the only writable volume.
- Infrastructure, written twice: Terraform with Terragrunt in `aws/terraform/` (`components/` on the shared module blocks, `environments/` with `common/` and `dev/`), which deploys `dev`; and CloudFormation in `aws/cloudformation/`, root stacks with nested stacks (four in `dev`, three in `prod`), which is the definition of `prod` ([ADR 0008](adr/0008-two-root-cloudformation-deployment.md), [ADR 0009](adr/0009-terraform-offline-reference.md), [ADR 0010](adr/0010-blocks-components-and-units.md), [ADR 0012](adr/0012-four-cloudformation-roots.md)). `azure/` is a placeholder. Region `us-east-2`, one AWS account per environment. The resource inventory is in [architecture.md](architecture.md) and the correspondence between both definitions in the [resource mapping](iac-resource-mapping.md).

Decisions: [adr/](adr/README.md).

## Deployment status

`dev` runs on Terraform with `DATA_STORE=dynamodb`, deployed on 2026-12-23 by the Deploy DEV workflow (18 minutes, measured once). Verified there: the five services healthy behind the load balancer (401 without a token), no database, cache or rotation resource, the table, its key and the gateway endpoint, the schedules and the mute rule as configured, and the ingestion of a 10,000-row file sent twice (10,000 history rows, no duplicate). Not proven yet:

- The night stop: the first run is on the evening of 2026-12-24.
- Calls with a real user (the four operations and the history).
- The return to PostgreSQL with this version, including the rotation schedule of the application secret and the cache.

The Terraform destroy of Destroy DEV ran once before this deploy (40 minutes, nothing left), on the layout without the data store switch; the two destroy scopes of this version have not been run. Everything of CloudFormation in this version (the four root stacks, the data store switch, the night stop) is built and tested offline and has **never been deployed**. The earlier two-root CloudFormation version ran in `dev` from 2026-12-17 to 2026-12-21. `prod` has never been deployed.

## Data stores

`DATA_STORE` selects where the history lives: `postgres` (default) or `dynamodb` (`dev` only). Both pass the same repository contract tests, and the API does not change.

| | `postgres` | `dynamodb` |
|---|---|---|
| History | RDS for PostgreSQL ([Database](#database)) | Table `tb-useast2-oecalc-ecs-history-dev` |
| Result cache | Redis ([Cache](#cache)) | None: `X-Cache: BYPASS` |
| Secret, migration task, rotation | Yes | No |
| Task role on the store | Read the application secret | `dynamodb:PutItem` (calculation services and ingest) or `dynamodb:Query` (history), and `kms:Decrypt` on the table key through DynamoDB |
| Settings of the containers | `APP_SECRET_ARN`, `DB_*`, `REDIS_*` | `DATA_STORE`, `HISTORY_TABLE_NAME`, `AWS_ACCOUNT_ID_ENDPOINT_MODE=disabled` |

The table is on demand, with partition key `pk` and sort key `sk`, no index, stream or TTL, its own customer managed key, point-in-time recovery of 35 days and deletion protection. A save is one transaction of an id marker (`ID#<id>`) and a history row (`HISTORY`, `<time>#<id>`), so a repeated `calculation_id` keeps one row; the history is a strongly consistent query, newest first. Traffic goes through a DynamoDB gateway endpoint, not the NAT. The table exists in `dev` in both modes and no destroy removes it. See [ADR 0011](adr/0011-data-store-switch-and-night-stop.md).

## Services

Each HTTP service mounts only its routes under `/api/v1` and `/api/ecs/v1`, plus `/health`, and listens on TCP 8443 over HTTPS with a throwaway self-signed certificate generated at start (`adapters/inbound/self_signed_tls.py`, written under `TLS_DIRECTORY`; [ADR 0005](adr/0005-self-signed-target-certificates.md)). Cross-cutting behavior (correlation id, CORS headers on every response, error shape) is one ASGI middleware. A service fails fast when a required setting is missing, except with `ENVIRONMENT=local`.

Environment variables of the HTTP services: `ENVIRONMENT`, `SERVICE_NAME`, `ALERT_TOPIC_ARN`, `CORS_ALLOWED_ORIGIN`, `TLS_DIRECTORY`; with `postgres`, `APP_SECRET_ARN`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `REDIS_HOST`, `REDIS_PORT`, `REDIS_TLS`; with `dynamodb`, `DATA_STORE`, `HISTORY_TABLE_NAME`, `AWS_ACCOUNT_ID_ENDPOINT_MODE`. The ingest job needs `INGEST_BUCKET` and `INGEST_KEY` (set by the EventBridge target). The migrate task (`postgres` only) uses `MASTER_SECRET_ARN`, `APP_SECRET_ARN`, `DB_HOST`, `DB_PORT`, `DB_NAME` and `MIGRATIONS_DIRECTORY`.

## Database

With `DATA_STORE=postgres`. PostgreSQL 17 on RDS (`db.t4g.micro`, gp3 20 GB, Single-AZ, CMK, `rds.force_ssl=1`, private subnets). Schema through versioned SQL in `aws/src/backend/migrations/` (`0001_create_calculations.sql`, `0002_application_role.sql`), applied by the `migrate` task from the pipeline; services never change the schema.

Identities: the master user (`calcadmin`, secret managed by RDS, rotated every 3 days) is read only by the migrate task, the rotation function and account administrators (secret policy). Services and the ingest job use `calc_app`, a login user that belongs to the group role `calc_app_rw` (select and insert on `calculations`). Its secret `sm-useast2-oecalc-ecs-app-<env>` is designed to rotate every 3 days with the alternating-user strategy through `aws/src/rotation/` (a Lambda in the private subnets); Terraform creates the schedule in its own unit (`db-rotation-schedule`), applied after the migration, because creating it tests the secret; this unit has not been applied in `dev` yet. Clients keep a pool and reconnect with the current secret version when a new connection is rejected. See [ADR 0004](adr/0004-alternating-user-rotation.md).

## Edge

The ALB listens on 443 (policy `ELBSecurityPolicy-TLS13-1-2-2021-06`, certificate read from SSM `/oecalc/<env>/api-certificate-arn`, published by shared-resources). The default action is a JSON 404. Per service there are two listener rules: a preflight rule (method `OPTIONS`, no token; priorities 10 to 50) and a token rule (priorities 110 to 150) whose first action is `jwt-validation` (issuer, JWKS of the pool, `aud`, `token_use`) and second a forward. HTTP 80 redirects to HTTPS. Target groups use HTTPS to the task port with a `/health` check.

The load balancer security group needs egress TCP 443 (egress rule of `AlbSecurityGroup` in the network nested stack; `alb_jwks` in the Terraform network component) to download the JWKS; without it the rule returns a 500 produced by the load balancer (`JWKSRequestTimeout`). See [ADR 0002](adr/0002-token-validation-at-the-load-balancer.md).

In `prod` the shared regional WAF ACL (`WAF_ACL_ARN`) is associated. The edge stack or unit publishes `/oecalc/<env>/api-backends/ecs/dns-name` and `/oecalc/<env>/api-backends/ecs/hosted-zone-id` for shared-resources.

## Network and the NAT schedule

Two public and two private subnets, gateway endpoints for S3 and DynamoDB and one NAT gateway in AZ a. The scheduler nested stack holds an EventBridge Scheduler pair (`cron(0 22 * * ? *)` off, `cron(0 8 * * ? *)` on, `America/Panama`) that invokes a Lambda (`aws/src/scheduler/`) which creates or deletes the NAT gateway and the private default route, idempotently; the Elastic IP stays. The deployment tooling invokes it at create (NAT on) and at delete (NAT off), so the infrastructure definition never owns the NAT. The deploy script also switches the NAT on before it pushes the images. The schedules are enabled in `dev` and disabled in `prod` (parameter `NatScheduleEnabled`). Errors raise an alarm. See [ADR 0003](adr/0003-scheduled-nat-gateway.md).

## Night timetable and refused hours

`dev` only, both tools, both data stores. `prod` has no night stop. Times are `America/Panama`.

| Time | What happens |
|---|---|
| 21:45 | The alarm mute rule starts: actions of the 5 healthy-host alarms and of the load balancer 5XX alarm are muted |
| 21:50 | EventBridge Scheduler sets the 5 services to 0 tasks |
| 22:00 | The NAT gateway is removed |
| 08:00 | The NAT gateway is created again |
| 08:15 | The 5 services go back to their desired count (1) |
| 08:45 | The mute ends; an alarm whose state differs from the one at the start runs its action |

| Refused | Hours | Applies to |
|---|---|---|
| Deploy DEV (every mode) and Destroy DEV (`plan` and `destroy`, both scopes) | 20:20 to 22:00 (less than 100 minutes before the NAT is removed) | Front checks |
| Destroy DEV in mode `destroy` | 07:00 to 08:20 (the morning schedule would create the NAT gateway again) | Destroy script |

A deploy between 22:00 and 08:00 switches the NAT on and leaves the services running until the next 21:50. The failed-task rule reports a task that exits with a non-zero code or fails to start, not one that the schedule stops. The night stop has not been proven yet: its first run is on the evening of 2026-12-24.

## Runbook: return to PostgreSQL and Redis, and back to DynamoDB

For `dev` on Terraform. The same variable and workflows drive CloudFormation, which has never been run. The return to PostgreSQL has not been run with this version.

### To PostgreSQL and Redis

1. In the GitHub environment `dev`, set the variable `DATA_STORE` to `postgres` (or delete it).
2. Run the Deploy DEV workflow from `develop` in mode `deploy` (`review-only` first shows the plan), outside 20:20 to 22:00.
3. Created: the RDS instance with its master secret and three alarms, the application secret and rotation function, the migration task (run once), the Redis node and, after the migration, the rotation schedule. Then the services and the ingest task get the PostgreSQL settings.

### Back to DynamoDB

1. Set `DATA_STORE` to `dynamodb` and run Deploy DEV. Only the services, the ingest task and their roles change; PostgreSQL and Redis stay, and keep costing, until step 3.
2. Run an authenticated request against each of the five services (it needs a user token). Deploy DEV has already proven that the new task definitions run and that one row is ingested.
3. Optional removal: run Destroy DEV with `scope` = `unused-store`, first in mode `plan`, then in mode `destroy` with the repository name in `confirm` and `auth_check_passed` ticked. Tick it only when step 2 and the deployment proof passed on the version running now; a later deploy makes it void. It is refused unless `DATA_STORE` is `dynamodb` and no service, ingest target or running task uses PostgreSQL.

**The removal deletes the RDS instance and its data, without a final snapshot.** It also removes Redis, the rotation parts and the migration task definitions. The DynamoDB table and its key are kept.

### What to expect during a change

- Each role changes before its tasks are replaced: for some minutes the old task can answer 500 and send alert e-mails.
- The two stores have separate histories and nothing is copied. A row written during the change can land in either one. A PostgreSQL database created after a removal starts empty; the table keeps its old rows.
- If the run fails or the new tasks do not become healthy, run it again or deploy the previous value, which restores the roles.

### Daily cost in `dev`

Estimates of 2026-12-23 for learning traffic, with the night stop and the NAT schedule working.

| State | USD per day |
|---|---|
| `dynamodb` only | about 2.41 |
| `postgres` (the table also exists) | about 3.31 |
| Both stores alive (`dynamodb` selected, PostgreSQL not removed) | about 3.31, that is about 0.9 more than `dynamodb` only |
| Both stores alive and the services running 24 hours (after a night deploy) | about 3.82 |
| Environment destroyed, table and key kept | about 0.04 |

## Cache

With `DATA_STORE=postgres`. The calculation use case reads a result cache before computing: key `calc:global:<operation>:<a>:<b>` (operands normalized, so `2.0` and `2` share a key), TTL 3600 seconds, written only on a miss. The adapter (`adapters/outbound/redis_cache.py`) is built when `REDIS_HOST` is set (`REDIS_PORT`, default 6379, and `REDIS_TLS`, default true); without it an in-memory cache is used. The calculation is always saved to the database, hit or not. The cache holds derived data only. Infrastructure: one `cache.t4g.micro` Redis OSS node in the private subnets (`CacheStack` of the postgres root), encrypted at rest and in transit, reachable on 6379 only from the services security group. The services receive `REDIS_HOST` and `REDIS_PORT` from the postgres root outputs (CloudFormation) or from the cache unit (Terraform).

## Migration task and images

Seven images come from one Dockerfile: `calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`, `ingest` (tag = commit SHA) and `migrate` (tag `migrate-<content hash>` of the SQL files, the runner and the Dockerfile). Each has its own ECR repository (`RegistryStack`), immutable tags and a lifecycle policy; the migration image goes to its own repository, so a change confined to the application leaves the foundation and postgres change sets empty. With `postgres`, the migration task definition belongs to the postgres root (`MigrationStack`), or to the `db-rotation` unit; the deploy script runs it once per deploy after the images are pushed and stops on a non-zero exit code. The role migration creates the `calc_app` user without a password and the migrate task then sets its password from the application secret, so the first credential exists before the services start; afterwards the rotation function manages it, where rotation is on. On the Terraform path that first value is written by `aws/scripts/secret_seed.py` before the migration.

## Delivery

Workflows in `.github/workflows/`:

| Workflow | Trigger | Purpose |
|---|---|---|
| `ci.yml` | pull requests to `develop` and `main`; called by the deploy workflows | Jobs `governance` (no sensitive or ignored tracked files, architecture document present), `actionlint`, `docs` (ruff and pytest of the diagram builders), `aws-ci`, `azure-ci` |
| `aws-ci.yml` | called by `ci.yml` | `python-backend` (ruff, mypy strict, import linter, pytest with coverage of at least 85 % against PostgreSQL 17), `python-lambdas`, `iac` (Terraform format, tags, state, block source pins, validate, tflint), `cloudformation` (cfn-lint, SAM validate, Checkov informational, parameter tags), `identifiers` (no account ids or account ARNs in versioned files), `scripts` (ruff, mypy, pytest of `aws/scripts` and the templates) |
| `azure-ci.yml` | called by `ci.yml` | Checks that the placeholder folder exists |
| `security-scan.yml` | pull requests and pushes to `develop` and `main`, weekly, manual | Drift of the shared scan files against the template, pip-audit, Snyk when configured, gitleaks, Dependabot coverage |
| `custom-rules-scan.yml` | pushes and pull requests to `develop` and `main` | Organization custom Checkov rules, always the newest version (`main`), on `aws/cloudformation` and `aws/terraform`; controls of the target environment (`develop` is dev, `main` is prod); only these rules block |
| `deploy-dev.yml`, `deploy-prod.yml` | push to `develop` / `main` (only when the repository variable `DEPLOY_ON_PUSH` is `true`) or manual | Run `ci.yml`, then the reusable `deploy.yml` with the GitHub environment of the same name |
| `deploy.yml` | called | Build, front checks, deploy (CloudFormation or Terraform), smoke test |
| `destroy-dev.yml` | manual, from `develop` | Plan or destroy dev (CloudFormation or Terraform) |

### The two deploy paths of dev

The variable `IAC_TOOL` of the GitHub environment selects the path of `deploy.yml` and `destroy-dev.yml`: unset or `cloudformation` (default), or `terraform`, which is accepted for `dev` only; any other value fails the job. `dev` currently uses `terraform`. The two paths create resources with the same names, so an environment is deployed with one of them at a time. `DATA_STORE` works the same in both; `dynamodb` is accepted for `dev` only.

On both paths the job builds the functions with SAM (`cfn_build.py`) and the arm64 images (`images.py build`) before it has AWS credentials, then assumes the deploy role through OIDC and runs the front checks (`front_checks.py`: account, permissions boundary, issued certificate, Cognito values present, the start-time window of dev, prod gates; on CloudFormation also that the reserved names are free) and, in a deploy of `dev`, the owner of the history table ([adoption](#runbook-move-the-history-table-and-key-between-tools)). In `dev` both then prove the deployment (every service runs the task definition just deployed and one fixed row dated 2000 goes through the ingest task), and both end with `smoke_test.py`, which checks through the load balancer, without depending on public DNS, that a request without a token answers 401 and that a preflight carries the CORS header. Scripts print no identifiers: values read from AWS are masked before any line is written.

**CloudFormation** (`cfn_deploy.py deploy`, never run with the four roots). It runs in two halves with renewed credentials:

1. `history` root (`dev`): change set, guard, execute.
2. Foundation root: package (`cfn_package.py`, nested templates verified by SHA-256 against what was uploaded), change set, guard, execute (skipped when empty). Then lock the default security group of the VPC.
3. Read the outputs, mask them, switch the NAT on, push the images (`images.py push`).
4. With `postgres` only: postgres root change set, guard, execute, and the migration task.
5. App root change set with the outputs of the chosen store as typed parameters; guard; execute.
6. `dev`: raise the services that are below their desired count, also when the change set is empty. `prod`: termination protection and stack policies on the roots and selected nested stacks.

Modes `review-only` and `evidence` stop after the change sets. The rehearsal of the prod nested stack policies runs only after a `postgres` deploy of `dev`; an earlier value of `PROD_NESTED_POLICY_REHEARSAL` is void.

**Terraform and Terragrunt** (dev):

1. Zip the two helper functions from the `sam build` output and compute the migration image tag.
2. Foundation units, one by one: `network`, `security`, `nat-scheduler`, `registry`, `storage`, `history-store`, `cluster`, then with `postgres` also `database`, `db-rotation`, `cache`. For each the action `tf-units` saves a plan, checks it (a delete, a replacement other than a task definition revision, or a removal from the state stops the run), applies exactly that plan and reads its outputs. It never uses `run --all`.
3. With `postgres`, write the first value of the application secret if it has none (`secret_seed.py`).
4. Switch the NAT on, push the images and, with `postgres`, run the migration task (`cfn_deploy.py deploy --env dev --tf-outputs`). With `postgres`, then the unit `db-rotation-schedule`.
5. App units, the same way: `edge`, `services`, `ingestion`, `alarms`.

Mode `review-only` plans the units of the chosen store (15 with `postgres`, 11 with `dynamodb`) and applies nothing; mode `evidence` exists for CloudFormation only. The state bucket belongs to the account baseline and is never created by a run.

### Destroy DEV

Manual, from `develop`, `dev` only. Mode `plan` is the default; mode `destroy` needs the repository name typed. The refused hours are in [night timetable](#night-timetable-and-refused-hours). The input `scope` is `environment` (default: everything except the history table and its key) or `unused-store` (only the PostgreSQL parts, see the [runbook](#runbook-return-to-postgresql-and-redis-and-back-to-dynamodb)).

- CloudFormation (never run in this layout): check that the `ecs` weight is 0, NAT off, empty the ingestion bucket, delete the app root, then the postgres root if it exists, then (new session) the foundation root, and delete dev secrets pending deletion. The history stack is in no delete path ([ADR 0012](adr/0012-four-cloudformation-roots.md)).
- Terraform: check that the `ecs` weight is 0, NAT off, then a destroy plan per unit that may only delete, in the order `alarms`, `ingestion`, `services`, `edge`, `db-rotation-schedule`, `cache`, `cluster`, `db-rotation`, `database`, `storage`, `registry`, `nat-scheduler`, `security`, `network`; then deregistration of the task definition revisions and removal of dev secrets pending deletion. `history-store` is in no list and has `prevent_destroy`.

A `destroy` of scope `environment` ends with `post_destroy_check.py`, which looks for NAT gateways, Elastic IPs and any tagged resource that remains; the table, its key and (CloudFormation) the history stack are listed as kept while healthy.

After a deploy from an empty environment, confirm the e-mail of the new alert subscription: until then no notification is delivered.

Configuration of each GitHub environment (`dev`, `prod`): secrets `ROLE_ARN`, `AWS_ACCOUNT_ID`, `SUPPORT_EMAIL`; variables `AWS_REGION`, `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID`, `IAC_TOOL`, `DATA_STORE`. Repository variables: `DEPLOY_ON_PUSH`, `RUN_CI_ON_GITHUB`. Values per environment are in `aws/cloudformation/parameters/<env>-us-east-2.json` and, for Terraform, in `aws/terraform/environments/dev/env.hcl`.

## Runbook: move the history table and key between tools

Both tools use the same names, so only one owns the table, the key and the alias. A deploy of `dev` stops in its front checks, before any change, when the other tool owns them. These steps are manual, by the owner, and **have not been run**. Never deploy between the release and the adoption.

**Terraform to CloudFormation**

1. Record the key identifier; confirm that the table is active and the key enabled. Destroy the rest of dev.
2. Remove the resources of the `history-store` unit from the Terraform state; nothing is deleted.
3. Create the history stack with an import change set: deploy template, parameters and tags.
4. Detect drift on the table and the key, since an import does not compare them. Correct the template, not the table.
5. Set `IAC_TOOL`; deploy only if the change set shows no replacement.

**CloudFormation to Terraform**

1. Destroy dev with `scope` = `environment`.
2. Delete the history stack; the three resources stay.
3. Import them into the `history-store` unit.
4. Run a plan: it must show no replacement.
5. Set `IAC_TOOL`.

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
