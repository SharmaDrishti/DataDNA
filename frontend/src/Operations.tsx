import {useEffect, useState} from 'react'
import {Activity, ArrowDown, CheckCircle2, Database, FlaskConical, GitBranch, Play, Search, ShieldCheck, AlertTriangle, Zap} from 'lucide-react'
import {count, human, money, request} from './api'
import type {Dataset, Difference, Evidence, GraphData, History, Plan, Projection, Scenario, Simulation} from './api'
import {Graph} from './Graph'
import {Badge, CheckItem, Empty, Events, Metric, Panel} from './ui'

export type Run = (work: () => Promise<void>) => Promise<void>

export function IncidentPicker({items, current, onPick}: {items: Simulation[]; current?: string; onPick: (id: string) => void}) {
  return <label className="picker"><span>Simulation</span><select value={current || ''} onChange={e => onPick(e.target.value)}>
    <option value="" disabled>Select a simulation</option>
    {items.map(item => <option key={item.id} value={item.id}>{item.title} · {human(item.state)} · {item.id.slice(0, 6)}</option>)}
  </select></label>
}

export function Lab({datasets, selected, scenarios, current, graph, onPickNode, selectSimulation, busy, run}: {
  datasets: Dataset[]; selected: string; scenarios: Scenario[]; current?: Simulation
  graph: GraphData | null; onPickNode: (node: string) => void; selectSimulation: (id: string) => void; busy: boolean; run: Run
}) {
  const [failureIds, failures] = useState(['duplicate_transactions'])
  const [dataset, selectDataset] = useState('')
  const [severity, setSeverity] = useState('high')
  const [target, setTarget] = useState('auto')
  const [percentage, setPercentage] = useState(3)
  const [duration, setDuration] = useState(43200)
  const [seed, setSeed] = useState(42)
  const [propagate, setPropagate] = useState(true)
  const [newSize, setNewSize] = useState('small')
  const currentDataset = dataset || selected
  const pendingDataset = datasets.find(item => item.id === currentDataset && item.state !== 'ready')
  const targets = [...new Set(scenarios.map(s => s.target))]
  const toggle = (id: string) => failures(values => values.includes(id) ? values.filter(v => v !== id) : [...values, id])
  const start = () => run(async () => {
    const sim = await request<{id: string}>('/simulations', {
      dataset_id: currentDataset, failures: failureIds, target, percentage, severity, duration_minutes: duration, seed, propagate,
    })
    selectSimulation(sim.id)
  })
  const control = (action: string) => run(async () => {
    const result = await request<{id: string}>(`/simulations/${current?.id}/${action}`, {})
    selectSimulation(result.id)
  })
  return <div className="work-grid">
    <Panel title="Failure configuration" subtitle="Apply repeatable mutations to an isolated sandbox.">
      <form className="stack" onSubmit={e => {e.preventDefault(); void start()}}>
        <label>Baseline dataset<select value={currentDataset} onChange={e => selectDataset(e.target.value)}>
          <option value="">Select a baseline</option>
          {pendingDataset && <option value={pendingDataset.id}>{human(pendingDataset.size)} · {human(pendingDataset.state)}</option>}
          {datasets.filter(d => d.state === 'ready').map(d => <option key={d.id} value={d.id}>{human(d.size)} · seed {d.seed} · {d.id.slice(0, 6)}</option>)}</select></label>
        <label>Target system<select value={target} onChange={e => {
          setTarget(e.target.value)
          if (e.target.value !== 'auto') failures(xs => xs.filter(x => scenarios.find(s => s.id === x)?.target === e.target.value))
        }}><option value="auto">Automatic by scenario</option>{targets.map(x => <option key={x}>{x}</option>)}</select></label>
        <fieldset><legend>Failure scenarios</legend><div className="failure-picker">
          {scenarios.filter(s => target === 'auto' || s.target === target).map(s => <label className={`checkbox-line ${failureIds.includes(s.id) ? 'checked' : ''}`} key={s.id}>
            <input type="checkbox" checked={failureIds.includes(s.id)} onChange={() => toggle(s.id)}/><span>{s.name}</span></label>)}
        </div></fieldset>
        <div className="field-grid">
          <label>Severity<select value={severity} onChange={e => setSeverity(e.target.value)}>{['low','medium','high','critical'].map(x => <option value={x} key={x}>{human(x)}</option>)}</select></label>
          <label>Random seed<input type="number" min="0" max="2147483647" required value={seed} onChange={e => setSeed(Number(e.target.value))}/></label>
          <label>Affected records (%)<input type="number" min=".01" max="100" step=".01" required value={percentage} onChange={e => setPercentage(Number(e.target.value))}/></label>
          <label>Window (minutes)<input type="number" min="1" max="525600" required value={duration} onChange={e => setDuration(Number(e.target.value))}/></label>
        </div>
        <label className="checkbox-line"><input type="checkbox" checked={propagate} onChange={e => setPropagate(e.target.checked)}/> Propagate through downstream systems</label>
        <button className="button primary" disabled={busy || !currentDataset || Boolean(pendingDataset) || !failureIds.length}><Play size={16}/> Run simulation</button>
      </form>
    </Panel>
    <div className="stack">
      <Panel title="Live propagation" subtitle={current?.title || 'Run a simulation to track affected nodes.'} aside={current && <Badge status={current.state}/>}>
        <Graph data={graph} onSelect={onPickNode}/>
        {current && <div className="actions">
          {['queued', 'awaiting_change', 'propagating'].includes(current.state) && <button className="button secondary" onClick={() => void control('pause')} disabled={busy}>Pause</button>}
          {['paused', 'draft'].includes(current.state) && <button className="button secondary" onClick={() => void control('resume')} disabled={busy}>{current.state === 'draft' ? 'Run draft' : 'Resume'}</button>}
          <button className="button secondary" onClick={() => void control('replay')} disabled={busy}>Replay seed</button>
          <button className="button secondary" onClick={() => void control('reset')} disabled={busy}>Reset to clean draft</button>
        </div>}
        {current?.error && <p role="alert" className="error-inline">{current.error}</p>}
      </Panel>
      <Panel id="baselines" title="Generate a baseline" subtitle="Start a reproducible enterprise dataset.">
        <form className="inline-form" onSubmit={e => {e.preventDefault(); void run(async () => {
          const created = await request<{id: string}>('/datasets', {size: newSize, seed})
          selectDataset(created.id)
        })}}>
          <select aria-label="Dataset size" value={newSize} onChange={e => setNewSize(e.target.value)}>
            <option value="small">Small · ~10K records</option><option value="medium">Medium · ~100K records</option><option value="large">Large · ~1.5M records</option>
          </select>
          <button className="button secondary" disabled={busy}><Database size={16}/> Generate</button>
        </form>
        <div className="dataset-list">{datasets.slice(0, 5).map(d => <div key={d.id}><span>{human(d.size)} · Seed {d.seed}</span><Badge status={d.state}/></div>)}</div>
      </Panel>
    </div>
  </div>
}

