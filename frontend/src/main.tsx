import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {
  CalendarDays, ChevronDown, CircleHelp, Github,
  LoaderCircle, RotateCcw
} from 'lucide-react'
import {useMetrics} from './api'
import {months, nameOf} from './model.ts'
import {cards, Composition, MetricCards, MetricDetail, type Metric} from './Metrics'
import {Drawer, Guide, MonthlyTable, Targets} from './Details'
import {Hero, Recommendation} from './Brief'
import mark from './mark.svg'
import './style.css'

type Panel = Metric | 'sources' | 'guide'
const titles = {sources: 'Review evidence', guide: 'How PlanTrace works'}

function MonthPicker({value, options, update, comparison = false}: {
  value: string; options: string[]; update: (month: string) => void; comparison?: boolean
}) {
  return <label className="picker">
    {!comparison && <CalendarDays size={17}/>}
    {value ? nameOf(value) : 'No comparison'} <ChevronDown size={16}/>
    <select value={value} aria-label={comparison ? 'Comparison month' : 'Reporting month'} onChange={e => update(e.target.value)}>
      {options.slice().reverse().map(m => <option key={m} value={m}>{nameOf(m)}</option>)}
      {comparison && <option value="">No comparison</option>}
    </select>
  </label>
}

function Dashboard() {
  const [month, setMonth] = useState('2025-09')
  const [compare, setCompare] = useState('2025-08')
  function changeMonth(next: string) {
    setMonth(next)
    setCompare(months[months.indexOf(next) - 1] ?? '')
  }
  return <Review key={month + compare} month={month} compare={compare}
    changeMonth={changeMonth} changeCompare={setCompare}/>
}

function Review({month, compare, changeMonth, changeCompare}: {
  month: string; compare: string; changeMonth: (month: string) => void; changeCompare: (month: string) => void
}) {
  const {current, history, error, reload} = useMetrics(month, compare)
  const [panel, setPanel] = useState<Panel>()
  const data = current && {current, history}
  const openBrief = () => setPanel('sources')

  return <>
    <header className="top"><div className="wrap">
      <div className="brand"><img width="33" height="33" src={mark} alt=""/>PlanTrace</div>
      <span className="repo"><Github size={18}/>microsoft/vscode</span>
      <div className="tools">
        <button className="icon-btn" aria-label="How it works" title="How it works" onClick={() => setPanel('guide')}><CircleHelp/></button>
      </div>
    </div></header>
    <main className="wrap">
      <div className="toolbar"><h1>Engineering review</h1>
        <div className="period">
          <MonthPicker value={month} options={months} update={changeMonth}/>
          <span>{compare ? 'vs' : '·'}</span>
          <MonthPicker value={compare} options={months.slice(0,months.indexOf(month))} update={changeCompare} comparison/>
        </div>
      </div>
      {error ? <div className="panel notice" role="alert">{error}<button className="subtle" onClick={reload}><RotateCcw size={16}/> Try again</button></div>
      : !data ? <div className="notice" role="status"><LoaderCircle className="spin"/> Loading plan metrics…</div>
      : <>
        <Hero data={data.current} showEvidence={openBrief}/>
        <MetricCards data={data} open={setPanel}/>
        <div className="two-col">
          <Composition data={data.current} onOpen={() => setPanel('sources')}/>
          <Recommendation data={data.current} details={openBrief}/>
        </div>
        <footer><span>Source · <b>microsoft/vscode</b> iteration plans</span>
          <button onClick={() => setPanel('guide')}>About these metrics <CircleHelp size={14}/></button>
        </footer>
      </>}
    </main>

    {panel && <Drawer key={panel} close={() => setPanel(undefined)}
      title={panel in cards ? cards[panel as Metric].name : titles[panel as keyof typeof titles]}>
      {panel === 'guide' && <Guide/>}
      {panel === 'sources' && current && <>
        <p>These counts come from retrospective planning snapshots. Each checklist row counts once, including nested items. Blocked items can also be deferred.</p>
        <MonthlyTable month={current.metrics} baseline={current.comparison?.baseline}/>
        <h3>Recurring work items</h3><Targets data={current.recurrence}/>
      </>}
      {data && panel in cards && <MetricDetail data={data} metric={panel as Metric}/>}
    </Drawer>}
  </>
}

createRoot(document.getElementById('root')!).render(<Dashboard/>)
