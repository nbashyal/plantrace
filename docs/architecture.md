# Operations and evidence reference

See the [quick start](../README.md#quick-start) for the standard setup. The [Makefile](../Makefile) runs Docker Compose under the project name `plantrace-baseline`. The [Dockerfile](../Dockerfile) builds the dashboard with Node 24 and serves its assets from the Python 3.12 FastAPI process. To change the loopback port, export `PLANTRACE_PORT` before startup and use the same value for subsequent commands.

## Local data and access

PostgreSQL 16 loads [the logical export](../data/baseline.sql) only when the `plantrace_baseline` volume is empty. Rebuilding never refreshes initialized data. The export preserves IDs, source timestamps, content hashes and sequence positions across 2,136 rows in nine tables. Its SHA-256 is `4f596e176c6d897bc3aa016727226d378093eddec7329703ade8db1ae34dfc81`.

The database has networking disabled. It shares a Unix socket with the non-root API. Startup applies [role grants](../scripts/roles.sql) to new and existing volumes. The API reader can select from the nine tables. The fixture role also has temporary object privileges for tests. Peer authentication restricts administrator and fixture access.

| Command | Use |
|---|---|
| `make verify` | Run [read-only checks](../scripts/verify.sql) against the running database for counts, row digests, sequences, constraints and indexes. |
| `make logs` | Follow both services starting with the last 100 lines. |
| `make psql` | Open an administrative database session. Use `BEGIN READ ONLY` for inspection, `ROLLBACK` and `\q` to exit. |

[Settings](../app/config.py) reads the container environment. `PLANTRACE_POOL_SIZE` defaults to four connections opened on demand. `PLANTRACE_READY_TIMEOUT` defaults to two seconds for pool acquisition and the `SELECT 1` readiness probe. `PLANTRACE_DB_SOCKET`, `PLANTRACE_DB_NAME` and `PLANTRACE_DB_USER` select the connection. The base Compose file uses application defaults for these settings.

## Reading the API

[OpenAPI](http://localhost:8010/openapi.json) describes the public schemas.

### Metrics

`GET /metrics` requires `month=YYYY-MM`. An earlier `compare_to` adds the baseline and signed differences. Rates are unrounded fractions. Differences are current minus baseline in counts or percentage points. Recurrence always uses the preceding calendar month. `include_targets=true` adds identities and source lines for both months.

[Analytics](../app/services/analytics.py) selects the latest stored snapshot per plan. Nested and unlinked rows count. Missing history returns 200 with coverage status and unknown measures set to `null`. An extracted empty set has zero counts. Zero denominators give null rates. January recurrence is unknown because December is absent. A missing current plan returns 404, invalid input 422 and an unavailable extraction or database 503.

### Hosted investigations

`POST /insights` accepts `question` (1–2,000 trimmed characters), `month`, optional earlier `compare_to` and `cutoff` (ISO timestamp with `T` and `Z` or an offset). An optional `target` such as `{"owner":"microsoft","repository":"vscode-python-environments","number":938}` must match a direct checklist link in either requested plan. The dashboard sends a null target. The latest stored GitHub work-item revision is April 29, 2026.

A successful response includes normalized `scope`, `termination_reason`, `brief`, `evidence`, `metadata` and `trace`. A `finished` investigation can be `complete`, `partial` or `insufficient_evidence`. An abstention explains gaps without claims. An abstention following a tool error returns 503. Operational failures omit the brief and can include a sanitized trace.

| Status | Investigation failure |
|---|---|
| 404 / 422 | Missing reporting plan / invalid request, ordering or target scope |
| 500 / 502 | Internal failure, including evidence projection / provider rejection or invalid decision |
| 503 | Hosted service disabled, saturated, rate-limited, unavailable or over a call, decision or evidence limit |
| 504 | Deadline or provider timeout |

The [hosted overlay](../compose.live.yaml) enables `PLANTRACE_HOSTED_ENABLED` and uses the caller’s numeric UID to read the secret. `GET /capabilities` checks local initialization only. If initialization fails, check permissions and database readiness, then rerun `make hosted`. It cannot verify model access or account quota.

`PLANTRACE_INSIGHTS_CONCURRENCY` defaults to two active investigations per process. Excess requests fail immediately. This setting, `PLANTRACE_MAX_TOOL_CALLS` and `PLANTRACE_MAX_MODEL_DECISIONS` require positive integers. For the documented GPT-5.4 models, `PLANTRACE_OPENAI_REASONING_EFFORT` accepts `none`, `low`, `medium`, `high` or `xhigh`. Leaving it unset omits the option. The [adapter](../app/agent/openai_adapter.py) disables SDK retries, parallel tool calls and Responses API storage.

For a single billable CLI investigation with the same key configuration, run

```sh
QUESTION='How did completion change between the two months?' \
MONTH=2025-09 COMPARE_TO=2025-08 CUTOFF=2025-11-26T00:00:00Z \
make investigate
```

`COMPARE_TO` is optional. The local CLI also accepts a trusted `TARGET` JSON identity directly. It emits the brief, citations, tool outcomes and decision diagnostics. Store any output privately.

### Evidence and trace semantics

- [Search](../app/services/search.py) filters by plan, target and revision before computing BM25 statistics. The [dispatcher](../app/agent/tools.py) requires an authorized target for execution text. A history attempt can return no eligible events even with partial coverage.
- The [registry](../app/agent/context.py) assigns aliases within one investigation. More passages or a full comment can enrich an existing revision. The [resolver](../app/services/citations.py) returns cited records in first-use order, including counterevidence. Numerical records retain source snapshots. Excerpts retain available one-based coordinates. Long timeline comments are shortened to 2,000 characters.
- Relationship URLs follow directed `source` and `destination` identities. `timeline_owner` identifies the recording timeline. `direction` reflects the first lookup. Reverse traversal reuses the alias.
- The [trace](../app/agent/trace.py) distinguishes selected tools from dispatched attempts. Returned aliases split into new and reused. Bytes measure registry size after the step. Raw search strings and heading text are withheld. Missing usage makes the corresponding total null. Count input plus output once, since these already include cached input and reasoning output respectively.

### Live blockers

The [GitHub client](../app/github.py) calls the public issues API for `microsoft/vscode`, `vscode-docs` and `vscode-python-environments` under the same owner. Only blocked rows qualify, including deferred ones. Match `linked_targets` to `targets` by owner, repository and number. The first five distinct targets in plan order are eligible. Four concurrent lookups share a 64-entry process-local success cache. Simultaneous requests for the same target share work. There are no retries.

Check each target’s retrieval time. Unavailable and skipped targets are excluded from the closed fraction, which is null without verified states. Empty and partial results return 200. Total lookup failure returns 502, 503 for rate limiting or 504 if all timed out.

Anonymous access is the default. For optional authentication, set `PLANTRACE_GITHUB_TOKEN_FILE` to an external read-only public-repository token file readable by the API user. Run `docker compose -f compose.yaml -f compose.github.yaml up -d --build --wait` after normal startup. Only the API receives this secret. `make start` restores anonymous access.
