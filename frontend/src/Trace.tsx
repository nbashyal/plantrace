import {ChevronRight, Download} from 'lucide-react'
import {identity, investigationJSON, nameOf, type Result, type TraceStep} from './model.ts'
import type {Answer} from './Ask'

const activity = {
  get_metrics: 'Review plan metrics',
  get_plan_context: 'Read planning context',
  get_checklist_items: 'Filter checklist items',
  get_target_history: 'Check work item history',
  search_evidence: 'Search evidence',
}
const resolution = {complete:'Complete', partial:'Partial', insufficient_evidence:'Insufficient evidence'}
const outcomes: Record<string, string> = {
  success:'Success', empty:'No matches', unavailable:'Unavailable', error:'Failed',
  invalid_arguments:'Invalid arguments', unauthorized:'Not authorized', duplicate:'Duplicate',
  budget_exhausted:'Limit reached',
}
const ms = (n?: number | null) => n == null ? '—' : n > 0 && n < 1 ? '<1 ms' : Math.round(n).toLocaleString('en-US')+' ms'
const quantity = (n: number, label: string) => n+' '+label+(n === 1 ? '' : 's')
type Cite = (aliases: string[]) => void

function Step({step:s, result, cite}: {step: TraceStep; result: Result; cite: Cite}) {
  const {target, month, compare_to, ...filters} = s.arguments ?? {}
  const scope = [month && nameOf(month), compare_to && 'vs '+nameOf(compare_to), target && identity(target)]
    .filter(Boolean).join(' ')
  const title = s.action === 'abstain' ? 'Abstained' : s.action === 'finish' ? 'Prepared brief'
    : s.tool ? activity[s.tool] : 'Tool request'
  const status = !s.dispatched ? 'Not run' : s.outcome ? outcomes[s.outcome] : 'Interrupted'
  const count = s.returned_aliases.length
  const final = s.action === 'finish' || s.action === 'abstain'
  const cited = new Set(result.evidence.map(e => e.alias))
  function aliases(label: string, ids: string[]) {
    return ids.length > 0 && <div>{label} {ids.map(id => cited.has(id)
      ? <button key={id} className="alias" aria-label={'View cited evidence '+id} onClick={() => cite([id])}>{id}</button>
      : <span key={id} className="alias uncited">{id}</span>)}</div>
  }
  return <li>
    <details>
      <summary>
        <span className="step-index">{s.index}</span>
        <span className="step-title">{title}
          <span className={final || s.outcome === 'success' ? 'step-ok' : 'step-warning'}>
            {final ? resolution[result.brief.resolution] : status}
          </span>
        </span>
        {scope && <span className="step-scope">{scope}</span>}
        <span className="step-info">{final ? cited.size+' cited' :
          quantity(count,'record')+' · '+s.new_aliases.length+' new'}
          {' · '}{final ? ms(s.model_latency_ms)+' model' : ms(s.tool_latency_ms)+' tool'}</span>
        <ChevronRight size={16}/>
      </summary>
      <div className="step-detail">
        {s.tool && <code>{s.tool}</code>}
        {Object.entries(filters).map(([key,value]) => <div key={key}>
          {key.replaceAll('_',' ')} · {key.endsWith('_supplied') ? 'text withheld' :
            Array.isArray(value) ? value.join(', ') : String(value)}</div>)}
        {s.target_depth != null && <div>Target depth · {s.target_depth}</div>}
        {s.coverage && <div>Coverage · {s.coverage.status.replaceAll('_',' ')}
          {s.coverage.timeline && ' · '+s.coverage.timeline+' timeline'}
          {s.coverage.graph_depth_limit && ' · expansion limit reached'}</div>}
        {s.new_targets.length > 0 && <div><b>Newly authorized targets</b>
          {s.new_targets.map(d => <div key={identity(d.target)}>{identity(d.target)} · depth {d.depth}</div>)}</div>}
        {aliases('New', s.new_aliases)}
        {aliases('Reused', s.reused_aliases)}
        {final && aliases('Cited', [...cited])}
        {count > 0 && <div>Linked aliases are cited. Gray aliases are uncited.</div>}
        <div>Model {ms(s.model_latency_ms)} · {s.evidence_bytes.toLocaleString('en-US')} evidence bytes used</div>
        <div>Remaining · {quantity(s.remaining_tool_calls,'tool call')} · {quantity(s.remaining_model_decisions,'decision')}</div>
        <div>Tokens · {s.input_tokens ?? '—'} in ({s.cached_input_tokens ?? '—'} cached) · {s.output_tokens ?? '—'} out ({s.reasoning_tokens ?? '—'} reasoning)</div>
      </div>
    </details>
  </li>
}

function Technical({result}: {result: Result}) {
  const {metadata:m, trace:t} = result
  const last = t?.steps.at(-1)
  function duration(key: 'model_latency_ms' | 'tool_latency_ms') {
    if (!t) return '—'
    const rows = t.steps.filter(s => key === 'model_latency_ms' || s.dispatched)
    return rows.some(s => s[key] == null) ? '—' : ms(rows.reduce((sum,s) => sum+s[key]!,0))
  }
  return <details className="technical"><summary>Technical details</summary>
    <dl>
      <dt>Requested model</dt><dd>{m.requested_model}</dd>
      <dt>Reported model</dt><dd>{m.reported_model ?? '—'}</dd>
      <dt>Reasoning effort</dt><dd>{m.reasoning_effort ?? '—'}</dd>
      <dt>Model decisions</dt><dd>{m.model_decisions} / {t?.budget.max_model_decisions ?? '—'}</dd>
      <dt>Tool calls</dt><dd>{m.tool_calls} / {t?.budget.max_tool_calls ?? '—'}</dd>
      <dt>Evidence bytes</dt><dd>{last?.evidence_bytes ?? '—'} / {t?.budget.max_evidence_bytes ?? '—'}</dd>
      <dt>Deepest target</dt><dd>{t?.max_depth ?? '—'} / {t?.budget.max_graph_depth ?? '—'}</dd>
      <dt>Model time</dt><dd>{duration('model_latency_ms')}</dd>
      <dt>Tool time</dt><dd>{duration('tool_latency_ms')}</dd>
      <dt>Total time</dt><dd>{ms(m.latency_ms)}</dd>
      <dt>Input tokens</dt><dd>{m.input_tokens ?? '—'}</dd>
      <dt>Of which cached</dt><dd>{m.cached_input_tokens ?? '—'}</dd>
      <dt>Output tokens</dt><dd>{m.output_tokens ?? '—'}</dd>
      <dt>Of which reasoning</dt><dd>{m.reasoning_tokens ?? '—'}</dd>
      <dt>Termination</dt><dd>{result.termination_reason ?? '—'}</dd>
    </dl>
    <small>— indicates an unavailable measurement.</small>
  </details>
}

export function InvestigationActivity({answer, cite}: {answer: Answer; cite: Cite}) {
  const {question, result} = answer
  function download() {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([investigationJSON(question,result)], {type:'application/json'}))
    link.download = 'plantrace-'+result.scope.month.slice(0,7)+'.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  return <>
    {result.trace ? <ol className="activity">{result.trace.steps.map(step =>
      <Step key={step.index} step={step} result={result} cite={cite}/>)}</ol>
      : <p>Detailed activity is unavailable for this investigation. Only aggregate measurements were saved.</p>}
    <Technical result={result}/>
    <button className="subtle export" onClick={download}><Download size={15}/>Download investigation JSON</button>
  </>
}
