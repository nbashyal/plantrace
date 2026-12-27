// The bundled planning dataset covers eleven consecutive reporting months.
export const months = Array.from({ length: 11 }, (_, i) => '2025-' + String(i + 1).padStart(2, '0'))
export const nameOf = (month: string, year = true) =>
  new Date(month.slice(0, 7) + '-01T00:00:00Z').toLocaleDateString('en-US', {
    month: 'long', year: year ? 'numeric' : undefined, timeZone: 'UTC',
  })
export const percent = (value: number | null) => value == null ? '—' : (100 * value).toFixed(1) + '%'
export const points = (value: number | null) =>
  value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(1) + ' pp'
export const change = (current?: number | null, previous?: number | null) =>
  current == null || previous == null ? null : (current - previous) * 100

export interface PlanSource {
  source_url: string
  snapshot_id: number
  observed_at: string
}
type Coverage = 'available' | 'missing_extraction' | 'missing_plan'
export interface Month {
  month: string
  status: Coverage
  sources: PlanSource[]
  total_rows: number | null
  checked_rows: number | null
  deferred_rows: number | null
  non_deferred_rows: number | null
  checked_non_deferred_rows: number | null
  blocked_rows: number | null
  blocked_non_deferred_rows: number | null
  overall_completion_rate: number | null
  non_deferred_completion_rate: number | null
  deferral_rate: number | null
  non_deferred_blocked_rate: number | null
}
export function composition(m: Month) {
  const {checked_non_deferred_rows: checked, non_deferred_rows: active,
    deferred_rows: deferred, total_rows: total} = m
  if (m.status !== 'available' || checked == null || active == null || deferred == null || total == null)
    return null
  return {checked, unchecked: active - checked, deferred, total}
}

export type Target = {owner: string; repository: string; number: number}
export const identity = (t: Target) => `${t.owner}/${t.repository}#${t.number}`
type Reference = {snapshot_id: number; line_number: number}
export interface Recurrence {
  current_month: string
  previous_month: string
  current_sources: PlanSource[]
  previous_sources: PlanSource[]
  previous_status: Coverage
  current_target_count: number | null
  previous_target_count: number | null
  recurring_target_count: number | null
  newly_referenced_target_count: number | null
  recurrence_rate: number | null
  recurring_targets?: (Target & {current_references: Reference[]; previous_references: Reference[]})[] | null
}

interface Comparison {
  baseline: Month
  overall_completion_rate_delta_pp: number | null
  non_deferred_completion_rate_delta_pp: number | null
  deferral_rate_delta_pp: number | null
  non_deferred_blocked_rate_delta_pp: number | null
}
export type Metrics = {metrics: Month; comparison: Comparison | null; recurrence: Recurrence}
type Excerpt = {text: string; start_line: number | null; end_line: number | null; part: number}
export type Evidence = {alias: string} & (
  | {type: 'monthly_metrics'; values: Month}
  | {type: 'period_comparison'; values: Comparison & {current: Month}}
  | {type: 'target_recurrence'; values: Recurrence}
  | (PlanSource & {type: 'checklist_item' | 'plan_intro' | 'plan_section'; month: string; excerpt: Excerpt;
     linked_targets: Target[]; heading_path: string[]})
  | {type: 'work_item' | 'comment'; source_url: string; target: Target; excerpts: Excerpt[];
     created_at: string; updated_at: string | null}
  | {type: 'execution_event'; event_type: string; target: Target; source_url: string;
     occurred_at: string; updated_at: string | null; excerpt: string | null; milestone_title: string | null}
  | {type: 'relationship'; source: Target; destination: Target; source_url: string; destination_url: string;
     event_type: string; occurred_at: string; direction: string; timeline_owner: 'source' | 'destination'}
)
export type Claim = {text: string; citations: string[]}
export type Assessment = Claim & {
  confidence: {score: number; label: string; rationale: string; counterevidence: string[]; evidence_needed: string | null}
}
export interface Result {
  scope: {month: string; compare_to: string | null; cutoff: string; target: Target | null}
  brief: {
    resolution: 'complete' | 'partial' | 'insufficient_evidence'
    summary: Assessment | null
    observations: Claim[]
    hypothesis: Assessment | null
    recommended_actions: Claim[]
    limitations: string[]
  }
  evidence: Evidence[]
  metadata: {requested_model: string; reported_model: string | null; tool_calls: number;
    model_decisions: number; latency_ms: number}
}

export function summary({metrics: m, comparison}: Metrics) {
  const before = comparison?.baseline
  const delta = comparison?.overall_completion_rate_delta_pp
  const label = nameOf(m.month, false)
  if (m.total_rows === 0) return ['No checklist items this month', 'The selected plan has an empty checklist.']
  const headline = delta == null ? `${label} completion was ${percent(m.overall_completion_rate)}`
    : delta === 0 ? 'Completion was unchanged'
    : `Completion ${delta > 0 ? 'rose' : 'fell'} ${Math.abs(delta).toFixed(1)} percentage points`
  const counts = `${m.checked_rows} of ${m.total_rows} items were checked in ${label}`
  const context = before?.status === 'available'
    ? `, compared with ${before.checked_rows} of ${before.total_rows} in ${nameOf(before.month, false)}.`
    : before ? '. Comparison data is unavailable.' : '.'
  const active = m.non_deferred_completion_rate == null ? ''
    : ` Excluding deferred work, completion was ${percent(m.non_deferred_completion_rate)}.`
  return [headline, counts + context + active]
}

export function nextStep(m: Month) {
  const groups = composition(m)
  if (!groups || !groups.total) return 'Check the source plan before drawing conclusions about this month.'
  const n = m.blocked_non_deferred_rows
  if (n) return `Review the ${n === 1 ? 'one non-deferred item marked blocked' : n + ' non-deferred items marked blocked'}. Ask owners what is preventing progress and agree on a next step before the next iteration.`
  if (groups.unchecked) return `Review the ${groups.unchecked} unchecked, non-deferred ${groups.unchecked === 1 ? 'item' : 'items'} with owners. Confirm status and priorities before carrying work forward.`
  if (groups.deferred) return 'Review deferred work with owners before bringing it back into scope.'
  return 'Check the release record with owners before treating completed checklist items as shipped work.'
}
