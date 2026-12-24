# ADR 0011: Data store switch between PostgreSQL and DynamoDB, and night stop

Status: Accepted (2026-12-23). Deployed in `dev` with Terraform.

## Context

In `dev`, most of the cost that does not depend on traffic came from the database, the cache and tasks running all night.
The history is a small append-only list read newest first. The PostgreSQL and Redis version must remain available.

## Decision

- `DATA_STORE` (`postgres` by default, `dynamodb` for `dev` only) selects the store. A store is a set of whole units, never a
  condition that deletes resources inside a shared unit, so a switch plans no delete and the plan check needs no exception.
- DynamoDB: one on-demand table, its own key, a gateway endpoint, no cache. A save is a transaction of an id marker and a
  history row. Task roles get one table action and no secret.
- The table and its key live in the unit `history-store`, applied in both modes, and no destroy removes them.
- Switching creates and proves the new store and leaves the old one. Removing PostgreSQL is a separate, confirmed run of
  Destroy DEV (`scope` = `unused-store`). No data is copied.
- The application secret gets its rotation schedule from a unit applied after the migration.
- Night stop in `dev`: EventBridge Scheduler sets the five services to 0 at 21:50 and back at 08:15; an alarm mute rule covers
  21:45 to 08:45.

## Consequences

`dev` costs about 2.41 USD per day with DynamoDB and about 3.31 with PostgreSQL (estimates). A switch can answer 500 for some
minutes and each store keeps its own history; PostgreSQL data is lost when it is removed. All history shares one partition.
Night failures are notified when the mute ends or not at all. Procedures are in the
[technical documentation](../technical.md#runbook-return-to-postgresql-and-redis-and-back-to-dynamodb).
