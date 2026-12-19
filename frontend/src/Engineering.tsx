import {useEffect, useState} from 'react'
import {Activity, Binary, Database, FlaskConical, HeartPulse, Layers3, Play, Timer, Zap} from 'lucide-react'
import {CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis} from 'recharts'
import {count, human, request} from './api'
import type {Anomaly, Dataset, Evaluation, Monitoring, RollingSignal, Simulation} from './api'
import type {Run} from './Operations'
import {Badge, Empty, Metric, Panel} from './ui'

export function Anomalies({items, rolling, sim, evaluation, goEvaluation}: {
  items: Anomaly[]; rolling: RollingSignal[]; sim?: Simulation; evaluation?: Evaluation; goEvaluation: () => void
}) {
  const [selected, setSelected] = useState('')
  const match = items.find(item => item.change_id === selected) || items[0]
  const models = Object.entries(evaluation?.result.models || {})
  return <div className="stack">
    <div className="split">
      <Panel title="Detected anomalies" subtitle={sim?.title || 'Select a simulation to review detections.'}>
        {items.length ? <div className="anomaly-list">{items.map(item =>
          <button type="button" key={item.change_id} aria-pressed={match.change_id === item.change_id} onClick={() => setSelected(item.change_id)}>
            <div><strong>{item.evidence.order_id}</strong><small>{human(item.node)}</small></div>
            <span className="chip">{human(item.evidence.confidence)}</span>
          </button>)}</div> : <Empty>No anomalies for this simulation yet.</Empty>}
      </Panel>
      <Panel title="Detection explanation" subtitle="Contract violations and contributing measured features.">
        {match ? <>
          {match.evidence.rules.length > 0 && <ul className="rule-list">{match.evidence.rules.map(rule => <li key={rule}>{rule}</li>)}</ul>}
          <dl className="details two">{Object.entries(match.evidence.features).map(([key, value]) => <div key={key}><dt>{human(key)}</dt><dd>{value}</dd></div>)}</dl>
          {match.evidence.model && <div className="stack compact"><h3>Model contributions</h3>
            <p>Raised by {match.evidence.model.flags.map(human).join(', ') || 'no calibrated models'}.</p>
            <dl className="details">{match.evidence.model.contributors.map(feature => <div key={feature.feature}><dt>{human(feature.feature)}</dt>
              <dd>Robust deviation {feature.robust_deviation}, reconstruction error {feature.reconstruction_error}</dd></div>)}</dl>
          </div>}
        </> : <Empty>Select an anomaly to inspect the feature evidence.</Empty>}
      </Panel>
    </div>
    <Panel title="Rolling transaction signals" subtitle="Observed volume against the previous 14 baseline observations.">
      {rolling.length ? <>
        <div className="chart"><ResponsiveContainer height="100%" width="100%">
          <LineChart data={rolling} margin={{left: -16, right: 10, top: 8}}>
            <CartesianGrid vertical={false} strokeDasharray="4 4"/><XAxis dataKey="day" tickFormatter={d => d.slice(5)} minTickGap={35}/>
            <YAxis allowDecimals={false}/><Tooltip/>
            <Line name="Observed transactions" dataKey="transactions" stroke="var(--spruce)" strokeWidth={2} dot={false} isAnimationActive={false}/>
            <Line name="Rolling baseline mean" dataKey="rolling_mean" stroke="var(--warning)" strokeDasharray="5 4" strokeWidth={2} dot={false} isAnimationActive={false}/>
          </LineChart>
        </ResponsiveContainer></div>
        <span className="chip">{rolling.filter(item => item.flagged).length} observations at or beyond 3σ</span>
      </> : <Empty>Run a simulation to compare its transaction volume.</Empty>}
    </Panel>
    <Panel title="Model comparison" subtitle="Measured F1 on the separate failure evaluation set." aside={<button className="button secondary" onClick={goEvaluation}>ML evaluation</button>}>
      {models.length ? <div className="score-bars">{models.map(([name, result]) => <div key={name}>
        <span>{human(name)}</span><progress max={1} value={result.f1}/><strong>{result.f1.toFixed(2)}</strong>
      </div>)}</div> : <Empty>Train the models to see a measured comparison.</Empty>}
    </Panel>
  </div>
}

