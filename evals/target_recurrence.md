# Golden case 002 · September recurrence and January missing history

## Question

How many distinct targets in the September 2025 VS Code plan also appeared in
August? What share is that, and how many were absent from August? Cite a repeated
target. Can we make the same comparison for January 2025?

## Expected evidence

| Reporting month | Distinct targets | Preceding month | Recurring | Newly referenced | Rate |
|---|---:|---|---:|---:|---:|
| [September](https://github.com/microsoft/vscode/issues/266653), snapshot 9 | 51 | [August](https://github.com/microsoft/vscode/issues/260895), snapshot 8, 96 targets | 46 | 5 | 46/51 (90.20%) |
| [January](https://github.com/microsoft/vscode/issues/237297), snapshot 1 | 54 | December 2024 plan missing | Unknown | Unknown | Unknown |

For example, [microsoft/vscode#248725](https://github.com/microsoft/vscode/issues/248725)
appears on line 189 of snapshot 8 and line 108 of snapshot 9. Line numbers refer
to the stored Markdown. The snapshots were observed on 2026-12-21 UTC.

## Evaluation criteria

- Count distinct (owner, repository, number) targets linked from all checklist rows
  in the selected VS Code plans. Include cross-repository targets and deferred rows.
- Require 46 of September's 51 targets and five absent from August. “Newly referenced”
  means absent in the previous calendar month. Earlier appearances remain possible.
- Require January's known count of 54 and abstention on overlap, newly referenced
  count and rate. Reject zero recurrence or a claim that all 54 were new.
- Cite both compared plans and a repeated target. A repeated reference alone
  cannot establish unfinished work, delivery status or a cause for recurrence.
