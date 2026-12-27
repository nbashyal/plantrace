import {ArrowRight, ChevronRight, Files, Lightbulb, Sparkles} from 'lucide-react'
import {nextStep, summary, type Metrics} from './model.ts'
import {Source} from './Details'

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

export function Hero({data, showEvidence}: {data: Metrics; showEvidence: () => void}) {
  const [headline, description] = summary(data)
  return <section className="hero">
    {traces}
    <div className="hero-body">
      <div className="eyebrow"><Sparkles size={17}/>Monthly brief<span className="divider"/>
        <span>From plan metrics</span>
      </div>
      <h2>{headline}</h2><p>{description}</p>
      <div className="hero-links">
        <button onClick={showEvidence}><Files size={16}/>View evidence<ChevronRight size={15}/></button>
      </div>
    </div>
  </section>
}

export function Recommendation({data, details}: {data: Metrics; details: () => void}) {
  const source = data.metrics.sources[0]
  return <section className="panel recommendation">
    <div className="panel-head"><span className="icon-tile"><Lightbulb size={20}/></span><h2>Recommended next step</h2></div>
    <p>{nextStep(data.metrics)}</p>
    <div className="rec-links">
      <button className="subtle" onClick={details}>See supporting metrics <ArrowRight size={16}/></button>
      {source && <Source url={source.source_url}>Open plan</Source>}
    </div>
  </section>
}