type SqlQuery = {id: string; label: string; description: string; sql: string; available: boolean}
type SqlResult = {sql: string; rows: Record<string, unknown>[]; plan: unknown; elapsed_ms: number; engine: string}
type PlanNode = {'Node Type': string; 'Plan Rows'?: number; 'Actual Rows'?: number; 'Actual Total Time'?: number; Plans?: PlanNode[]}

function QueryPlan({node}: {node: PlanNode}) {
  return <li><div><strong>{node['Node Type']}</strong><span>{node['Actual Rows'] ?? node['Plan Rows'] ?? 0} rows
    {node['Actual Total Time'] !== undefined ? ` · ${node['Actual Total Time']} ms` : ''}</span></div>
    {node.Plans && <ul>{node.Plans.map((child, i) => <QueryPlan key={i} node={child}/>)}</ul>}</li>
}

export function SqlExplorer({dataset, run, busy}: {dataset?: Dataset; run: Run; busy: boolean}) {
  const [queries, setQueries] = useState<SqlQuery[]>([])
  const [active, setActive] = useState('reconciliation')
  const [search, setSearch] = useState('Morgan')
  const [result, setResult] = useState<SqlResult | null>(null)
  useEffect(() => {void run(async () => setQueries(await request<SqlQuery[]>('/sql')))}, [run])
  const query = queries.find(q => q.id === active)
  const columns = Object.keys(result?.rows[0] || {})
  const plan = result?.plan && typeof result.plan === 'object' && 'Plan' in result.plan ? result.plan.Plan as PlanNode : null
  return <div className="stack">
    <Panel title="Query catalog" subtitle="Curated statements with execution plans and a 100-row result limit.">
      <div className="query-catalog">{queries.map(q => <button key={q.id} aria-pressed={q.id === active} onClick={() => {setActive(q.id); setResult(null); setSearch(q.id === 'logs' ? 'Settlement export' : 'Morgan')}}>
        <strong>{q.label}</strong><small>{q.available ? q.description : 'PostgreSQL profile required'}</small>
      </button>)}</div>
    </Panel>
    {query && <Panel title={query.label} subtitle={query.description}>
      <pre className="sql-code">{result?.sql || query.sql}</pre>
      <div className="actions">
        {['fuzzy','logs'].includes(active) && <input aria-label={active === 'fuzzy' ? 'Customer name' : 'Log search'} value={search} maxLength={100} onChange={e => setSearch(e.target.value)}/>}
        <button className="button primary" disabled={busy || !query.available || !dataset} onClick={() => void run(async () =>
          setResult(await request<SqlResult>(`/sql/${active}?dataset_id=${dataset?.id || ''}&q=${encodeURIComponent(search)}`)))}>
          <Play size={15}/> Run and explain
        </button>
        {result && <span className="chip">{result.elapsed_ms} ms · {result.rows.length} rows</span>}
      </div>
    </Panel>}
    {result && <div className="split">
      <Panel title="Query result">
        {columns.length ? <div className="table-wrap result-table"><table><thead><tr>{columns.map(col => <th key={col}>{human(col)}</th>)}</tr></thead>
          <tbody>{result.rows.map((row, i) => <tr key={i}>{columns.map(col => <td key={col}>{typeof row[col] === 'object' ? JSON.stringify(row[col]) : String(row[col] ?? '—')}</td>)}</tr>)}</tbody>
        </table></div> : <Empty>No rows matched.</Empty>}
      </Panel>
      <Panel title="Execution plan" subtitle={result.engine === 'postgresql' ? 'EXPLAIN ANALYZE with buffers' : 'SQLite query planner'}>
        {plan ? <ul className="plan-tree"><QueryPlan node={plan}/></ul> : <pre className="sql-code">{JSON.stringify(result.plan, null, 2)}</pre>}
      </Panel>
    </div>}
  </div>
}

