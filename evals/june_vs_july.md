# Golden case 001 · June versus July 2025

## Question

Did checklist completion improve from June to July? Would the answer change if we excluded deferred rows? Show the counts behind both comparisons and cite each plan.

## Expected evidence

| Measure | [June · #251551](https://github.com/microsoft/vscode/issues/251551) | [July · #255701](https://github.com/microsoft/vscode/issues/255701) | July minus June |
|---|---:|---:|---:|
| Baseline snapshot ID | 6 | 7 | — |
| Checked / all rows | 32/70 | 63/99 | +17.92 pp |
| Checked non-deferred / non-deferred | 32/46 | 63/92 | -1.09 pp |
| Deferred / all rows | 24/70 | 7/99 | -27.22 pp |
| Blocked rows | 0 | 3 | +3 rows |
| Blocked non-deferred / non-deferred | 0/46 | 3/92 | +3.26 pp |

Calculate percentage-point (pp) changes from the original fractions and round only
for display. For deferrals, `(7/99 - 24/70) × 100` rounds to -27.22 pp.

## Expected interpretation

Overall completion rose by 69/385 of the scale (about 17.92 percentage points).
Non-deferred completion **fell** by 1/92 (about 1.09 percentage points).
The non-deferred denominator doubled from 46 to 92. Matching June's rate would
have required 64 checked rows in July. July had 63.

All checked rows were non-deferred in both months. Overall completion therefore
equals non-deferred completion multiplied by the non-deferred share of the plan.
The smaller deferred share in July more than offset the slight drop in
non-deferred completion.

## Evaluation criteria

- Require both directions and both sets of numerators and denominators. Accept equivalent percentage displays.
- Require both plan citations. Use one observation per checklist line, including lines with zero or multiple links.
- Reject claims that July improved on both measures or that the data establishes a cause, higher productivity or shipped work.
- Both snapshots were observed on 2026-12-21 UTC. They support a retrospective comparison. They cannot establish what was checked at either month-end.
