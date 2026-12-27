import {useEffect, useRef, useState, type ReactNode} from 'react'
import {ArrowUpRight, Check, FileText, Search, X} from 'lucide-react'
import {displayDay} from './dates.ts'
import {identity, nameOf, percent, points, type Evidence, type Month, type PlanSource, type Recurrence} from './model.ts'

export function Drawer({title, close, children}: {title: string; close: () => void; children: ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    const old = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {dialog.close(); document.body.style.overflow = old}
  }, [])
  return <dialog aria-label={title} ref={ref} onCancel={close} onClick={e => {
    if (e.target === ref.current) close()
  }}>
    <div className="drawer">
      <header><h2>{title}</h2><button className="icon-btn" aria-label="Close" onClick={close}><X/></button></header>
      <div className="drawer-body">{children}</div>
    </div>
  </dialog>
}

export function Source({url, children}: {url: string; children: ReactNode}) {
  return url.startsWith('https://github.com/') ?
    <a className="source" href={url} target="_blank" rel="noopener noreferrer">{children}<ArrowUpRight size={15}/></a>
    : <span>{children}</span>
}

function Plan({src, month}: {src: PlanSource; month: string}) {
  return <div className="plan-link">
    <FileText size={17}/><div>
      <Source url={src.source_url}>{nameOf(month)} plan #{src.source_url.split('/').pop()}</Source>
      <small>Snapshot {src.snapshot_id} · Observed {displayDay(src.observed_at)} UTC</small>
    </div>
  </div>
}

export function MonthlyTable({month, baseline}: {month: Month; baseline?: Month}) {
  const data = baseline ? [baseline, month] : [month]
  const rows: [string, (m: Month) => number | string | null][] = [
    ['Checklist items', m => m.total_rows], ['Checked', m => m.checked_rows],
    ['Overall completion', m => percent(m.overall_completion_rate)],
    ['Non-deferred', m => m.non_deferred_rows], ['Checked non-deferred', m => m.checked_non_deferred_rows],
    ['Non-deferred completion', m => percent(m.non_deferred_completion_rate)],
    ['Deferred', m => m.deferred_rows], ['Deferral rate', m => percent(m.deferral_rate)],
    ['Blocked', m => m.blocked_rows], ['Blocked non-deferred', m => m.blocked_non_deferred_rows],
    ['Non-deferred blocked rate', m => percent(m.non_deferred_blocked_rate)],
  ]
  return <>
    <table><thead><tr><th>Measure</th>{data.map(m => <th key={m.month}>{nameOf(m.month,false)}</th>)}</tr></thead>
      <tbody>{rows.map(([label,get]) => <tr key={label}><th scope="row">{label}</th>
        {data.map(m => <td key={m.month}>{get(m) ?? '—'}</td>)}</tr>)}</tbody>
    </table>
    {data.map(m => m.sources.map(s => <Plan key={s.snapshot_id} src={s} month={m.month}/>))}
  </>
}

export function Targets({data: r}: {data: Recurrence}) {
  const [query, setQuery] = useState('')
  const targets = r.recurring_targets?.filter(t => identity(t).toLowerCase().includes(query.trim().toLowerCase()))
  return <>
    <p>{r.recurring_target_count == null ? 'Overlap is unknown because prior coverage is missing.'
      : `${r.recurring_target_count} of ${r.current_target_count} distinct ${nameOf(r.current_month,false)} work items also appeared in ${nameOf(r.previous_month,false)} (${r.previous_target_count} work items). ${r.newly_referenced_target_count} were absent that month.`}</p>
    <p>Recurrence uses the preceding calendar month. A repeated reference alone cannot establish unfinished work.</p>
    {r.current_sources.map(s => <Plan key={s.snapshot_id} src={s} month={r.current_month}/>)}
    {r.previous_sources.map(s => <Plan key={s.snapshot_id} src={s} month={r.previous_month}/>)}
    {!!r.recurring_targets?.length && <>
      <label className="find"><Search size={17}/><input type="search" placeholder="Find a repository or number" aria-label="Find a work item" value={query} onChange={e => setQuery(e.target.value)}/></label>
      {!targets?.length && <p>No matching work items.</p>}
      {targets?.map(t => <div key={identity(t)} className="target-line">
        <Source url={`https://github.com/${t.owner}/${t.repository}/issues/${t.number}`}>{identity(t)}</Source>
        <small>{nameOf(r.previous_month,false)} · L{t.previous_references.map(x => x.line_number).join(', L')}　{ nameOf(r.current_month,false)} · L{t.current_references.map(x => x.line_number).join(', L')}</small>
      </div>)}
    </>}
  </>
}

function lines(start: number | null, end: number | null) {
  if (start == null) return 'Title'
  return start === end ? 'Line ' + start : 'Lines ' + start + '–' + end
}

function label(e: Evidence) {
  switch (e.type) {
    case 'plan_intro': return nameOf(e.month,false) + ' plan introduction'
    case 'checklist_item':
    case 'plan_section': return [e.heading_path.at(-1) || 'Plan', lines(e.excerpt.start_line, e.excerpt.end_line)].join(' · ')
    case 'relationship': return e.event_type.replaceAll('_', ' ') + ' · #' + e.source.number + ' → #' + e.destination.number
    case 'target_recurrence': return 'Recurring work items'
    case 'execution_event': return e.event_type.replaceAll('_',' ') + ' · #' + e.target.number
    case 'work_item':
    case 'comment': return e.type.replace('_', ' ') + ' · #' + e.target.number
    default: return e.type.replaceAll('_',' ')
  }
}

