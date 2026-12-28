# PlanTrace

PlanTrace helps engineering managers understand why delivery signals change and decide where intervention is needed.

Compare iteration plans, investigate recurring work and trace historical blockers through GitHub issues, pull requests and developer discussions. AI-generated recommendations include supporting evidence, confidence assessments and explicit uncertainty.

The application combines deterministic analytics with a bounded, tool-calling AI agent over public Microsoft VS Code collaboration data.

![September engineering review showing the completion decline, recurring work and work composition](docs/images/dashboard.png)

## Quick start

Use GNU Make and Docker with Linux containers and Compose supporting `up --wait --wait-timeout`. From the repository root, run

```sh
make start
```

Open **[localhost:8010](http://localhost:8010)**. Docker builds the dashboard and API and initializes PostgreSQL with public evidence. The first build downloads images and packages. No local Python or Node installation is required.

Run `make stop` to stop both services and retain the database.

## Try PlanTrace

- **Demo mode requires no credentials.** On the default September 2025 vs August 2025 dashboard, select **View recorded AI brief**. Explore the saved response and its citations without calling a model.
- **Ask your own question.** [Enable Live AI](#enable-live-ai) with your OpenAI API key, refresh the dashboard and select **Ask PlanTrace**. Investigations may incur charges.

### Did engineering performance improve in July?

Select **July 2025** against **June 2025**. Overall completion rose from 32/70 to 63/99 (**+17.92 percentage points**). Excluding deferred work, completion fell from 32/46 to 63/92 (**−1.09 points**). Deferred rows fell from 24 to 7. Check the denominator before judging performance.

### Why did completion fall in September?

Follow the recorded brief’s citation to the [September plan](https://github.com/microsoft/vscode/issues/266653). It allowed only one development week.

Completion fell from 55/106 to 15/56 (**−25.10 points**). Fewer rows were deferred (21 to 19), yet their share rose from 19.81% to 33.93%. Ask owners how much development time the next plan allows before setting scope. The schedule offers a plausible explanation, but the data cannot isolate its effect.

### Should I escalate October’s Python environments blocker?

In Live AI, open **Ask PlanTrace** and choose **Does the October Python environments blocker still require escalation?** This sets October 2025, clears the comparison and selects November 25.

1. Change **Custom date** to `2025-11-07` and select **Investigate**. The extension issue had closed, but a [November 5 comment](https://github.com/microsoft/vscode-python-environments/issues/938#issuecomment-3492360091) identified outstanding Python Environment Tools (PET) work.
2. Select **Investigate another date**, enter `2025-11-25` and run the same question. PET [PR #261](https://github.com/microsoft/python-environment-tools/pull/261) closed in favor of [#263](https://github.com/microsoft/python-environment-tools/pull/263), which subsequently merged. That establishes integration. Release and deployment remain unverified.

Dates include the selected UTC day. Model responses vary and can miss evidence.

### Are historical blockers still open?

Before carrying a blocker into the next plan, check its current GitHub status. With PlanTrace running and curl installed, run

```sh
make blockers MONTH=2025-10
```

PlanTrace uses the GitHub REST API to check up to five distinct issues or pull requests linked from blocked rows. The **closed fraction** divides closed items by all successfully checked items. PlanTrace caches successful lookups for five minutes and keeps them separate from historical evidence. Closure alone cannot confirm delivery or resolution.

## Enable Live AI

Run as a regular user in an interactive terminal with Bash.

```sh
make setup-ai
make hosted
```

The hidden prompt creates `$HOME/.config/plantrace/openai_api_key` with mode `0600` and refuses to overwrite it. To reuse your own file, skip setup and run `export PLANTRACE_OPENAI_KEY_FILE="/path/to/private/key"` before `make hosted`. Docker mounts the file read-only in the API container.

Startup runs no inference. Refresh the dashboard after switching modes. Each investigation can incur charges and sends the question, scope, instructions, schemas, tool history and selected evidence to OpenAI. Use public questions only. Run `make start` to restore Demo mode.

Defaults are `gpt-5.4-mini`, reasoning effort unspecified, four tool calls and five model decisions. For multi-hop questions, try `gpt-5.4` with low reasoning effort and an extra lookup and decision.

```sh
PLANTRACE_OPENAI_MODEL=gpt-5.4 \
PLANTRACE_OPENAI_REASONING_EFFORT=low \
PLANTRACE_MAX_TOOL_CALLS=5 \
PLANTRACE_MAX_MODEL_DECISIONS=6 \
make hosted
```

## How it works

```mermaid
flowchart TD
  UI["React + TypeScript dashboard"] --> API["FastAPI"]
  API --> Metrics["Deterministic analytics"]
  API --> Agent["Bounded investigation loop"]
  API --> Live["Live blocker check"]
  Live --> GitHub["GitHub REST API"]
  Live --> DB[("Frozen PostgreSQL evidence")]
  Agent <--> Model["OpenAI Responses API"]
  Agent --> Metrics
  Agent --> Search["Evidence retrieval + BM25"]
  Agent --> History["Historical relationships"]
  Metrics --> DB
  Search --> DB
  History --> DB
  Agent --> Registry["Evidence registry + citation resolution"]
  Registry --> Result["Management brief + investigation trace"]
```

The model chooses what to investigate. Application code authorizes and executes actions, checks evidence identities and enforces limits. One agent can follow leads and reassess them without coordinating separate evidence registries. Each decision gets the accumulated context. PostgreSQL connections are released before inference.

| Tool | Evidence returned |
|---|---|
| `get_metrics` | Counts, rates, comparisons and recurrence |
| `get_plan_context` | Plan introductions and sections in source order |
| `get_checklist_items` | Filtered rows, parent context and explicit links |
| `search_evidence` | Lexically ranked passages within the permitted scope |
| `get_target_history` | Dated events, coverage and eligible neighbors |

Checklist links authorize starting targets. Dated relationships can authorize neighbors up to two hops away. Direct history remains accessible at that depth. Each investigation has 64 KiB for model-facing evidence and 30 seconds. Rejected attempts consume calls.

## Data and analytical signals

A frozen SQL export of public GitHub data covers January–November 2025. Eleven `microsoft/vscode` plan snapshots contain 799 checklist observations and 458 distinct linked targets. Eight work items have snapshots. Timeline coverage is partial for five and unknown for three, with 63 stored events overall.

Plans are retrospective and can reflect later edits. Execution events and relevant revisions must precede the exclusive cutoff. A cross-reference establishes a connection. A dependency needs explicit support.

- **Overall completion** divides checked rows by all rows, counting each once regardless of links.
- **Non-deferred completion** excludes deferred rows from both counts to expose changes in scope.
- **Deferral rate** is the share under deferred headings. **Blocked** requires an explicit annotation and can overlap deferral.
- **Recurrence** is the share of distinct current targets also referenced the previous calendar month (46/51 in September). Repetition alone cannot establish unfinished work. Check marks cannot establish productivity or delivery.

## Investigations and confidence

Briefs separate cited observations, recommendations, an optional hypothesis and limitations. The model rates the conclusion and hypothesis separately, giving reasons, counterevidence and evidence gaps. It can return a partial answer or abstain without a score.

| Recorded September AI brief | October timeline with a mocked provider |
|---|---|
| ![Recorded recommendation, citations and uncertainty](docs/images/brief.png) | ![Scripted checklist lookup and three history calls](docs/images/timeline.png) |

The model uses an ordinal rubric. **1 Speculative** requires major assumptions. **2 Weak** has material gaps. **3 Moderate** is plausible with limitations. **4 Strong** has direct or converging support with little uncertainty. **5 Established** requires direct authoritative evidence or reproducible computation. PlanTrace validates structure and citation identities and derives labels. Semantic support requires review. Scores are uncalibrated.

Open **How PlanTrace investigated** to inspect tool outcomes, new and reused evidence, target discovery and cited sources. The recording has aggregate measurements only. Investigation history stays within the request. **Download investigation JSON** explicitly saves a local copy including your question.

## API

Explore [Swagger UI](http://localhost:8010/docs) or the [operations reference](docs/architecture.md).

| Endpoint | Purpose |
|---|---|
| `GET /metrics` | Reporting month, optional comparison and recurring targets |
| `POST /insights` | Hosted brief, cited sources, usage and trace |
| `GET /blockers/live` | Current GitHub states for a planning month |
| `GET /capabilities` | Local hosted availability |
| `GET /health` · `GET /ready` | Application liveness and database readiness |

```sh
curl 'http://localhost:8010/metrics?month=2025-07&compare_to=2025-06'

# Hosted only. This may incur charges.
curl http://localhost:8010/insights -H 'Content-Type: application/json' \
  -d '{"question":"How did completion change?","month":"2025-09","compare_to":"2025-08","cutoff":"2025-11-26T00:00:00Z"}'
```

## Testing and evaluation

```sh
make test     # Backend and frontend regression tests, type check and build
make eval     # Scripted investigations, temporal replay and evidence ablations
make verify   # Frozen database integrity
```

Scripted cases exercise the real tools with predetermined decisions. Replay tests cutoff boundaries. Ablations remove sources to measure evidence gaps. The [evaluation guide](evals/README.md) covers acquisition, citation integrity, resolution, confidence ranges and resource use. Human review checks live tool choices and claim meaning.

For a matching October dashboard export, run `make eval-saved CASE=python-late < plantrace-2025-10.json`. Only cited records include verifiable sources. Uncited aliases alone cannot establish acquisition recall.

## Engineering trade-offs and limitations

Frozen evidence makes comparisons repeatable but leaves gaps in execution history. Hosted startup loads and tokenizes the corpus once. Requests reuse it and a database pool. Lexical search can miss paraphrases, and budgets can end a promising investigation. Hosted answers vary in cost, latency and content. PlanTrace does not cache them. Keep the unauthenticated service on loopback.

## What I would build next

**With one more day**, I’d add an opt-in local review log for sanitized investigation traces. Managers could mark a recommendation useful or flag missing evidence. I’d retain canonical source identities for uncited results so reviewers could distinguish evidence the agent never retrieved from evidence it retrieved but overlooked.

**Longer term**, I’d use that feedback for continuous evaluation. I’d turn reviewed failures into versioned cases, test model, prompt and retrieval changes on held-out cases, and define monitoring and rollback thresholds. I’d also expand GitHub history incrementally, evaluate hybrid search and calibrate confidence against human annotations.

## AI assistance

AI coding assistants helped implement, test and debug the service, iterate on the interface and prepare documentation. At runtime, the optional hosted model selects investigation actions and writes the brief.
