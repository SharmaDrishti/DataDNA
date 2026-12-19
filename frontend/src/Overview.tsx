import {useState} from 'react'
import {ArrowDownRight, ArrowRight, Play} from 'lucide-react'
import {Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis} from 'recharts'
import {count, money} from './api'
import type {Overview as OverviewData} from './api'
import {Empty, Events} from './ui'
import './overview.css'

const stages = [
  {name: 'Inject', description: 'Create a controlled failure in the synthetic retail data.'},
  {name: 'Trace', description: 'Follow the changes from the first affected record to the systems that use it.'},
  {name: 'Recover', description: 'Preview a repair and check the restored records against the clean baseline.'},
] as const

export function Overview({data, onDemo, onLab, onIncident}: {
  data: OverviewData | null; onDemo: () => void; onLab: () => void; onIncident: (id: string) => void
}) {
  const ready = data?.dataset?.summary
  const [stage, setStage] = useState(0)
  const health = [
    ['Reliability', data?.health_score == null ? '—' : `${data.health_score}%`],
    ['Active incidents', count(data?.active_incidents)],
    ['Events per minute', count(data?.monitoring.events_per_minute)],
    ['Last detection', data?.detection_latency_ms == null ? '—' : `${count(data.detection_latency_ms)} ms`],
  ]

  return <>
    <section className="landing-hero" aria-labelledby="overview-title">
      <div className="landing-copy">
        <h1 id="overview-title">Resilience overview</h1>
        <h2 className="landing-title"><span>See where</span>{' '}<span>data <em>breaks.</em></span></h2>
        <p>Follow a data failure from the first wrong number to a verified repair.</p>
        <div className="landing-actions">
          <button className="button primary" onClick={onDemo}><Play size={14} fill="currentColor"/> Guided demo</button>
          <button className="landing-link" onClick={onLab}>Open Chaos Lab <ArrowDownRight size={17}/></button>
        </div>
      </div>
      <div className="landing-workflow" role="group" aria-label="Failure investigation stages">
        {stages.map(({name, description}, i) => <div className="landing-stage" key={name}>
          <button type="button" aria-pressed={stage === i} onClick={() => setStage(i)}>
            <span className="landing-stage-color" aria-hidden="true"/><span>{name}</span><ArrowRight size={21}/>
          </button>
          {stage === i && <p className="landing-stage-description" aria-hidden="true">{description}</p>}
        </div>)}
        <p className="sr-only" aria-live="polite">{stages[stage].description}</p>
      </div>
    </section>

    <section className="landing-health" aria-labelledby="health-title">
      <div className="section-label">
        <h2 id="health-title">Enterprise health</h2>
        <span>{ready ? `${count(ready.records)} baseline records · Seed ${data.dataset?.seed}` : 'Preparing baseline'}</span>
      </div>
      <dl className="landing-figures">
        {health.map(([label, value]) => <div key={label}><dt>{label}</dt><dd key={value}>{value}</dd></div>)}
      </dl>
    </section>

    <div className="landing-insights">
      <section aria-labelledby="baseline-volume-title">
        <h2 id="baseline-volume-title">Baseline order volume</h2>
        <p>Order activity for the latest 30 observed days.</p>
        {data?.trend.length ? <div className="chart"><ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data.trend} margin={{top: 10, left: -24, right: 8, bottom: 0}}>
            <defs><linearGradient id="order-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="var(--sapphire)" stopOpacity={.48}/><stop offset="100%" stopColor="var(--arctic)" stopOpacity={.08}/></linearGradient></defs>
            <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="4 4"/>
            <XAxis dataKey="day" tickFormatter={d => d.slice(5).replace('-', '/')} tickLine={false} axisLine={false} tick={{fontSize: 12, fill: 'var(--muted)'}} minTickGap={28}/>
            <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{fontSize: 12, fill: 'var(--muted)'}}/>
            <Tooltip/>
            <Area type="monotone" dataKey="orders" name="Orders" stroke="var(--spruce)" strokeWidth={2} fill="url(#order-fill)" activeDot={{r: 5, fill: 'var(--coral)'}} isAnimationActive={false}/>
          </AreaChart>
        </ResponsiveContainer></div> : <Empty>Order history will appear after baseline generation.</Empty>}
      </section>
      <section aria-labelledby="activity-title">
        <h2 id="activity-title">Recent activity</h2>
        <Events entries={data?.activity.slice(0, 5) || []} onIncident={onIncident}/>
      </section>
    </div>

    <dl className="landing-figures landing-baseline">
      <div><dt>Connected systems</dt><dd>{count(data?.systems)}</dd></div>
      <div><dt>Baseline revenue</dt><dd>{money(ready?.baseline_revenue_cents)}</dd></div>
      <div><dt>Simulated exposure</dt><dd>{money(data?.exposure_cents)}</dd></div>
    </dl>
  </>
}
