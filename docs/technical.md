# Technical documentation

## Stack

- Python 3.14, Starlette 1.7 and Uvicorn, psycopg 3 with `psycopg-pool`, boto3, `cryptography`. Versions are pinned in `aws/src/backend/calculator_core/requirements*.txt`.
- Hexagonal package `aws/src/backend/calculator_core/` (`domain`, `application` use cases and ports, `adapters` inbound and outbound, `config`). The import contracts (`.importlinter`) keep the layers apart.
- One image definition, `aws/src/backend/Dockerfile`, with the build argument `SERVICE` (`calc-add`, `calc-sub`, `calc-mul`, `calc-div`, `history`, `ingest`, `migrate`); base `python:3.14-slim-trixie` pinned by digest, arm64, non-root user (10001), code read-only with `/tmp` as the only writable volume.
- Infrastructure: CloudFormation root and nested stacks (deployed) and a Terraform and Terragrunt reference in `aws/terraform/` (checked offline; `modules/`, `environments/` with `common/`, `dev/` and `prod/`). Region `us-east-2`, one AWS account per environment. The resource inventory is in [architecture.md](architecture.md).

Decisions: [adr/](adr/README.md).

## Services

Each HTTP service mounts only its routes under `/api/v1` and `/api/ecs/v1`, plus `/health`, and listens on TCP 8443 over HTTPS with a throwaway self-signed certificate generated at start (`adapters/inbound/self_signed_tls.py`, written under `TLS_DIRECTORY`; [ADR 0005](adr/0005-self-signed-target-certificates.md)). Cross-cutting behavior (correlation id, CORS headers on every response, error shape) is one ASGI middleware. A service fails fast when a required setting is missing, except with `ENVIRONMENT=local`.

Environment variables of the HTTP services: `ENVIRONMENT`, `SERVICE_NAME`, `APP_SECRET_ARN`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `ALERT_TOPIC_ARN`, `CORS_ALLOWED_ORIGIN`, `TLS_DIRECTORY`. The ingest job needs `INGEST_BUCKET` and `INGEST_KEY` (set by the EventBridge target). The migrate task uses `MASTER_SECRET_ARN`, `APP_SECRET_ARN`, `DB_HOST`, `DB_PORT`, `DB_NAME` and `MIGRATIONS_DIRECTORY`.

## Database

PostgreSQL 17 on RDS (`db.t4g.micro`, gp3 20 GB, Single-AZ, CMK, `rds.force_ssl=1`, private subnets). Schema through versioned SQL in `aws/src/backend/migrations/` (`0001_create_calculations.sql`, `0002_application_role.sql`), applied by the `migrate` task from the pipeline; services never change the schema.

Identities: the master user (`calcadmin`, secret managed by RDS, rotated every 3 days) is read only by the migrate task, the rotation function and account administrators (secret policy). Services and the ingest job use `calc_app`, a login user that belongs to the group role `calc_app_rw` (select and insert on `calculations`). Its secret `sm-useast2-oecalc-app-<env>` rotates every 3 days with the alternating-user strategy through `aws/src/rotation/` (a Lambda in the private subnets). Clients keep a pool and reconnect with the current secret version when a new connection is rejected. See [ADR 0004](adr/0004-alternating-user-rotation.md).

## Edge

The ALB listens on 443 (policy `ELBSecurityPolicy-TLS13-1-2-2021-06`, certificate read from SSM `/oecalc/<env>/api-certificate-arn`, published by shared-resources). The default action is a JSON 404. Per service there are two listener rules: a preflight rule (method `OPTIONS`, no token; priorities 10 to 50) and a token rule (priorities 110 to 150) whose first action is `jwt-validation` (issuer, JWKS of the pool, `aud`, `token_use`) and second a forward. HTTP 80 redirects to HTTPS. Target groups use HTTPS to the task port with a `/health` check.

The load balancer security group needs egress TCP 443 (rule `alb_jwks`) to download the JWKS; without it the rule returns a 500 produced by the load balancer (`JWKSRequestTimeout`). See [ADR 0002](adr/0002-token-validation-at-the-load-balancer.md).

In `prod` the shared regional WAF ACL (`WAF_ACL_ARN`) is associated. The edge unit publishes `/oecalc/<env>/api-backends/ecs/dns-name` and `/oecalc/<env>/api-backends/ecs/hosted-zone-id` for shared-resources.

## Network and the NAT schedule

Two public and two private subnets, an S3 gateway endpoint and one NAT gateway in AZ a. The `scheduler` unit holds an EventBridge Scheduler pair (`cron(0 22 * * ? *)` off, `cron(0 8 * * ? *)` on, `America/Panama`) that invokes a Lambda (`aws/src/scheduler/`) which creates or deletes the NAT gateway and the private default route, idempotently; the Elastic IP stays. The deployment tooling invokes it at create (NAT on) and at delete (NAT off), so the infrastructure definition never owns the NAT. The deployment also invokes it with `{"action":"on"}` before building and pushing images. Errors raise an alarm. See [ADR 0003](adr/0003-scheduled-nat-gateway.md).

## Delivery

The foundation root stack is deployed first, then the images are built and pushed (tagged with the commit), the migrate task runs, and the application root stack follows. The NAT gateway is switched on before the images are pushed. Access to AWS is by OIDC with the deploy role of the environment. The pipeline definitions are described in the delivery documentation once they are published.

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

From `aws/src/backend/calculator_core`: `ruff check . && ruff format --check .`, `mypy`, `PYTHONPATH=src lint-imports`, `pytest` (PostgreSQL tests run when `TEST_DATABASE_URL` is set). Terraform reference (from `aws/terraform/`): `terraform fmt -check -recursive`, `terragrunt hcl fmt --check`, `terraform validate` per module.

## Accepted design choices

Single-AZ database, no AWS Backup plan, no RDS Proxy, tokens verified only at the load balancer, no administrator access path to the database, no Secrets Manager endpoint (a night rotation may leave new connections failing until the NAT returns), S3 server access logging and Macie not enabled.

## Operational lessons

- A change of a force-new attribute (for example a security group `description`) on a resource in use makes the deployment delete its rules and fail with `DependencyViolation`. Review the change set for replacements before executing it.
- Security group names cannot start with `sg-`: the acronym is `sgp`.
- Terragrunt copies only the module folder, so Terraform modules receive source paths as inputs built from `get_repo_root()`.