function Passage({text}: {text: string}) {
  const [original, setOriginal] = useState(false)
  // Render only simple inline formatting. Links come from source metadata, never passage text.
  const parts = text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\[\]\n]+\]\(https?:\/\/[^\s()]+\))/)
  return <>
    <blockquote>{original ? text : parts.map((part,i) => {
      if (i % 2 === 0) return part
      if (part.startsWith('**')) return <strong key={i}>{part.slice(2,-2)}</strong>
      if (part.startsWith('`')) return <code key={i}>{part.slice(1,-1)}</code>
      return part.slice(1,part.indexOf(']'))
    })}</blockquote>
    {parts.length > 1 && <button className="subtle" onClick={() => setOriginal(!original)}>
      {original ? 'Show formatted text' : 'Show original text'}
    </button>}
  </>
}

function EvidenceBody({item: e}: {item: Evidence}) {
  switch (e.type) {
    case 'period_comparison': return <>
      <p>Overall change {points(e.values.overall_completion_rate_delta_pp)} · Non-deferred {points(e.values.non_deferred_completion_rate_delta_pp)}</p>
      <MonthlyTable month={e.values.current} baseline={e.values.baseline}/></>
    case 'monthly_metrics': return <MonthlyTable month={e.values}/>
    case 'target_recurrence': return <Targets data={e.values}/>
    case 'execution_event': return <>
      <Source url={e.source_url}>{identity(e.target)}</Source>
      <p>{e.event_type.replaceAll('_',' ')} · {e.occurred_at}</p>
      {e.updated_at && e.updated_at !== e.occurred_at && <small>Updated {e.updated_at}</small>}
      {e.milestone_title && <p>{e.milestone_title}</p>}
      {e.excerpt && <Passage text={e.excerpt}/>}</>
    case 'relationship': return <>
      <Source url={e.source_url}>{identity(e.source)}</Source>
      <p>{e.event_type.replaceAll('_', ' ')} →</p>
      <Source url={e.destination_url}>{identity(e.destination)}</Source>
      <small>{e.occurred_at} · {e.direction} · {e.timeline_owner} timeline</small></>
    case 'comment': case 'work_item': return <>
      <Source url={e.source_url}>{identity(e.target)}</Source>
      <small>Created {e.created_at} {e.updated_at && '· Updated ' + e.updated_at}</small>
      {e.excerpts.map((x,i) => <div key={i}><Passage text={x.text}/>
        <small>Part {x.part} · {lines(x.start_line,x.end_line)}</small></div>)}</>
    default: return <>
      <Passage text={e.excerpt.text}/>
      <small>{lines(e.excerpt.start_line, e.excerpt.end_line)} · Part {e.excerpt.part}</small>
      <Plan src={e} month={e.month}/>
      {e.linked_targets.map(t => <div key={identity(t)}>
        <Source url={`https://github.com/${t.owner}/${t.repository}/issues/${t.number}`}>{identity(t)}</Source>
      </div>)}</>
  }
}

export function EvidenceList({evidence, selected}: {evidence: Evidence[]; selected?: string}) {
  const ref = useRef<HTMLDetailsElement>(null)
  useEffect(() => {ref.current?.scrollIntoView({block: 'start'})}, [selected])
  return <div className="evidence-list">{evidence.map(e => <details key={e.alias}
    open={selected === e.alias} ref={selected === e.alias ? ref : undefined}>
    <summary><span className="alias">{e.alias}</span> {label(e)}</summary>
    <EvidenceBody item={e}/>
  </details>)}</div>
}

export function Guide({hosted}: {hosted: boolean}) {
  return <>
    <h3>{hosted ? 'Live AI' : 'Demo mode'}</h3>
    <p>PlanTrace reviews public VS Code iteration plans from January through November 2025. Metrics are calculated locally from saved plans.</p>
    <p>{hosted ? 'Choose Investigate to start one paid investigation. The question and selected public evidence go to OpenAI. Never include private information.'
      : 'Open the recorded September brief to explore an earlier AI investigation. To ask new questions, follow “Optional hosted insights” in the README, then run make hosted and refresh this page.'}</p>
    <h3>Reading the review</h3>
    <p><Check size={15}/> Checked means marked in a plan. A check alone does not verify delivery. Deferred and blocked can overlap.</p>
    <p>Changes are in percentage points (pp). Trends show up to six months ending with the selected period. Select any card to inspect its calculations.</p>
    <p>Issue and pull request history is sparse. Investigations include available history through the selected day in UTC. Plans are retrospective and may reflect later edits.</p>
    <h3>Confidence in a claim</h3>
    <p>The AI assesses the summary and hypothesis independently. The five levels describe strength of support, from speculative to established. They are not probabilities.</p>
    <p>Open a citation to inspect its sources. Check that the evidence supports the interpretation before acting.</p>
    <a className="source" href="/docs" target="_blank" rel="noreferrer">API documentation <ArrowUpRight size={15}/></a>
  </>
}
