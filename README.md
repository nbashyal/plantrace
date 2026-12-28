# PlanTrace

Run `make start` from this directory with GNU Make and Docker Compose v2 or later. Open the [engineering review dashboard](http://localhost:8010/), [Swagger UI](http://localhost:8010/docs) or [the OpenAPI schema](http://localhost:8010/openapi.json). Docker builds the React and TypeScript dashboard with Node 24, serves it from the Python 3.12 API and runs PostgreSQL 16. The first build needs access to the base images, npm and Python packages. No host Node, Python or FlowLens installation is required.

The dashboard opens on September versus August 2025. Select a metric to inspect its sources or search recurring work items. Demo mode offers a recorded September AI brief alongside the local metrics. **Ask PlanTrace** lets you prepare a question and choose a date. Only **Investigate** in Live AI mode submits a paid request. Changing either dashboard month clears the current review.

Dates include the selected day in UTC. The frozen dataset’s latest GitHub revision is April 29, 2026. Coverage varies by item and plans may include later edits.

| Command | Effect |
|---|---|
| `make start` | Build the API and wait for both services to be healthy. An empty `plantrace_baseline` volume loads [data/baseline.sql](data/baseline.sql) once. |
| `make verify` | Run [scripts/verify.sql](scripts/verify.sql) to check source counts, full-row SHA-256 digests, identity sequences, constraints and indexes. |
| `make psql` | Open an administrative SQL session inside the container. Exit with `\q`. |
| `make test` | Run pytest and frontend tests in Docker with networking disabled. The dashboard build checks TypeScript and bundles with Vite. |
| `make eval` | Run the offline scripted evaluations, cutoff checks and evidence ablations. |
| `make logs` | Follow the last 100 lines and new output from both services. |
| `make stop` | Stop both services and retain the database volume. |
| `make blockers MONTH=2025-10` | Check linked blockers against public GitHub using the running API and curl. |
| `make setup-ai` | Optionally store an OpenAI key using a hidden Bash prompt. |
| `make hosted` | Enable hosted investigations through `POST /insights` on the local API. |
| `make investigate` | Opt in to one hosted investigation using the local evidence and the OpenAI Responses API. |

## Reassess historical blockers

After `make start`, run `make blockers MONTH=2025-10` or request
`GET /blockers/live?month=2025-10`. No credentials or AI calls are required.
The endpoint checks current GitHub issue and pull request states for links on
explicitly blocked plan rows, including deferred work. Review closed items with
their owners before carrying a blocker forward. Closure alone cannot establish
delivery, deployment or resolution of a dependency.

Match each observation's `linked_targets` to `targets` by owner, repository and
number. The closed fraction divides closed items by successfully checked distinct
items and is null without verified states. Partial results and empty plans return
200. Missing months return 404 and invalid parameters return 422. If every lookup
fails, inspect the target reasons in the 502 response (503 for rate limits, 504
for timeouts). Missing planning data or a database outage can also return 503.

Only this endpoint contacts GitHub. It checks the first five distinct items in
plan order, with four concurrent requests per process and no retries. The frozen
plans have at most four linked blockers per month. Successful results keep their
original timestamps for five minutes in a 64-entry process-local cache. Repeated
requests can therefore show slightly older states. Nothing is written to the
database or used by historical investigations.

For optional authentication, set `PLANTRACE_GITHUB_TOKEN_FILE` to a file outside
the repository containing a read-only, public-repositories-only GitHub token.
Run `docker compose -f compose.yaml -f compose.github.yaml up -d --build --wait`
to mount it as a secret for the API only. Return to anonymous access with `make start`.

## Optional hosted insights

Use `GET /metrics` independently for deterministic counts and rates. Use
`POST /insights` for a management brief with cited findings, possible explanations
and recommended actions. Normal startup, verification, tests and scripted
evaluations need no OpenAI credentials. The HTTP tests mock provider traffic.

For hosted HTTP or CLI use, run `make setup-ai` once as your regular user.
It creates `$HOME/.config/plantrace/openai_api_key` with mode 0600 and refuses
to overwrite a file. To use an existing key instead, export
`PLANTRACE_OPENAI_KEY_FILE` with its absolute path outside the repository.
The hosted API runs with your numeric user ID to read the private file.
The live Compose overlay sets `PLANTRACE_HOSTED_ENABLED=true` and mounts the
file as a read-only Docker secret only in the API container. Keep key contents
out of environment variables and shell arguments. Each investigation sends the
question, scope, tool history and selected evidence to OpenAI and may incur
charges. There is no response cache. Keep the unauthenticated API on loopback.

```sh
make hosted  # Startup alone never runs inference. Use make start to return to Demo mode.
```

Defaults are `gpt-5.4-mini`, unspecified reasoning effort, four tool calls and
five model decisions. To start with the evaluation candidate instead, run

```sh
PLANTRACE_OPENAI_MODEL=gpt-5.4 PLANTRACE_OPENAI_REASONING_EFFORT=low \
PLANTRACE_MAX_TOOL_CALLS=5 PLANTRACE_MAX_MODEL_DECISIONS=6 make hosted
```

Both configurations allow two graph hops, 64 KiB of model-facing evidence and
30 seconds per investigation. `PLANTRACE_INSIGHTS_CONCURRENCY` defaults to two
active investigations per process. Additional requests fail immediately.
All three count settings require positive integers. Run `make start` to return
to credential-free mode.

### HTTP requests and results

```sh
curl -sS http://localhost:8010/insights -H 'Content-Type: application/json' \
  -d '{"question":"How did checklist completion change?","month":"2025-09","compare_to":"2025-08","cutoff":"2025-11-26T00:00:00Z"}'
curl -sS http://localhost:8010/insights -H 'Content-Type: application/json' \
  -d '{"question":"What happened to October’s blocked Python work?","month":"2025-10","cutoff":"2025-11-26T00:00:00Z"}'
```

Supply 1–2,000 characters after trimming, a strict `YYYY-MM` month, an optional
earlier `compare_to` and an ISO timestamp with `T` and a UTC offset or `Z`.
The exclusive cutoff bounds execution history. Planning snapshots are
retrospective. An optional `target` such as
`{"owner":"microsoft","repository":"vscode-python-environments","number":938}`
must match a direct checklist link in one of the requested plans. Unknown
fields are rejected. The server controls model settings and budgets.

HTTP 200 includes `termination_reason`, normalized `scope` (month starts and UTC),
`brief`, `evidence` and `metadata`. Match claim citations and counterevidence to
evidence aliases in first-use order. Metadata includes models, effort, calls,
decisions, elapsed milliseconds and token totals. A missing measurement makes
that total null. See [Swagger UI](http://localhost:8010/docs) for full schemas.

These abbreviated responses come from scripted decisions over the frozen data.
The comparison completed with a reproducible change in checklist completion.

```json
{"termination_reason":"finished","brief":{"resolution":"complete",
  "summary":{"text":"Completion fell by 25.10 pp.","citations":["E1"],
    "confidence":{"score":5,"label":"Established","rationale":"Computed from both plans.","counterevidence":[],"evidence_needed":null}}},
 "evidence":[{"alias":"E1","type":"period_comparison"}]}
```

The October example has direct evidence for the merge and a gap in release coverage.

```json
{"termination_reason":"finished","brief":{"resolution":"partial",
  "summary":{"text":"The replacement merged. Deployment is unverified.","citations":["E14"],
    "confidence":{"score":5,"label":"Established","rationale":"The PR timeline records integration.","counterevidence":[],"evidence_needed":null}},
  "limitations":["Partial timelines."]},
 "evidence":[{"alias":"E14","type":"execution_event","occurred_at":"2025-11-25T20:09:51Z"}]}
```

An explicit abstention also returns 200 with `resolution: insufficient_evidence`,
limitations, null summary and hypothesis, and no claims, scores or evidence.
Operational errors return a safe `detail` and, when the loop failed, its
`termination_reason`. They contain no brief. A failed tool call still permits
a cited answer from other evidence. If the investigation instead abstains
after a tool error, the endpoint reports dependency failure (503).

| HTTP | Meaning |
|---|---|
| 404 / 422 | Reporting plan absent / invalid request, period order or target scope. |
| 500 / 502 | Internal application failure / provider rejection, invalid decision or unresolved citation. |
| 503 | Hosted mode disabled, saturation, unavailable dependency or exhausted `tool_calls`, `model_decisions` or `evidence_bytes`. |
| 504 | Investigation deadline or upstream timeout. |

If hosted initialization fails, metrics remain independent. Correct the
configuration or dependency and restart the hosted API.

### One-off CLI investigation

```sh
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
and response storage disabled. A successful run reports `termination_reason`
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

The API runs as a non-root user and binds to host loopback on port 8010. PostgreSQL has networking disabled. Only its Unix socket directory is shared with the API. The API uses `plantrace_reader` with SELECT on the nine tables. Only the test fixture role also gets temporary views. Socket peer checks restrict administrative access to the database container's `postgres` user and fixture access to the test user. Use `make start` once after upgrading an existing volume to install [the roles](scripts/roles.sql) without reloading data.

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
