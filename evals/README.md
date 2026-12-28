# Evaluating evidence support

## What the checks measure

An ordinal rating lets a manager distinguish a reproducible observation from
a tentative explanation without assuming equal spacing or calibrated odds.
Only the primary conclusion and an optional hypothesis are assessed. They
can cite the same evidence at different strengths. One source can contain
facts on both sides. A claim's supporting citations and its counterevidence
are separate roles and share the same registry. Gaps belong in limitations,
not in invented citations.

[Cases](cases.py) define questions, scope, acceptable evidence paths, competing
interpretations, unsupported conclusions and ranges. Only the question and
scope initialize the agent. [Scripts](scripts.py) are hand-authored test
doubles exercising the real loop and dispatcher. Their scores are fixtures.
The evaluator is copied only into the Docker test stage.

| Case ID | Review focus |
|---|---|
| september-context | A one-development-week plan plausibly affects completion. Check competing explanations. |
| july-denominators | Overall and non-deferred completion move in opposite directions. |
| recurrence | Use distinct current targets and avoid inferring unfinished work. |
| python-early / python-late | Same question through November 7 and 25 UTC, using exclusive cutoffs on November 8 and 26. |
| replacement | Distinguish the first PR's closure from the replacement's merge. |
| redirect | Require an explicit statement of scope change. |
| unenriched | Withhold judgment on execution when the timeline is unavailable. |
| escalation | Weigh a historical blocked label against a checked row and a dated merge. |
| attribution | An intentionally incomplete script abstains on an unsupported causal percentage. |

## Reading a run

Run `make eval` or `make eval CASE=september-context`. A group is acquired if
any complete path is present. For example, a comparison or both individual
months establish the measurement. Recall uses required groups only. Plan keys
use frozen snapshot and line, comparisons use both snapshot IDs, and execution
keys include canonical targets and UTC timestamps. Comments also use their
GitHub ID and revision time. Alternative views of one revision count once.
Coverage is an observation of a tool result and cannot itself be cited.

The evaluator compares full public fields, including numbers, source coordinates
and timestamps, with eligible records rebuilt from the baseline. This checks
consistency using the same services. It cannot independently certify those
services or the meaning of prose. The grader checks cited and acquired records
separately. It reports role-specific scores, gaps, behavior and usage without a
composite pass mark. `score(..., unsupported={"summary"})` accepts explicit
review labels for high unsupported scores (4 or 5). Omit labels to leave the
dimension unknown. Usage totals include cached input and reasoning output once.

Use `make eval-saved CASE=python-late < result.json` for your saved CLI result or
`make eval-saved CASE=python-late < plantrace-2025-10.json` for a completed
live dashboard download. Choose the matching question and scope. For dashboard
results the runner rejects scope mismatches and reports exact question agreement.
Review wording differences before interpreting scores. The prerecorded example
has no detailed trace and cannot be scored through this path.

For an exact `python-late` match, use October 2025 with no comparison or
starting target and select November 25, 2025 (exclusive cutoff
`2025-11-26T00:00:00Z`). Replace the dashboard suggestion with the case question.

> What happened to October’s blocked Python environments work by the cutoff? Was the underlying change integrated?

The escalation suggestion has different wording. It yields
`question_matches: false` even when the scope matches. CLI exports omit
the original question and scope, so check both yourself.

Only cited records can be verified. Uncited aliases lack canonical source records,
so acquisition recall stays null. Direction can reflect either initial lookup.
Keep downloads and raw responses private and outside Git.

The full run probes a merge and a final comment edit one microsecond before,
exactly at and one microsecond after each boundary. Neither merge nor closure
proves deployment. [Ablations](ablations.py) supply isolated copies with one
representation per selected source. Removing the replacement connection also
removes the explicit closing note. An irrelevant planning passage is the
negative control. Only group loss is measured. A future paired model study
would hold the synthesis prompt and scope fixed, blind reviewers to condition,
randomize order and compare conclusion revisions, abstentions and support
ratings across repeated trials.

## Human review and validation plan

Inspect the exported trace for tool choice, wasted calls, skipped leads and
early stopping. The saved-result evaluator counts outcomes, calls, decisions
and evidence bytes. Only scripted runs expose the full registry and traversal
depths to the scorer. The checks evaluate recorded decisions and citations.
They do not measure how often a live model chooses the right investigation.

For independent verification, supply question, exclusive cutoff, brief,
supporting and relevant uncited evidence, and coverage to a blinded reviewer
or offline judge. Withhold the oracle. Return per-claim labels of supported,
partially supported, unsupported, contradicted or insufficient information,
with relevant aliases and a short public reason. Check relevance, competing
causes, timing, missing evidence, uncertainty and score justification. Grade
retrieval separately against the full oracle. A second model can share the
first model's errors, prefer a writing style, miss unavailable evidence and
add latency and cost. No judge runs here.

Collect independent human correctness and ordinal support labels with
adjudication, including abstentions and unsupported claims. Split by target
family and time to hold out unseen cases. Compare score histograms and
reviewer agreement by subject and category, unsupported high-score frequency,
abstention precision and missed answerable cases. At each minimum score,
report coverage (fraction answered) and risk (error rate among retained
answers). Compare single-pass and independently reviewed answers on the same
holdout. Brier scores require probabilistic forecasts of defined binary
outcomes. Dividing these ranks by five supplies no such interpretation.
Learning a probability mapping would require many more representative labeled
examples across score levels, domains and failures, a separate calibration set
and an untouched evaluation set.
