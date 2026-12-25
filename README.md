# PlanTrace PostgreSQL baseline

Run these commands from this directory with Make and Docker Compose v2 or later. The first start needs the `postgres:16-alpine` image. No FlowLens checkout, container, credentials or data volume is required.

| Command | Effect |
|---|---|
| `make start` | Start PostgreSQL 16 and wait for readiness. An empty `plantrace_baseline` volume loads [data/baseline.sql](data/baseline.sql) once. |
| `make verify` | Run [scripts/verify.sql](scripts/verify.sql) to check source counts, full-row SHA-256 digests, identity sequences, constraints and indexes. |
| `make psql` | Open a local SQL session inside the container. Exit with `\q`. |
| `make stop` | Stop the service and retain its data. |

Start with `make start` followed by `make verify`. The Compose project is `plantrace-baseline`. Network access is disabled and no host port is published. Repeated starts reuse existing data. Changes to the SQL file do not update an initialized volume. Verification is read-only and expects the original baseline.

## Public dataset

The SQL was exported with PostgreSQL 16.16 from an isolated copy of `flowlens-demo_records` at migration `0006_execution_evidence`. The nine application tables contain **2,136 rows**. The export preserves source IDs, observation times, content hashes, links and sequence positions. It excludes migration bookkeeping, roles, ownership, grants and connection settings.

The plans cover January–November 2025. Only eight issues and pull requests have snapshots, and none has a complete timeline.

Baseline file SHA-256 is `4f596e176c6d897bc3aa016727226d378093eddec7329703ade8db1ae34dfc81`.
