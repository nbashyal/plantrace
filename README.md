# PlanTrace

Run `make start` from this directory with Make and Docker Compose v2 or later. Open [Swagger UI](http://localhost:8010/docs) or [the OpenAPI schema](http://localhost:8010/openapi.json). Docker builds the Python 3.12 API and runs PostgreSQL 16. The first build needs access to the base images and Python packages. No host Python installation or FlowLens resources are required.

| Command | Effect |
|---|---|
| `make start` | Build the API and wait for both services to be healthy. An empty `plantrace_baseline` volume loads [data/baseline.sql](data/baseline.sql) once. |
| `make verify` | Run [scripts/verify.sql](scripts/verify.sql) to check source counts, full-row SHA-256 digests, identity sequences, constraints and indexes. |
| `make psql` | Open a local SQL session inside the container. Exit with `\q`. |
| `make test` | Start the database if needed and run pytest in a separate Docker image against the local socket. |
| `make logs` | Follow the last 100 lines and new output from both services. |
| `make stop` | Stop both services and retain the database volume. |

## Health checks

- [GET /health](http://localhost:8010/health) returns HTTP 200 while the API is running, including during database outages.
- [GET /ready](http://localhost:8010/ready) executes `SELECT 1`. A successful query returns HTTP 200. Database errors and timeouts return HTTP 503 with `{"detail":"Database unavailable"}`.

The API runs as a non-root user and binds to host loopback on port 8010. PostgreSQL has networking disabled. Only its Unix socket directory is shared with the API. The pool uses the existing local database role and sets transactions to read-only by default. This is a local development setup. The role itself still has its original privileges.

[Settings](app/config.py) reads the API container's environment. The default pool opens connections on demand, up to four. `PLANTRACE_POOL_SIZE` and `PLANTRACE_READY_TIMEOUT` control the limit and the probe deadline in seconds (default 2). `PLANTRACE_DB_SOCKET`, `PLANTRACE_DB_NAME` and `PLANTRACE_DB_USER` select the local connection.

## Public dataset

Repeated starts reuse the existing volume. Changing the SQL file does not update an initialized database. Run `make verify` to compare the stored evidence with the original baseline in a read-only transaction.

The SQL was exported with PostgreSQL 16.16 from an isolated copy of `flowlens-demo_records` at migration `0006_execution_evidence`. The nine application tables contain **2,136 rows**. The export preserves source IDs, observation times, content hashes, links and sequence positions. It excludes migration bookkeeping, roles, ownership, grants and connection settings.

The plans cover January–November 2025. Only eight issues and pull requests have snapshots, and none has a complete timeline.

Baseline file SHA-256 is `4f596e176c6d897bc3aa016727226d378093eddec7329703ade8db1ae34dfc81`.