export function Lineage({graph, projections, root, direction, onSelect, setDirection}: {
  graph: GraphData | null; projections: Projection[]; root: string; direction: string; onSelect: (node: string) => void; setDirection: (direction: string) => void
}) {
  return <div className="stack">
    <Panel title="Enterprise dependency graph" subtitle="Select a system to trace dependency paths and see affected records."
      aside={<div className="segmented" aria-label="Traversal direction">{['downstream','upstream'].map(d =>
        <button key={d} aria-pressed={direction === d} onClick={() => setDirection(d)}>{human(d)}</button>)}</div>}>
      <Graph data={graph} root={root} onSelect={onSelect}/>
    </Panel>
    {projections.length > 0 && <Panel title="Affected records" subtitle="Sample of stored before-and-after projections for the selected system.">
      <Compare observed rows={projections.map(row => ({order_id: row.order_id, source: root,
        changes: Object.keys({...row.before, ...row.after}).filter(field => JSON.stringify(row.before[field]) !== JSON.stringify(row.after[field]))
          .map(field => ({field, before_recovery: row.after[field] ?? null, restored: row.before[field] ?? null}))}))}/>
    </Panel>}
    <Panel title="Traversal paths" subtitle="Shortest paths, with cycle protection and a maximum depth of eight.">
      {graph?.traversal.length ? <div className="table-wrap"><table><thead><tr><th>System</th><th>Depth</th><th>Path</th><th>Critical</th></tr></thead>
        <tbody>{graph.traversal.map(path => <tr key={path.node}><td>{graph.nodes.find(n => n.id === path.node)?.label}</td><td>{path.depth}</td><td>{path.path.join(' → ')}</td><td>{path.critical ? 'Yes' : 'No'}</td></tr>)}</tbody>
      </table></div> : <Empty>Select a system to calculate its paths.</Empty>}
    </Panel>
  </div>
}

