import {useEffect, useRef, useState} from 'react'
import {createRoot} from 'react-dom/client'
import {
  ArrowLeft, CalendarDays, ChevronDown, ChevronRight, CircleHelp, Github,
  LoaderCircle, MessageSquareText, RotateCcw, Sparkles
} from 'lucide-react'
import {available, investigate, useMetrics} from './api'
import {months, nameOf} from './model.ts'
import {cards, Composition, MetricCards, MetricDetail, type Metric} from './Metrics'
import {Drawer, EvidenceList, Guide, MonthlyTable, Targets} from './Details'
import {FullBrief, Hero, Recommendation} from './Brief'
import {Ask, recorded, revisit, type Answer, type Draft} from './Ask'
import {cutoffFor, investigationDay, resultDay, displayDay} from './dates.ts'
import mark from './mark.svg'
import './style.css'

type Panel = Metric | 'sources' | 'guide' | 'ask' | 'brief' | 'citations'
const titles = {sources: 'Review evidence', guide: 'How PlanTrace works', ask: 'Ask PlanTrace',
  brief: 'Management brief', citations: 'Cited evidence'}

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
  const [hosted, setHosted] = useState(false)
  useEffect(() => {
    const ctrl = new AbortController()
    const refresh = () => available(ctrl.signal).then(setHosted).catch(() => setHosted(false))
    refresh()
    window.addEventListener('focus', refresh)
    return () => { ctrl.abort(); window.removeEventListener('focus', refresh) }
  }, [])
  function changeMonth(next: string) {
    setMonth(next)
    setCompare(months[months.indexOf(next) - 1] ?? '')
  }
  return <Review key={month + compare} month={month} compare={compare} hosted={hosted}
    changeMonth={changeMonth} changeCompare={setCompare}/>
}

