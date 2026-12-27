import {useEffect, useRef, useState, type ReactNode} from 'react'
import {ArrowUpRight, Check, FileText, Search, X} from 'lucide-react'
import {displayDay} from './dates.ts'
import {identity, nameOf, percent, type Month, type PlanSource, type Recurrence} from './model.ts'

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

export function Guide() {
  return <>
    <p>PlanTrace reviews public VS Code iteration plans from January through November 2025. Metrics are calculated locally from saved plans.</p>
    <h3>Reading the review</h3>
    <p><Check size={15}/> Checked means marked in a plan. A check alone does not verify delivery. Deferred and blocked can overlap.</p>
    <p>Changes are in percentage points (pp). Trends show up to six months ending with the selected period. Select any card to inspect its calculations.</p>
    <a className="source" href="/docs" target="_blank" rel="noreferrer">API documentation <ArrowUpRight size={15}/></a>
  </>
}