function Similar({items}: {items: History[]}) {
  return items.length ? <div className="stack compact">{items.map(item => <article className="knowledge-hit" key={item.id}>
    <div><strong>{item.title}</strong><span className="chip">{item.score.toFixed(2)} score</span></div>
    <p>{item.description}</p><small>{item.resolution}</small>
  </article>)}</div> : <Empty>No matching incidents.</Empty>
}

export function Incidents({sim, evidence, goRecovery, run}: {sim?: Simulation; evidence: Evidence | null; goRecovery: () => void; run: Run}) {
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('similarity')
  const [matches, setMatches] = useState<History[] | null>(null)
  const impact = sim?.impact
  return <div className="stack">
    {sim ? <>
      <Panel title={sim.title} subtitle={`Run ${sim.id.slice(0, 8)} · ${human(sim.config.severity)} severity`} aside={<Badge status={sim.state}/>}>
        <div className="metrics">
          <Metric icon={<Zap size={17}/>} label="Simulated exposure" value={money(impact?.simulated_exposure_cents)} tint="blush"/>
          <Metric icon={<Database size={17}/>} label="Corrupted records" value={count(impact?.corrupted_records)} tint="teal"/>
          <Metric icon={<GitBranch size={17}/>} label="Affected systems" value={count(impact?.affected_systems)} tint="gold"/>
          <Metric icon={<Activity size={17}/>} label="Affected customers" value={count(impact?.affected_customers)} tint="mint"/>
        </div>
        {sim.state === 'active' && <div className="actions"><button className="button primary" onClick={goRecovery}><ShieldCheck size={17}/> Open recovery</button></div>}
      </Panel>
      <div className="split">
        <Panel title="Root cause and change evidence" subtitle="Experimental source and inferred evidence are tracked separately.">
          {evidence ? <dl className="details">
            <div><dt>Experimental source</dt><dd>{evidence.root_nodes.map(human).join(', ')} · {human(evidence.classification)}</dd></div>
            <div><dt>Inferred source</dt><dd>{evidence.inferred_root ? human(evidence.inferred_root) : 'No unique source inferred'}</dd></div>
            <div><dt>Durable capture</dt><dd>{evidence.first_change?.position ? `${count(evidence.wal_inserts)} WAL inserts · LSN ${evidence.first_change.position}` : evidence.first_change ? 'Development outbox' : 'Waiting for change capture'}</dd></div>
            <div><dt>Detection latency</dt><dd>{evidence.detection_latency_ms == null ? '—' : `${count(evidence.detection_latency_ms)} ms`}</dd></div>
          </dl> : <Empty>Loading incident evidence.</Empty>}
        </Panel>
        <Panel title="Incident timeline" subtitle="Durable audit events in recorded order."><Events entries={evidence?.timeline || []}/></Panel>
      </div>
      {impact && <Panel title="Exposure calculation" subtitle="All financial amounts are simulated exposure.">
        <dl className="details two">
          <div><dt>Revenue reporting discrepancy</dt><dd>{money(impact.reporting_discrepancy_cents)}</dd></div>
          <div><dt>Duplicate payment exposure</dt><dd>{money(impact.duplicate_exposure_cents)}</dd></div>
          <div><dt>Inventory discrepancy</dt><dd>{count(impact.inventory_discrepancy_units)} units</dd></div>
          <div><dt>Recovery complexity</dt><dd>{human(impact.recovery_complexity)} · depth {impact.depth}</dd></div>
          <div><dt>Critical affected systems</dt><dd>{impact.critical_systems.map(human).join(', ') || 'None'}</dd></div>
          <div><dt>Regional exposure</dt><dd>{Object.entries(impact.regional).map(([region, row]) => `${region} ${money(row.simulated_exposure_cents)}`).join(' · ')}</dd></div>
        </dl>
        <details><summary>How the metrics are calculated</summary><dl className="details">{Object.entries(impact.methodology).map(([key, value]) => <div key={key}><dt>{human(key)}</dt><dd>{value}</dd></div>)}</dl></details>
      </Panel>}
    </> : <Empty>Run a scenario in the Chaos Lab to investigate an incident.</Empty>}
    <Panel title="Incident knowledge base" subtitle="Search synthetic signatures and verified recoveries.">
      <form className="inline-form" onSubmit={e => {e.preventDefault(); if (query.trim()) void run(async () => {
        setMatches(await request<History[]>(`/knowledge?q=${encodeURIComponent(query)}&mode=${mode}`))
      })}}>
        <input aria-label="Search incidents" maxLength={300} required value={query} onChange={e => setQuery(e.target.value)} placeholder="Search past incidents"/>
        <select aria-label="Search method" value={mode} onChange={e => setMode(e.target.value)}><option value="similarity">Similarity</option><option value="text">Text search</option></select>
        <button className="button secondary"><Search size={16}/> Search</button>
      </form>
      <Similar items={matches ?? evidence?.similar ?? []}/>
    </Panel>
  </div>
}

