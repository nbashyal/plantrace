import {ArrowRight, CalendarDays, History, ChevronRight, Files, Lightbulb, Sparkles} from 'lucide-react'
import {nameOf, nextStep, summary, type Claim, type Metrics, type Result} from './model.ts'
import {InvestigationActivity} from './Trace'
import {Source, EvidenceList} from './Details'
import {period, type Answer} from './Ask'
import {displayDay, resultDay} from './dates.ts'

const resolution = {complete:'Complete', partial:'Limited evidence', insufficient_evidence:'More evidence needed'}

// Decorative trace illustration. Only the small charts below encode measurements.
const traces = <svg className="traces" aria-hidden="true" viewBox="0 0 620 240" preserveAspectRatio="none">
  <defs>
    <linearGradient id="strand"><stop stopColor="#777dff" stopOpacity="0"/><stop offset=".37" stopColor="#afa2ff"/><stop offset=".7" stopColor="#878bff"/><stop offset="1" stopColor="#54e2fa"/></linearGradient>
    <radialGradient id="halo"><stop stopColor="#b7e9ff" stopOpacity=".9"/><stop offset=".23" stopColor="#81c7ff" stopOpacity=".35"/><stop offset="1" stopColor="#88adff" stopOpacity="0"/></radialGradient>
    <pattern id="dots" width="21" height="21" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#dee4ff" opacity=".22"/></pattern>
  </defs>
  <rect width="100%" height="100%" fill="url(#dots)"/>
  <g fill="none" stroke="url(#strand)">
    {Array.from({length:32},(_,i) => <path key={i} opacity={.78-i*.016} strokeWidth={i===0?1.8:.85}
      d={`M-10 ${170+i*3.5} C125 ${182+i*4} 186 ${69+i*5.8} 295 ${115+i*2.5} S445 ${204-i*5} 640 ${9+i*2.8}`}/>)}
    {Array.from({length:23},(_,i) => <path key={i} opacity={.54-i*.017} strokeWidth=".9"
      d={`M10 ${215-i*3} C170 ${262-i*5.6} 252 ${190+i*5} 363 ${110+i*.6} S524 ${80+i*6} 642 ${72+i*6}`}/>)}
  </g>
  {[[195,115],[363,110],[516,112]].map(([x,y]) => <g key={x}>
    <circle cx={x} cy={y} r="24" fill="url(#halo)"/><circle cx={x} cy={y} r="4" fill="white"/>
    <circle cx={x} cy={y} r="8" fill="none" stroke="#d2eeff" opacity=".55"/>
  </g>)}
</svg>

export function Hero({data, result, showEvidence, hosted, ask, example}: {
  data: Metrics; result?: Result; showEvidence: () => void; hosted: boolean; ask: () => void; example?: () => void
}) {
  const [headline, description] = summary(data)
  const brief = result?.brief
  const replay = !brief && example && <button className={hosted ? undefined : 'recorded'} onClick={example}>
    <History size={16}/>View recorded AI brief
  </button>
  return <section className="hero">
    {traces}
    <div className="hero-body">
      <div className="eyebrow"><Sparkles size={17}/>Monthly brief<span className="divider"/>
        <span>{brief ? `Live AI · ${resolution[brief.resolution]}` : 'From plan metrics'}</span>
      </div>
      {!brief ? <><h2>{headline}</h2><p>{description}</p></> :
        <><h2>{nameOf(data.metrics.month,false)} review</h2>
          <p>As of {displayDay(resultDay(result!.scope.cutoff))}</p>
          <p>{brief.summary?.text ?? brief.limitations.join(' ')}</p></>}
      <div className="hero-links">
        {!hosted && replay}
        <button onClick={showEvidence}><Files size={16}/>{brief ? 'Read full brief' : 'View evidence'}<ChevronRight size={15}/></button>
        {brief?.summary && <button onClick={showEvidence}>{brief.summary.confidence.label} support · {brief.summary.confidence.score}/5</button>}
        {hosted && replay}
        {!brief && hosted && <button onClick={ask}>Prepare monthly brief <ArrowRight size={16}/></button>}
      </div>
    </div>
  </section>
}

export function Recommendation({data, result, details}: {data: Metrics; result?: Result; details: () => void}) {
  const action = result?.brief.recommended_actions[0]
  const source = data.metrics.sources[0]
  return <section className="panel recommendation">
    <div className="panel-head"><span className="icon-tile"><Lightbulb size={20}/></span><h2>Recommended next step</h2></div>
    <p>{action?.text ?? (result ? 'No action was recommended. Review the limitations before deciding what to do next.' : nextStep(data.metrics))}</p>
    <div className="rec-links">
      <button className="subtle" onClick={details}>{result ? 'Review brief and actions' : 'See supporting metrics'} <ArrowRight size={16}/></button>
      {source && <Source url={source.source_url}>Open plan</Source>}
    </div>
  </section>
}

