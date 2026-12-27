# PlanTrace

Run `make start` from this directory with Make and Docker Compose v2 or later. Open [Swagger UI](http://localhost:8010/docs) or [the OpenAPI schema](http://localhost:8010/openapi.json). Docker builds the Python 3.12 API and runs PostgreSQL 16. The first build needs access to the base images and Python packages. No host Python installation or FlowLens resources are required.

| Command | Effect |
|---|---|
| `make start` | Build the API and wait for both services to be healthy. An empty `plantrace_baseline` volume loads [data/baseline.sql](data/baseline.sql) once. |
| `make verify` | Run [scripts/verify.sql](scripts/verify.sql) to check source counts, full-row SHA-256 digests, identity sequences, constraints and indexes. |
| `make psql` | Open a local SQL session inside the container. Exit with `\q`. |
| `make test` | Start the database if needed and run pytest in a separate Docker image against the local socket. |
| `make eval` | Run the offline scripted evaluations, cutoff checks and evidence ablations. |
| `make logs` | Follow the last 100 lines and new output from both services. |
| `make stop` | Stop both services and retain the database volume. |
| `make investigate` | Opt in to one hosted investigation using the local evidence and the OpenAI Responses API. |

## Optional hosted investigation

Normal startup, verification and tests need no OpenAI credentials. For
`make investigate`, set `PLANTRACE_OPENAI_KEY_FILE` to the absolute host path
of an existing key file outside the repository. The live Compose overlay requires
this path and mounts the file as a read-only Docker secret in the one-off API
container. Keep the key itself out of environment variables and shell arguments.
This command sends the question, scope, tool history and selected evidence to
OpenAI and may incur charges.

```sh
PLANTRACE_OPENAI_KEY_FILE="$HOME/.config/plantrace/openai_api_key" \
QUESTION='How did completion change between the two months?' \
MONTH=2025-09 COMPARE_TO=2025-08 CUTOFF=2025-11-26T00:00:00Z \
make investigate
```

Supply a reporting month and an exclusive, timezone-aware execution cutoff.
`COMPARE_TO` is optional and must be earlier than `MONTH`. To authorize a starting
target, optionally set `TARGET` to a JSON object with `owner`, `repository` and
integer `number`. Set `PLANTRACE_OPENAI_MODEL` to override the default `gpt-5.4-mini`.
For GPT-5.4 and GPT-5.4 mini, `PLANTRACE_OPENAI_REASONING_EFFORT` accepts
`none`, `low`, `medium`, `high` or `xhigh`. Leaving it unset omits the reasoning
option. Setting `none` requests that level explicitly.

Each decision uses a fresh snapshot of the investigation, with SDK retries disabled
and response storage disabled. The existing limits allow up to five decisions and
four tool calls within 30 seconds. A successful run reports `termination_reason`
as `finished`. The brief's `resolution` is `complete`, `partial` or
`insufficient_evidence`. Partial results explain the gaps. Abstentions contain
limitations without claims. Failures and exhausted budgets return a null brief.
Each claim cites registered evidence aliases. The CLI lists `citations` and their
resolved `evidence` in first-use order. Only cited records are included. Numerical
results retain the source snapshots for each period. Passage excerpts include
retrieval context and one-based source lines where available. Separate matches
within a comment retain separate coordinates. Full timeline comments longer
than 2,000 characters are shown as excerpts ending in an ellipsis.
Alias validation alone cannot verify a claim's meaning.

Relationship evidence pairs `source` and `destination` with their respective
`_url` and `_kind` fields. `timeline_owner` names the endpoint whose timeline
recorded the event. `direction` describes the first lookup that registered it
(`outgoing` from the source or `incoming` at the destination). Reverse lookups
reuse the alias and preserve the directed endpoints.

The JSON result also includes tool outcomes and per-decision model, latency,
token counts and sanitized error information. For HTTP failures, diagnostics may include the
provider error code, parameter and request ID when available and safe to display.
Each decision records the requested effort and any reported reasoning token
count. Missing usage fields are null. Add input and
output tokens for the total. Input already includes cached tokens and output
already includes reasoning tokens. PlanTrace sets no separate output token cap.

## Evidence support and evaluation

A supported summary and each optional hypothesis carry separate confidence
assessments. Each uses its claim's citations, a short rationale, counterevidence
aliases and nullable `evidence_needed`. The scale is ordinal. **1 speculative**
relies on large assumptions, **2 weak** has material gaps, **3 moderate** is
plausible with limitations, **4 strong** has direct or converging support and
**5 established** requires authoritative direct evidence or reproducible
computation. Four out of five does not mean an 80% probability. Abstentions
and operational failures have no score. PlanTrace checks structure, references
and source eligibility. Semantic support still needs review.

```sh
make eval
make eval CASE=python-late
make eval-saved CASE=python-late < result.log
```

These commands use the network-disabled test container and local database.
The first two run authored test doubles. The last accepts a matching current
CLI JSON result on stdin. It can verify cited records against the frozen dataset
but cannot reconstruct uncited retrieval or certify the original question.
Inspect `acquired`, `cited`, `citation_integrity`, resolution agreement and
confidence ranges separately. Null means unavailable or unscored. The
[review guide](evals/README.md) describes the cases, negative controls and
historical observations. No evaluation command launches hosted inference.

## Health checks

- [GET /health](http://localhost:8010/health) returns HTTP 200 while the API is running, including during database outages.
- [GET /ready](http://localhost:8010/ready) executes `SELECT 1`. A successful query returns HTTP 200. Database errors and timeouts return HTTP 503 with `{"detail":"Database unavailable"}`.

The API runs as a non-root user and binds to host loopback on port 8010. PostgreSQL has networking disabled. Only its Unix socket directory is shared with the API. The pool uses the existing local database role and sets transactions to read-only by default. This is a local development setup. The role itself still has its original privileges.

[Settings](app/config.py) reads the API container's environment. The default pool opens connections on demand, up to four. `PLANTRACE_POOL_SIZE` and `PLANTRACE_READY_TIMEOUT` control the limit and the probe deadline in seconds (default 2). `PLANTRACE_DB_SOCKET`, `PLANTRACE_DB_NAME` and `PLANTRACE_DB_USER` select the local connection.

## Monthly planning metrics

Use [GET /metrics](http://localhost:8010/docs#/default/get_metrics_metrics_get) to read the latest stored observations of `microsoft/vscode` plans. A month is a calendar month in strict `YYYY-MM` form.

```sh
curl 'http://localhost:8010/metrics?month=2025-09'
curl 'http://localhost:8010/metrics?month=2025-07&compare_to=2025-06'
curl 'http://localhost:8010/metrics?month=2025-01'
curl 'http://localhost:8010/metrics?month=2025-09&include_targets=true'
```

| Parameter | Behavior |
|---|---|
| `month` | Required reporting month. Each checklist line counts once, including nested and unlinked lines. |
| `compare_to` | Optional earlier month. The comparison contains its full baseline and signed deltas. The current month appears once under `metrics`. |
| `include_targets` | Defaults to `false`. Set to `true` to include recurring identities and their snapshot IDs and one-based source lines in both months. |

`metrics` reports checked and deferred counts as fractions of all rows. Non-deferred completion and blocking use only non-deferred rows for both numerator and denominator. Rates are unrounded fractions. `comparison` is null unless requested. Its deltas are current minus baseline, in rows or percentage points (`_pp`).

`recurrence` always compares with the immediately preceding calendar month, even for a nonconsecutive comparison. It counts distinct (owner, repository, number) targets across all linked repositories. The rate is the shared count divided by the current target count. Newly referenced means absent from the previous month. For September 2025, 46 of 51 targets also appeared in August.

Plan URLs, snapshot IDs, observation timestamps, hashes and parser versions identify the evidence. A missing historical plan or extraction returns HTTP 200 with a coverage status and nulls for unknown measures. An extracted empty set has zero counts. A zero denominator gives a null rate. When details are requested, unknown overlap gives `null` and known zero overlap gives `[]`.

Invalid dates, comparison order or boolean values return 422. A missing current plan returns 404. Database unavailability or a missing current extraction returns 503.

## Public dataset

Repeated starts reuse the existing volume. Changing the SQL file does not update an initialized database. Run `make verify` to compare the stored evidence with the original baseline in a read-only transaction.

The SQL was exported with PostgreSQL 16.16 from an isolated copy of `flowlens-demo_records` at migration `0006_execution_evidence`. The nine application tables contain **2,136 rows**. The export preserves source IDs, observation times, content hashes, links and sequence positions. It excludes migration bookkeeping, roles, ownership, grants and connection settings.

The plans cover January–November 2025. Only eight issues and pull requests have snapshots, and none has a complete timeline.

Baseline file SHA-256 is `4f596e176c6d897bc3aa016727226d378093eddec7329703ade8db1ae34dfc81`.