function Compare({rows, observed = false}: {rows: Difference[]; observed?: boolean}) {
  return <div className="table-wrap"><table><thead><tr><th>Order</th><th>Field</th><th>{observed ? 'Sandbox value' : 'Before recovery'}</th><th>{observed ? 'Clean value' : 'Restored'}</th></tr></thead>
    <tbody>{rows.flatMap((row, n) => row.changes.map(field => <tr key={`${n}:${field.field}`}>
      <td>{row.order_id}</td><td>{human(field.field)}</td><td>{JSON.stringify(field.before_recovery)}</td><td>{JSON.stringify(field.restored)}</td>
    </tr>))}</tbody>
  </table></div>
}

export function Recovery({sim, plan, busy, createPreview, approve}: {
  sim?: Simulation; plan: Plan | null; busy: boolean; createPreview: () => void; approve: () => void
}) {
  const [approved, setApproved] = useState(false)
  useEffect(() => setApproved(false), [plan?.preview_id, sim?.id])
  return <div className="stack">
    <Panel title="Recovery workspace" subtitle={sim?.title || 'Select a simulation to prepare its recovery.'} aside={sim && <Badge status={sim.state}/>}>
      {sim?.verification ? <div className="callout success-callout"><CheckCircle2 size={22}/><div>
        <strong>Integrity verified</strong><p>{count(sim.verification.verified_orders)} affected orders matched the clean baseline. Projected exposure after recovery is {money(sim.verification.simulated_exposure_after_cents)}.</p></div></div> :
        sim?.state === 'recovering' ? <Empty>Recovery is queued for transactional verification.</Empty> :
        sim?.state === 'active' ? <button className="button primary" disabled={busy} onClick={createPreview}><ShieldCheck size={17}/> Generate dry-run preview</button> :
        <Empty>An active incident is required.</Empty>}
    </Panel>
    {plan && !sim?.verification && <Panel title="Recovery plan" subtitle={`${count(plan.records)} source changes · ${count(plan.systems.length)} systems`}>
      <ul className="check-list">{plan.actions.map(action => <CheckItem key={action}>{action}</CheckItem>)}</ul>
      <div className="actions"><label className="checkbox-line"><input type="checkbox" checked={approved} onChange={e => setApproved(e.target.checked)}/> I approve this sandbox recovery</label>
        <button className="button primary" onClick={approve} disabled={!approved || busy || sim?.state !== 'active'}>Apply recovery</button></div>
    </Panel>}
    {(plan || sim?.verification) && <Panel title="Before and after" subtitle={sim?.verification ? 'Values verified during the committed recovery.' : 'A sample of values in the dry run.'}>
      <Compare rows={sim?.verification?.comparison || plan?.examples || []}/>
    </Panel>}
    {plan?.similar_incidents.length ? <Panel title="Relevant recovery history"><Similar items={plan.similar_incidents}/></Panel> : null}
  </div>
}