export function MlEvaluation({evaluation, dataset, busy, run}: {evaluation?: Evaluation; dataset?: Dataset; busy: boolean; run: Run}) {
  const [job, setJob] = useState<{id: string; state: string; error?: string} | null>(null)
  useEffect(() => {
    if (!job || job.state !== 'queued') return
    const timer = window.setInterval(() => {
      void request<{id: string; state: string; error?: string}>(`/jobs/${job.id}`).then(setJob).catch(() => null)
    }, 1500)
    return () => clearInterval(timer)
  }, [job?.id, job?.state])
  const result = evaluation?.result
  const models = Object.entries(result?.models || {})
  const [modelIndex, setModelIndex] = useState(0)
  const picked = models[modelIndex] || models[0]
  return <div className="stack">
    <Panel title="Reproducible evaluation" subtitle="Train on clean records and measure against separately held-out failure injections.">
      <div className="actions">
        <button className="button primary" disabled={busy || !dataset} onClick={() => void run(async () => {
          setJob(await request(`/models/train/${dataset?.id}`, {}))
        })}><FlaskConical size={17}/> Train and evaluate</button>
        {job && <Badge status={job.id === evaluation?.id ? 'complete' : job.state}/>}
        {job?.error && <span className="error-inline">{job.error}</span>}
        {evaluation && <span className="chip">{evaluation.result.version} · {evaluation.id.slice(0, 8)}</span>}
      </div>
    </Panel>
    {result && <>
      <div className="metrics">
        <Metric icon={<Database size={18}/>} label="Training rows" value={count(result.training_rows)} detail={`${result.calibration_rows} calibration rows`}/>
        <Metric icon={<Layers3 size={18}/>} label="Held-out cases" value={count(result.clean_test_rows + result.injected_test_rows)} detail={`${result.injected_test_rows} injected cases`} tint="gold"/>
        <Metric icon={<Timer size={18}/>} label="Training time" value={`${count(result.training_ms)} ms`} tint="blush"/>
        <Metric icon={<Zap size={18}/>} label="Inference per row" value={`${result.inference_ms_per_record} ms`} tint="mint"/>
      </div>
      <Panel title="Measured detector performance">
        <div className="table-wrap"><table><thead><tr><th>Detector</th><th>Precision</th><th>Recall</th><th>F1</th><th>PR-AUC (AP)</th><th>FPR</th></tr></thead>
          <tbody>{models.map(([name, score]) => <tr key={name}><td>{human(name)}</td>
            {[score.precision, score.recall, score.f1, score.pr_auc_average_precision, score.false_positive_rate].map((n, i) => <td key={i}>{n.toFixed(3)}</td>)}</tr>)}</tbody>
        </table></div>
      </Panel>
      {picked && <div className="split">
        <Panel title="Precision–recall curve" aside={<select aria-label="Model shown" value={modelIndex} onChange={e => setModelIndex(Number(e.target.value))}>
          {models.map(([name], i) => <option value={i} key={name}>{human(name)}</option>)}
        </select>}>
          <div className="chart"><ResponsiveContainer height="100%" width="100%">
            <LineChart data={[...picked[1].curve].sort((a, b) => a.recall - b.recall)} margin={{left: -22, right: 20, top: 12, bottom: 6}}>
              <CartesianGrid strokeDasharray="4 4" vertical={false}/><XAxis dataKey="recall" type="number" domain={[0,1]} tickFormatter={n => n.toFixed(1)}/>
              <YAxis domain={[0,1]}/><Tooltip/><Line dataKey="precision" name="Precision" stroke="var(--spruce)" strokeWidth={2.5} dot={false} isAnimationActive={false}/>
            </LineChart>
          </ResponsiveContainer></div>
        </Panel>
        <Panel title="Confusion matrix" subtitle={human(picked[0])}>
          <div className="confusion">{Object.entries(picked[1].confusion).map(([label, n]) => <div key={label}>
            <span>{{tp:'True positives',tn:'True negatives',fp:'False positives',fn:'False negatives'}[label]}</span><strong>{n}</strong>
          </div>)}</div>
        </Panel>
      </div>}
      <div className="split">
        <Panel title="Recall by failure type" subtitle={picked ? human(picked[0]) : undefined}>
          <div className="score-bars">{Object.entries(picked?.[1].category_recall || {}).map(([name, score]) => <div key={name}>
            <span>{human(name)}</span><progress max={1} value={score}/><strong>{(score*100).toFixed(0)}%</strong>
          </div>)}</div>
        </Panel>
        <Panel title="Distribution drift" subtitle="Two-sample KS test with a multiple-testing correction.">
          <div className="table-wrap"><table><thead><tr><th>Feature</th><th>KS statistic</th><th>p-value</th><th>Drift</th></tr></thead>
            <tbody>{result.drift.map(item => <tr key={item.feature}><td>{human(item.feature)}</td><td>{item.statistic.toFixed(3)}</td>
              <td>{item.p_value.toExponential(2)}</td><td>{item.significant ? 'Yes' : '—'}</td></tr>)}</tbody></table></div>
        </Panel>
      </div>
    </>}
  </div>
}