function Review({month, compare, hosted, changeMonth, changeCompare}: {
  month: string; compare: string; hosted: boolean; changeMonth: (month: string) => void; changeCompare: (month: string) => void
}) {
  const {current, history, error, reload} = useMetrics(month, compare)
  const [panel, setPanel] = useState<Panel>()
  const [aliases, setAliases] = useState<string[]>([])
  const initial: Draft = {month, compare, question:'', when:'latest', custom:''}
  const [draft, setDraft] = useState(initial)
  const [review, setReview] = useState<Answer>()
  const [followUp, setFollowUp] = useState<Answer>()
  const [answer, setAnswer] = useState<Answer>()
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState('')
  const request = useRef<AbortController>()
  useEffect(() => () => request.current?.abort(), [])
  const monthly = review?.result
  const data = current && {current, history}
  const monthlyQuestion = `Review checklist completion in ${nameOf(month)}${compare ? ' compared with '+nameOf(compare) : ''}. What evidence might explain the results, and what should an engineering manager do next?`

  async function submit() {
    const text = draft.question.trim()
    const day = investigationDay(draft.month,draft.when,draft.custom)
    if (request.current || !hosted || !text || !day) return
    const monthly = text === monthlyQuestion && draft.month === month && draft.compare === compare
    const controller = new AbortController()
    request.current = controller
    setAnswer(undefined)
    setPending(true)
    setFailure('')
    setPanel('ask')
    try {
      const result = await investigate(text, draft.month, draft.compare, cutoffFor(day), controller.signal)
      if (controller.signal.aborted) return
      const response = {question:text, result}
      if (monthly) setReview(response)
      else setFollowUp(response)
      setDraft(initial)
      setAnswer(open => open ?? response)
      setPanel(p => p === 'ask' ? 'brief' : p)
    } catch (e) {
      if (!controller.signal.aborted) setFailure(e instanceof Error && !(e instanceof TypeError)
        ? e.message : 'Connection lost. Check your connection before trying again.')
    } finally {
      if (request.current === controller) {
        request.current = undefined
        setPending(false)
      }
    }
  }

  function read(response: Answer) {
    setAnswer(response)
    setPanel('brief')
  }
  const openBrief = () => review ? read(review) : setPanel('sources')
  const showAsk = () => {setAnswer(undefined); setPanel('ask')}
  function prepare(next: Draft) {
    if (request.current) return showAsk()
    setFailure('')
    setDraft(next)
    showAsk()
  }
  function cancel() {
    request.current?.abort()
    request.current = undefined
    setPending(false)
    setFailure('Cancelled here. A request already sent may still finish and incur charges.')
  }

  return <>
    <header className="top"><div className="wrap">
      <div className="brand"><img width="33" height="33" src={mark} alt=""/>PlanTrace</div>
      <span className="repo"><Github size={18}/>microsoft/vscode</span>
      <div className="tools">
        <button className="status" onClick={() => setPanel('guide')}><i className={hosted ? 'online' : ''}/>{hosted ? 'Live AI' : 'Demo mode'}</button>
        <button className="icon-btn" aria-label="How it works" title="How it works" onClick={() => setPanel('guide')}><CircleHelp/></button>
        <button className="primary" onClick={showAsk}>
          {pending ? <LoaderCircle className="spin"/> : <MessageSquareText/>}
          {pending ? 'Investigating…' : 'Ask PlanTrace'}
        </button>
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
        <Hero data={data.current} result={monthly} showEvidence={openBrief} hosted={hosted} ask={() => prepare({...initial,question:monthlyQuestion})}
          example={month === '2025-09' && compare === '2025-08' ? () => read(recorded) : undefined}/>
        {followUp && <button className="panel answer-link" onClick={() => read(followUp)}><Sparkles size={18}/>View answer · {nameOf(followUp.result.scope.month)} · As of {displayDay(resultDay(followUp.result.scope.cutoff))} · {followUp.question}<ChevronRight/></button>}
        {failure && !panel && <div role="alert" className="notice">{failure}<button className="subtle" onClick={showAsk}>Review request</button></div>}
        <MetricCards data={data} open={setPanel}/>
        <div className="two-col">
          <Composition data={data.current} onOpen={() => setPanel('sources')}/>
          <Recommendation data={data.current} result={monthly} details={openBrief}/>
        </div>
        <footer><span>Source · <b>microsoft/vscode</b> iteration plans</span>
          <button onClick={() => setPanel('guide')}>About these metrics <CircleHelp size={14}/></button>
        </footer>
      </>}
    </main>

    {panel && <Drawer key={panel} close={() => setPanel(undefined)}
      title={panel in cards ? cards[panel as Metric].name : titles[panel as keyof typeof titles]}>
      {panel === 'guide' && <Guide hosted={hosted}/>}
      {panel === 'sources' && current && <>
        <p>These counts come from retrospective planning snapshots. Each checklist row counts once, including nested items. Blocked items can also be deferred.</p>
        <MonthlyTable month={current.metrics} baseline={current.comparison?.baseline}/>
        <h3>Recurring work items</h3><Targets data={current.recurrence}/>
      </>}
      {data && panel in cards && <MetricDetail data={data} metric={panel as Metric}/>}
      {panel === 'ask' && <Ask draft={draft} month={month} compare={compare} hosted={hosted}
        update={next => {setDraft(next); setFailure('')}} submit={submit} cancel={cancel}
        pending={pending} failure={failure} example={() => read(recorded)} guide={() => setPanel('guide')}/>}
      {panel === 'brief' && answer && <FullBrief answer={answer} another={() => prepare(revisit(answer))}
        cite={ids => {setAliases(ids); setPanel('citations')}}/>}
      {panel === 'citations' && answer && <>
        <button className="back" onClick={() => setPanel('brief')}><ArrowLeft size={16}/>Back to brief</button>
        <EvidenceList evidence={answer.result.evidence.filter(e => !aliases.length || aliases.includes(e.alias))}
          selected={aliases.length === 1 ? aliases[0] : undefined}/>
      </>}
    </Drawer>}
  </>
}

createRoot(document.getElementById('root')!).render(<Dashboard/>)