type Cite = (aliases: string[]) => void
function Aliases({ids, cite}: {ids: string[]; cite: Cite}) {
  return <button className="alias" onClick={() => cite(ids)}>{ids.length} {ids.length === 1 ? 'citation' : 'citations'}</button>
}

function ClaimBody({claim, cite}: {claim: Claim; cite: Cite}) {
  return <p>{claim.text} <Aliases ids={claim.citations} cite={cite}/></p>
}

export function FullBrief({answer, cite, another}: {answer: Answer; cite: Cite; another: () => void}) {
  const {brief: b, scope, metadata, evidence} = answer.result
  const assessments = [b.summary,b.hypothesis].flatMap((claim,i) =>
    claim ? [{name:i ? 'Possible explanation' : 'Answer', ...claim.confidence}] : [])
  const day = displayDay(resultDay(scope.cutoff))
  const [first,...more] = b.recommended_actions
  const visibleLimits = b.limitations.slice(0,2)
  const otherLimits = b.limitations.slice(2)
  return <div className="brief">
    <div className="scope">{answer.recorded ? <><History size={16}/>Recorded investigation</> : 'Live AI result'}
      <span className="resolution">{resolution[b.resolution]}</span></div>
    <small>{period(scope.month,scope.compare_to)} · As of {day}</small>
    <h3>{answer.question}</h3>
    {b.summary && <>
      <ClaimBody claim={b.summary} cite={cite}/>
      <div className="support">{b.summary.confidence.label} support · {b.summary.confidence.score}/5
        <button className="subtle" onClick={() => cite([])}>{evidence.length} cited {evidence.length === 1 ? 'record' : 'records'} <ArrowRight size={14}/></button>
      </div>
    </>}
    {first && <section className="next">
      <h3><Lightbulb size={17}/> Recommended next action</h3>
      <ClaimBody claim={first} cite={cite}/>
      {!!more.length && <details><summary>More recommendations ({more.length})</summary>
        {more.map((x,i) => <ClaimBody claim={x} cite={cite} key={i}/>)}</details>}
    </section>}
    {!!visibleLimits.length && <section className="caution"><b>What remains uncertain</b>
      {visibleLimits.map((x,i) => <p key={i}>{x}</p>)}
      {!!otherLimits.length && <details><summary>Other limitations ({otherLimits.length})</summary>
        {otherLimits.map((x,i) => <p key={i}>{x}</p>)}</details>}</section>}
    <button className="secondary" onClick={another}><CalendarDays/>Investigate another date</button>

    {!!b.observations.length && <details><summary>Supporting observations ({b.observations.length})</summary>
      {b.observations.map((x,i) => <ClaimBody key={i} claim={x} cite={cite}/>)}</details>}
    {b.hypothesis && <details><summary>Possible explanation</summary>
      <ClaimBody claim={b.hypothesis} cite={cite}/>
      <small>{b.hypothesis.confidence.label} support · {b.hypothesis.confidence.score}/5</small></details>}
    {!!assessments.length && <>
      <details><summary>Confidence rationale</summary>
        {assessments.map(c => <div key={c.name}><b>{c.name} · {c.label} ({c.score}/5)</b><p>{c.rationale}</p></div>)}
      </details>
      <details><summary>Counterevidence</summary>
        {assessments.some(c => c.counterevidence.length)
          ? assessments.map(c => <p key={c.name}><b>{c.name}</b> · {c.counterevidence.length ?
              <Aliases ids={c.counterevidence} cite={cite}/> : 'No counterevidence cited'}</p>)
          : <p>No counterevidence cited</p>}
      </details>
      <details><summary>Additional evidence needed</summary>
        {assessments.map(c => <div key={c.name}><b>{c.name}</b><p>{c.evidence_needed ?? 'None specified'}</p></div>)}
      </details>
    </>}
    {!!evidence.length && <details><summary>All cited evidence ({evidence.length})</summary>
      <EvidenceList evidence={evidence}/></details>}
    <details><summary>How PlanTrace investigated</summary>
      <dl>
        <dt>Investigation date</dt><dd>As of {day}</dd>
        <dt>Evidence records cited</dt><dd>{evidence.length}</dd>
        <dt>Tool calls</dt><dd>{metadata.tool_calls}</dd>
        <dt>Model decisions</dt><dd>{metadata.model_decisions}</dd>
        <dt>Duration</dt><dd>{(metadata.latency_ms/1000).toFixed(1)} seconds</dd>
        <dt>Model</dt><dd>{metadata.reported_model ?? metadata.requested_model}</dd>
      </dl>
      <InvestigationActivity answer={answer} cite={cite}/>
      <p>Issue and pull request history is limited to the selected day in UTC and earlier. Plans are retrospective and may include later edits.</p>
    </details>
  </div>
}