export function Monitor({data}: {data: Monitoring | null}) {
  if (!data) return <Empty>Loading system metrics.</Empty>
  return <div className="stack">
    <div className="metrics">
      <Metric label="Worker heartbeat" icon={<HeartPulse size={18}/>} value={count(data.active_workers)} detail="Seen in the last 30 seconds" tint="mint"/>
      <Metric label="Queue depth" icon={<Layers3 size={18}/>} value={count(data.queue.queued || 0)} detail={`${data.queue.failed || 0} failed jobs`} tint="blush"/>
      <Metric label="API latency" icon={<Timer size={18}/>} value={data.api_latency_ms == null ? '—' : `${data.api_latency_ms} ms`} detail={`${count(data.api_requests)} requests this process`} tint="gold"/>
      <Metric label="WAL lag" icon={<Database size={18}/>} value={data.wal ? `${count(data.wal.lag_bytes)} B` : '—'} detail={data.wal ? `Checkpoint ${data.wal.checkpoint}` : data.transport}/>
    </div>
    <Panel title="Runtime and event transport" subtitle="Database, worker and change-feed measurements.">
      <dl className="details two">
        <div><dt>Database</dt><dd>{data.database}</dd></div><div><dt>Change transport</dt><dd>{data.transport}</dd></div>
        <div><dt>Events per minute</dt><dd>{count(data.events_per_minute)}</dd></div><div><dt>API errors</dt><dd>{count(data.api_errors)}</dd></div>
        <div><dt>Completed jobs</dt><dd>{count(data.queue.complete || 0)}</dd></div><div><dt>CDC consumer</dt><dd>{data.wal ? <Badge status={data.wal.active ? 'live' : 'paused'}/> : 'Requires PostgreSQL'}</dd></div>
      </dl>
    </Panel>
    <Panel title="Observed system samples" subtitle="Recent worker and throughput measurements from TimescaleDB." aside={<span className="chip"><Activity size={14}/> Telemetry</span>}>
      {data.samples.length ? <div className="chart"><ResponsiveContainer width="100%" height="100%">
        <LineChart data={data.samples} margin={{left: -12, right: 12}}><CartesianGrid vertical={false} strokeDasharray="4 4"/>
          <XAxis dataKey="sampled_at" tickFormatter={value => new Date(value).toLocaleTimeString()} minTickGap={30}/><YAxis/><Tooltip/>
          <Line dataKey="queue_depth" name="Queue depth" stroke="var(--spruce)" strokeWidth={2} dot={false} isAnimationActive={false}/><Line dataKey="events_per_minute" name="Events per minute" stroke="var(--warning)" strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false}/>
        </LineChart></ResponsiveContainer></div> : <Empty><Binary size={15}/> TimescaleDB sampling is available in the PostgreSQL profile.</Empty>}
    </Panel>
  </div>
}
