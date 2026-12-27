import {useRef} from 'react'
import {ArrowRight, CalendarDays, ChevronRight, History, LoaderCircle, X} from 'lucide-react'
import {displayDay, investigationDay, latestDay, resultDay, type When} from './dates.ts'
import {nameOf, type Result} from './model.ts'
import saved from './september.json'

export type Answer = {question: string; result: Result; recorded?: boolean}
export const recorded: Answer = {...saved, result: saved.result as Result, recorded: true}
export type Draft = {month: string; compare: string; question: string; when: When; custom: string}
export function revisit({question,result: {scope}}: Answer): Draft {
  return {month:scope.month.slice(0,7), compare:scope.compare_to?.slice(0,7) ?? '',
    question, when:'custom', custom:resultDay(scope.cutoff)}
}

export function period(month: string, compare: string | null) {
  return nameOf(month) + (compare ? ' vs '+nameOf(compare) : '')
}

const python = 'Does the October Python environments blocker still require escalation?'
const suggestions = ['What explains the change in completion?', 'Which blockers deserve management attention?',
  'What recurring work should we reconsider?', 'What should we prioritize next iteration?']

export function Ask({draft, update, month, compare, hosted, submit, cancel, pending, failure, example, guide}: {
  draft: Draft; update: (draft: Draft) => void; month: string; compare: string; hosted: boolean
  submit: () => void; cancel: () => void; pending: boolean; failure: string; example: () => void; guide: () => void
}) {
  const questionField = useRef<HTMLTextAreaElement>(null)
  const {question, when, custom} = draft
  const day = investigationDay(draft.month,when,custom)
  const different = month !== draft.month || compare !== draft.compare
  const change = (changes: Partial<Draft>) => update({...draft,...changes})
  function suggest(text: string) {
    change(text === python ? {question:text,month:'2025-10',compare:'',when:'custom',custom:'2025-11-25'}
      : {question:text,month,compare})
    questionField.current?.focus()
  }
  return <>
    <div className="scope"><CalendarDays size={16}/>{period(draft.month,draft.compare)}
      {different && !pending && <button className="subtle" onClick={() => change({month,compare})}>Use dashboard months</button>}
    </div>
    {pending ? <div className="pending" role="status"><LoaderCircle className="spin"/> Investigating your question…
      <p>{question}</p>
      <p>As of {displayDay(day!)}. You can close this panel while PlanTrace works.</p>
      <button className="secondary" onClick={cancel}><X/>Cancel investigation</button></div> :
    <>
      <form onSubmit={e => e.preventDefault()}>
        <label htmlFor="question">What would you like to investigate?</label>
        <textarea id="question" ref={questionField} value={question} onChange={e => change({question:e.target.value})}
          placeholder="Ask about completion, blockers or priorities…" maxLength={2000} rows={3} required/>
        <label htmlFor="when">Investigate as of</label>
        <select id="when" value={when} onChange={e => change({when:e.target.value as When})}>
          <option value="latest">Latest available evidence</option>
          <option value="end">End of reporting month</option>
          <option value="custom">Custom date</option>
        </select>
        {when === 'custom' && <div className="calendar">
          <input type="text" aria-label="Custom date" placeholder="MM/DD/YYYY or YYYY-MM-DD"
            aria-describedby="date-note" aria-invalid={!day} value={custom}
            onChange={e => change({custom:e.target.value})}/>
          <span><CalendarDays size={19}/>
            <input type="date" aria-label="Choose from calendar" min="0001-01-01" max="9999-12-30"
              onKeyDown={e => {
                if (['Enter',' '].includes(e.key) && e.currentTarget.showPicker) {
                  e.preventDefault()
                  e.currentTarget.showPicker()
                }
              }}
              value={day ?? ''} onChange={e => change({custom:e.target.value})}/>
          </span>
        </div>}
        <small id="date-note" aria-live="polite">{day ? <>
          Issue and pull request history through <b>{displayDay(day)}</b> (UTC).
          {day > latestDay && ' Saved records end on '+displayDay(latestDay)+'.'} Coverage varies by item. Plans may reflect later edits.
        </> : 'Enter a valid date using MM/DD/YYYY or YYYY-MM-DD.'}</small>
        <button type="button" className="primary" disabled={!hosted || !day || !question.trim()} onClick={submit}>Investigate <ArrowRight/></button>
        {hosted ? <small>Each investigation sends your question and public evidence to OpenAI and may incur charges. Keep questions public.</small> :
          <small>New questions require Live AI. <button type="button" className="subtle" onClick={guide}>How to enable it</button></small>}
      </form>
      {failure && <p className="error" role="alert">{failure}</p>}
      {!hosted && <button className="example" onClick={example}><History size={20}/>
        <span><b>View recorded September brief</b><small>September vs August 2025 · Saved example</small></span><ChevronRight size={17}/></button>}
      <h3>Suggested investigations</h3>
      {suggestions.slice(compare ? 0 : 1).map(q => <button className="ask-link" key={q} onClick={() => suggest(q)}>{q}<ChevronRight size={16}/></button>)}
      <button className="ask-link" onClick={() => suggest(python)}>
        <span>{python}<small>October 2025 · As of November 25, 2025</small></span><ChevronRight size={16}/></button>
    </>}
  </>
}
