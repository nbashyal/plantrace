import {useId, type CSSProperties} from 'react'
import {ArrowDownRight, ArrowUpRight, CheckCircle2, CircleHelp, MoveRight, Repeat2, Target} from 'lucide-react'
import {change, composition, months, nameOf, percent, points, type Metrics} from './model.ts'
import {MonthlyTable, Targets} from './Details'

export const cards = {
  overall: {name: 'Overall completion', Icon: CheckCircle2, color: '#514fe4',
    explanation: 'Checked rows divided by all checklist rows, including deferred work.'},
  active: {name: 'Non-deferred completion', Icon: Target, color: '#008b85',
    explanation: 'Checked non-deferred rows divided by all non-deferred rows.'},
  recurring: {name: 'Recurring work items', Icon: Repeat2, color: '#9251df',
    explanation: 'Distinct current issue and pull request references that also appear in the preceding calendar month.'},
}
export type Metric = keyof typeof cards
export const keys = Object.keys(cards) as Metric[]
type Data = {current: Metrics; history: Record<string,Metrics>}
function value(d: Metrics | undefined, key: Metric) {
  if (!d) return null
  return key === 'overall' ? d.metrics.overall_completion_rate :
    key === 'active' ? d.metrics.non_deferred_completion_rate : d.recurrence.recurrence_rate
}
function series(data: Data, key: Metric) {
  const end = months.indexOf(data.current.metrics.month.slice(0,7))
  return months.slice(Math.max(0,end-5),end+1).map(month => ({
    month, rate: value(data.history[month], key)
  }))
}

function Trend({rows}: {rows: ReturnType<typeof series>}) {
  const id = useId().replaceAll(':','')
  if (rows.length < 2 || rows.some(r => r.rate == null)) return null
  const values = rows.map(row => row.rate!)
  const lo = Math.min(...values), span = Math.max(.1, Math.max(...values) - lo)
  const pts = values.map((v,i) => [4 + 106*i/(rows.length-1), 7 + 35*(1-(v-lo)/span)])
  let path = `M${pts[0]}`
  for (let i=1; i<pts.length; i++) {
    const [x,y] = pts[i], [px,py] = pts[i-1], dx = (x-px)*.38
    path += ` C${px+dx} ${py} ${x-dx} ${y} ${x} ${y}`
  }
  return <svg className="trend" viewBox="0 0 116 56" aria-hidden="true">
    <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
      <stop stopColor="currentColor" stopOpacity=".20"/><stop offset="1" stopColor="currentColor" stopOpacity="0"/>
    </linearGradient></defs>
    <path d={path + ' L110 55 H4 Z'} fill={`url(#${id})`}/>
    <path d={path} stroke="currentColor" strokeWidth="2.4" fill="none" strokeLinecap="round"/>
    <circle cx={110} cy={pts.at(-1)![1]} r="4" fill="currentColor" stroke="white" strokeWidth="1.5"/>
  </svg>
}

export function MetricCards({data, open}: {data: Data; open: (key: Metric) => void}) {
  const {metrics: m, comparison: c, recurrence: r} = data.current
  const baseline = c && data.history[c.baseline.month.slice(0,7)]
  return <section className="metrics" aria-label="Planning metrics">
    {keys.map(key => {
      const {name, Icon, color} = cards[key]
      const rate = value(data.current,key)
      const diff = key === 'overall' ? c?.overall_completion_rate_delta_pp :
        key === 'active' ? c?.non_deferred_completion_rate_delta_pp :
        change(rate, baseline?.recurrence.recurrence_rate)
      const counts = key === 'overall' ? `${m.checked_rows} of ${m.total_rows} items checked` :
        key === 'active' ? `${m.checked_non_deferred_rows} of ${m.non_deferred_rows} items checked` :
        r.recurring_target_count == null ? 'No prior plan available' :
        `${r.recurring_target_count} of ${r.current_target_count} items repeated`
      return <button key={key} className="panel metric" style={{'--accent':color} as CSSProperties}
          onClick={() => open(key)} aria-label={`${name}, ${percent(rate)}, ${counts}. View details`}>
        <span className="metric-title"><span className="icon-tile"><Icon size={19}/></span>{name}<CircleHelp size={15}/></span>
        <span className="reading">
          <strong>{percent(rate)}</strong>
          {diff != null && <span className={`delta ${key === 'recurring' ? 'neutral' : diff > 0 ? 'gain' : diff < 0 ? 'loss' : ''}`}
              title={`${points(diff)} vs ${nameOf(c!.baseline.month)}`}>
            {diff > 0 ? <ArrowUpRight/> : diff < 0 ? <ArrowDownRight/> : <MoveRight/>}{Math.abs(diff).toFixed(1)} pp
          </span>}
        </span>
        <span className="counts">{counts}</span>
        <Trend rows={series(data,key)}/>
      </button>
    })}
  </section>
}

export function MetricDetail({data, metric}: {data: Data; metric: Metric}) {
  const {metrics, comparison, recurrence} = data.current
  const trend = series(data,metric)
  return <>
    <p>{cards[metric].explanation}</p>
    {trend.some(row => row.rate != null) && <div className="mini-history">
      {trend.map(({month,rate}) => <div key={month}><span>{nameOf(month,false).slice(0,3)}</span><b>{percent(rate)}</b></div>)}
    </div>}
    {metric === 'recurring' ? <Targets data={recurrence}/> :
      <MonthlyTable month={metrics} baseline={comparison?.baseline}/>}
  </>
}

export function Composition({data, onOpen}: {data: Metrics; onOpen: () => void}) {
  const periods = [data.metrics, ...(data.comparison ? [data.comparison.baseline] : [])]
    .map(m => ({month:nameOf(m.month,false), parts:composition(m)}))
  const categories = ['Checked, non-deferred','Unchecked, non-deferred','Deferred']
  const groups = ['checked','unchecked','deferred'] as const
  return <section className="panel composition">
    <div className="panel-head"><h2>Work composition</h2><button onClick={onOpen} className="subtle">View details <MoveRight size={16}/></button></div>
    {periods.map(({month,parts}) => <div className="bar-row" key={month}>
      <b>{month}</b>
      {parts?.total ? <>
        <div className="bar" aria-hidden="true">{groups.map((key,i) =>
          parts[key] > 0 && <div key={key} className={'segment s'+i} style={{flex:parts[key]}}/>)}</div>
        <span>{parts.total} items</span>
      </> : <span>{parts ? 'No checklist items' : 'Data unavailable'}</span>}
    </div>)}
    <table aria-label="Items by category and share of monthly total">
      <thead><tr><th>Category</th>{periods.map(({month}) => <th key={month}>{month.slice(0,3)}</th>)}</tr></thead>
      <tbody>{groups.map((key,i) => <tr key={key}>
        <th scope="row"><span className={'s'+i}/>{categories[i]}</th>
        {periods.map(({month,parts}) => <td key={month}>{parts ? <>{parts[key]} <small>{parts.total ? percent(parts[key]/parts.total) : '—'}</small></> : '—'}</td>)}
      </tr>)}</tbody>
    </table>
  </section>
}