export function Demo({dataset, sim, evidence, plan, busy, baseline, inject, preview, approve, onReport, run}: {
  dataset?: Dataset; sim?: Simulation; evidence: Evidence | null; plan: Plan | null; busy: boolean
  baseline: () => void; inject: () => void; preview: () => void; approve: () => void; onReport: () => void; run: Run
}) {
  const steps = [
    ['Load a healthy enterprise', dataset?.summary ? `${count(dataset.summary.records)} records · ${money(dataset.summary.baseline_revenue_cents)} baseline revenue` : 'Generate the deterministic retail baseline.', Boolean(dataset?.summary)],
    ['Inject duplicate settlements', 'Repeat payments for 3% of orders in the selected time window.', Boolean(evidence?.timeline.some(e => e.kind === 'failure_injected'))],
    ['Capture and propagate changes', evidence?.first_change?.position ? `PostgreSQL WAL · LSN ${evidence.first_change.position}` : evidence?.first_change ? 'Development outbox · durable source changes recorded' : 'Trace durable source changes through ETL, the warehouse and finance.', Boolean(evidence?.first_change && sim?.impact)],
    ['Investigate the incident', sim?.impact ? `${money(sim.impact.simulated_exposure_cents)} simulated exposure · ${sim.impact.affected_systems} affected systems` : 'Review anomaly evidence, affected systems and historical matches.', Boolean(sim?.impact && evidence?.similar.length)],
    ['Preview and approve recovery', 'Review proposed changes and explicitly authorize the repair.', Boolean(sim?.verification)],
    ['Review the final incident report', sim?.verification ? `${sim.verification.verified_orders} orders verified · ${money(0)} remaining exposure` : 'Verify restored data and review the audit trail.', Boolean(sim?.verification)],
  ] as const
  return <div className="stack">
    <Panel title="Watch the guided demo" subtitle="An illustrated walkthrough with synthetic narration and English captions."
      aside={<a className="button secondary" href="#live-demo">Try it live <ArrowDown size={16}/></a>}>
      <video className="demo-video" aria-label="Narrated DataDNA guided demo" controls playsInline preload="none" poster="/media/cover.webp"
        width={1280} height={720}>
        <source src="/media/walkthrough.mp4" type="video/mp4"/>
        <track kind="captions" label="English" srcLang="en" src="/media/walkthrough.en.vtt"/>
        <a href="/media/walkthrough.mp4">Download the narrated walkthrough</a>
      </video>
    </Panel>
    <Panel id="live-demo" title="Duplicate settlement walkthrough" subtitle="Follow a payment failure from its first write to a verified recovery." aside={<span className="chip"><FlaskConical size={15}/> Guided demo</span>}>
      <ol className="demo-steps">{steps.map(([title, description, complete], i) => <li key={title}>
        <span className={`step-marker ${complete ? 'step-complete' : ''}`}>{complete ? <CheckCircle2 size={18}/> : i + 1}</span>
        <div><strong>{title}</strong><p>{description}</p></div>
      </li>)}</ol>
      <div className="actions">
        {!dataset?.summary && <button className="button primary" onClick={baseline} disabled={busy}>Load healthy baseline</button>}
        {dataset?.summary && !sim && <button className="button primary" onClick={inject} disabled={busy}><AlertTriangle size={17}/> Inject duplicate transactions</button>}
        {sim && !['active', 'recovered', 'recovering', 'failed'].includes(sim.state) && <Badge status={sim.state}/>}
        {sim?.state === 'active' && !plan && <button className="button primary" onClick={preview} disabled={busy}>Preview recovery</button>}
        {sim?.state === 'recovered' && <button className="button primary" onClick={onReport}>View incident report</button>}
        {sim?.state === 'failed' && <p role="alert" className="error-inline">{sim.error || 'Simulation failed'}</p>}
      </div>
    </Panel>
    {sim?.impact && <Incidents sim={sim} evidence={evidence} goRecovery={preview} run={run}/>}
    {plan && <Recovery sim={sim} plan={plan} busy={busy} createPreview={preview} approve={approve}/>}
  </div>
}
