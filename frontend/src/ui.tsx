import type {ReactNode} from 'react'
import {Activity, ArrowUpRight, Check, Circle, Database, GitBranch, ShieldCheck, AlertTriangle} from 'lucide-react'
import {clock, human} from './api'
import type {Event} from './api'

export function Panel({title, subtitle, aside, children, className = '', id}: {
  title: string; subtitle?: string; aside?: ReactNode; children: ReactNode; className?: string; id?: string
}) {
  return <section id={id} className={`panel ${className}`}>
    <div className="panel-heading"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{aside}</div>
    {children}
  </section>
}

export function Badge({status}: {status: string}) {
  const kind = ['active', 'corrupted', 'failed'].includes(status) ? 'danger' :
    ['awaiting_change', 'paused', 'propagating', 'recovering', 'degraded', 'queued'].includes(status) ? 'warning' :
    ['ready', 'healthy', 'recovered', 'live', 'complete'].includes(status) ? 'success' : 'neutral'
  return <span className={`badge ${kind}`}><span />{human(status)}</span>
}

export function Empty({children}: {children: ReactNode}) {
  return <div className="empty"><Circle size={16} /> {children}</div>
}

export function Metric({label, value, detail, icon, tint = 'teal'}: {
  label: string; value: string; detail?: string; icon: ReactNode; tint?: 'teal' | 'mint' | 'gold' | 'blush'
}) {
  return <article className="metric">
    <div className="metric-top"><span className={`metric-icon ${tint}`}>{icon}</span><span>{label}</span></div>
    <strong key={value}>{value}</strong>
    {detail && <small>{detail}</small>}
  </article>
}

const eventNames: Record<string, string> = {
  baseline_ready: 'Enterprise baseline validated', baseline_queued: 'Baseline generation queued',
  simulation_queued: 'Simulation queued', failure_injected: 'Failure injected into sandbox',
  wal_changes_captured: 'WAL changes captured', development_changes_recorded: 'Development outbox recorded',
  lineage_transformed: 'Downstream projections updated', anomalies_assessed: 'Anomaly checks completed',
  impact_calculated: 'Business impact calculated', recovery_previewed: 'Recovery preview created',
  recovery_approved: 'Recovery approved', recovery_verified: 'Data integrity verified',
  evaluation_ready: 'Model evaluation completed',
}

export function Events({entries, onIncident}: {entries: Event[]; onIncident?: (id: string) => void}) {
  if (!entries.length) return <Empty>Waiting for the first system event.</Empty>
  return <div className="events">{entries.map(entry => {
    const label = eventNames[entry.kind] || human(entry.kind)
    const icon = entry.kind.includes('baseline') ? <Database size={15}/> :
      entry.kind.includes('recovery') ? <ShieldCheck size={15}/> :
      entry.kind.includes('lineage') ? <GitBranch size={15}/> :
      entry.kind.includes('failure') ? <AlertTriangle size={15}/> : <Activity size={15}/>
    const primary = Object.entries(entry.detail).find(([key]) => ['records', 'affected_orders', 'systems', 'transformed_records', 'detected_records', 'checked_orders'].includes(key))
    const text = primary ? `${String(primary[1])} ${primary[0].replaceAll('_', ' ')}` :
      entry.detail.position ? `LSN ${String(entry.detail.position)}` : 'Laboratory'
    return <div className="event" key={entry.id}>
      <span className={`event-icon ${entry.kind.includes('failure') ? 'event-alert' : ''}`}>{icon}</span>
      <div><strong>{label}</strong><small>{text}</small></div>
      <time>{clock(entry.created_at)}</time>
      {entry.simulation_id && onIncident && <button className="icon-button"
        aria-label={`Open incident for ${label}`} onClick={() => onIncident(entry.simulation_id!)}><ArrowUpRight size={15}/></button>}
    </div>
  })}</div>
}
export function CheckItem({children}: {children: ReactNode}) {
  return <li className="check-item"><Check size={16}/><span>{children}</span></li>
}
