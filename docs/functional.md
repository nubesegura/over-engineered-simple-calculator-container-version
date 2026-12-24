# Functional documentation

The container version of the calculator is a backend that implements the shared API contract. The web page calls the API host name of its environment with the Cognito ID token; which backend answers is decided only by the Route 53 weights kept in the shared-resources repository. The history of this backend starts empty, and is kept in PostgreSQL or, in `dev`, in DynamoDB (`DATA_STORE`); the two histories are separate and the API is the same ([data stores](technical.md#data-stores)). At the time of writing this backend runs in `dev` with DynamoDB, where API traffic has not been moved to it and calls with a real user have not been proven yet, and `prod` was never deployed.

## API

Base paths: `/api/v1` (neutral, shared by every backend) and `/api/ecs/v1` (own prefix). Both behave identically. All requests and responses are JSON.

| Method and path | Purpose |
|---|---|
| `POST /{add, sub, mul, div}` | Body `{"a": <number>, "b": <number>}`. Returns `200` with `calculation_id`, `operation`, `a`, `b`, `result` (strings) and `backend`, the string `ecs` (the name of the backend that answered; a constant of this repository, not in history items) |
| `GET /history?limit=<n>&cursor=<opaque>` | Latest calculations first: `items` (`calculation_id`, `operation`, `a`, `b`, `result`, `occurred_at`) and `next_cursor` (null at the end). `limit` defaults to 20, capped at 100 |
| `GET /health` | Used by the load balancer only; needs no token |
| `OPTIONS <any API path>` | CORS preflight; needs no token; answers with the allowed origin of the environment |

With PostgreSQL, results are cached for one hour per operation and pair of operands; the response header `X-Cache` is `HIT`, `MISS` or `BYPASS` (no cache available, always the case with DynamoDB), and the calculation is saved to the history in every case.

Rules: operands within +-1e15 and at most 15 decimal places, computed with `Decimal`. A calculation is saved before the `200` is returned; saving the same `calculation_id` again keeps one row. A saved row is visible to the next history read.

### Errors

Shape: `{"error": {"code", "message", "request_id"}}`.

| Status | When | Notifies the owner |
|---|---|---|
| 400 | Malformed body or missing operand (`VALIDATION_ERROR`), invalid operand, division by zero (`DIVISION_BY_ZERO`), invalid `limit` or `cursor` | No |
| 401 | No valid Cognito ID token. Produced by the load balancer, so its body is not the JSON shape above | No |
| 404, 405 | Unknown route or method | No |
| 500 | Unexpected or persistence error, generic message | Yes (SNS email) |

## Access

Every method except the preflight and `/health` needs `Authorization: Bearer <Cognito ID token>`. The load balancer verifies the signature against the pool JWKS, the issuer, the expiry, `aud` equal to the app client and `token_use` equal to `id`; rejected requests never reach a service. The pool and the app client belong to the web page project.

## CSV ingestion

The owner drops a `.csv` file in `incoming/` of the ingestion bucket. EventBridge starts one Fargate task for that object, with no queue and no permanent task.

- Header: `operation,operand_a,operand_b,occurred_at` (ISO-8601 UTC). Maximum 5 MB.
- Each valid row is saved with a deterministic id from its content, so ingesting a file twice creates no duplicates.
- Invalid rows are skipped and listed (line and reason) in a report under `reports/`.
- When the run ends the file moves to `processed/`. A file that is not valid CSV, has a wrong header or is too large moves to `rejected/` with a report and an email.
- An infrastructure failure (data store, S3) fails the task, leaves the file in `incoming/` and sends an email.

## Moving traffic between backends

Route 53 weights decide the backend (for example `sls` 100 and `ecs` 0, or the reverse). They are variables of the shared-resources repository (`API_WEIGHT_ECS` for this backend); a change needs a deployment of that repository and is reversible by changing the weights again. To test `ecs` before the switch, resolve the API host name to the load balancer on the tester's machine. See [ADR 0006](adr/0006-route-53-weights-owned-by-shared-resources.md).

## Operations

- Alerts: an SNS email on infrastructure errors, failed ingestion tasks, failed secret rotation and the alarms listed in [architecture.md](architecture.md) (unhealthy service, CPU, 5XX of the load balancer or the targets, database storage, connections and CPU with PostgreSQL; throttling of the history table in `dev`).
- Night window (Panama time): in `dev` the services go to 0 tasks at 21:50, the NAT gateway is removed from 22:00 to 08:00 and the services return at 08:15, so **the API of `dev` cannot serve requests from 21:50 to about 08:15**; alarms of the stopped services are muted from 21:45 to 08:45 ([timetable](technical.md#night-timetable-and-refused-hours); first night not proven yet). `prod` has no night stop, and its NAT schedule is off.
- Credentials (PostgreSQL only): the services use a limited database user whose secret rotates every 3 days between 09:00 and 17:00 (Panama time). With DynamoDB there is no secret; each task role may only write or read the history table.

## Retirement of the test deployment

Do the steps in this order.

1. In the shared-resources repository set the weights back to `sls` (100) and `ecs` (0) and deploy it; confirm the web page works against `sls`. Never destroy a backend that still receives traffic.
2. Optional, with PostgreSQL: take a manual database snapshot if the data matters (`prod` takes a final snapshot by itself; `dev` does not). The DynamoDB table of `dev` is kept.
3. Dev: run the Destroy DEV workflow in mode `plan`, then `destroy` with the repository name typed and `scope` = `environment`. It refuses while the `ecs` weight is above 0 and in some [hours](technical.md#night-timetable-and-refused-hours), switches the NAT off, removes everything except the history table and its key (see [technical documentation](technical.md#destroy-dev)) and checks that no NAT gateway, Elastic IP or unexpected tagged resource is left. Prod has no destroy workflow: delete the app root stack, then the postgres root stack, then the foundation root stack by hand after lifting termination protection and the stack policies; retained resources (key, ingestion bucket, application secret) are removed by hand when no longer needed.
4. A deleted KMS key stays pending deletion for 7 days (`dev` environment key) or 30 days (`prod`). The key of the history table is kept with the table.
