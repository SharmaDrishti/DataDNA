import {useCallback, useEffect, useRef, useState} from 'react'
import type {MouseEvent} from 'react'
import {createRoot} from 'react-dom/client'
import {
  Activity, ArrowUpRight, Binary, ChevronDown, HelpCircle, Database, Dna, FlaskConical,
  GitBranch, LayoutGrid, ListChecks, Menu, Play, Radar, ShieldCheck, Siren, X,
} from 'lucide-react'
import {request} from './api'
import type {Anomaly, Dataset, Evaluation, Evidence, Event, GraphData, Monitoring, Overview as Summary, Plan, Projection, RollingSignal, Scenario, Simulation} from './api'
import {Anomalies, MlEvaluation, Monitor, SqlExplorer} from './Engineering'
import {Demo, IncidentPicker, Incidents, Lab, Lineage, Recovery} from './Operations'
import {Overview} from './Overview'
import './style.css'
import './motion.css'

const pages = {
  overview: {label: 'Overview', title: 'Resilience overview', subtitle: '', icon: LayoutGrid},
  lab: {label: 'Chaos Laboratory', title: 'Chaos Laboratory', subtitle: 'Inject realistic failures and watch their effects propagate.', icon: FlaskConical},
  lineage: {label: 'Data Lineage', title: 'Data Lineage Explorer', subtitle: 'Trace upstream dependencies and downstream blast radius.', icon: GitBranch},
  anomalies: {label: 'Anomaly Intelligence', title: 'Anomaly Intelligence', subtitle: 'Inspect data contracts, calibrated models, and the evidence behind each signal.', icon: Radar},
  incidents: {label: 'Incident Command', title: 'Incident Command Center', subtitle: 'Investigate root cause, review similar incidents, and quantify simulated exposure.', icon: Siren},
  recovery: {label: 'Recovery Center', title: 'Recovery Center', subtitle: 'Preview repairs, approve recovery, and verify data integrity.', icon: ShieldCheck},
  sql: {label: 'SQL Explorer', title: 'SQL Engineering Explorer', subtitle: 'Inspect financial reconciliation, temporal SQL, and extension-backed queries.', icon: Database},
  ml: {label: 'ML Evaluation', title: 'ML Evaluation', subtitle: 'Compare rule-based, statistical, and learned detectors on held-out scenarios.', icon: Binary},
  monitoring: {label: 'System Monitoring', title: 'System Monitoring', subtitle: 'Observe the database, worker queue, API and change stream.', icon: Activity},
  demo: {label: 'Guided Demo', title: 'Guided demonstration', subtitle: 'Investigate and resolve a duplicate settlement in a reproducible sandbox.', icon: Play},
}
type Page = keyof typeof pages
const pageOrder = Object.keys(pages) as Page[]
const groups: {label: string; items: Page[]}[] = [
  {label:'WORKSPACE', items:['overview','lab','lineage','anomalies','incidents','recovery']},
  {label:'ENGINEERING', items:['sql','ml','monitoring']},
]
function pageHref(page: Page) {
  return page === 'overview' ? '/' : `/${page}`
}

function pageFromLocation(): Page {
  const {pathname, hash} = window.location
  const name = pathname === '/' ? hash.slice(1) : pathname.replace(/^\/|\/$/g, '')
  return Object.prototype.hasOwnProperty.call(pages, name) ? name as Page : 'overview'
}

function App() {
  const [page, setPage] = useState<Page>(pageFromLocation)
  const [menu, setMenu] = useState(false)
  const [datasets, setDatasets] = useState<Dataset[]>([])
  const [selectedDataset, setDataset] = useState('')
  const [overview, setOverview] = useState<Summary | null>(null)
  const [simulations, setSimulations] = useState<Simulation[]>([])
  const [selectedSimulation, setSimulation] = useState('')
  const [scenarios, setScenarios] = useState<Scenario[]>([])
  const [graph, setGraph] = useState<GraphData | null>(null)
  const [root, setRoot] = useState('')
  const [direction, setDirection] = useState('downstream')
  const [evidence, setEvidence] = useState<Evidence | null>(null)
  const [anomalies, setAnomalies] = useState<Anomaly[]>([])
  const [rolling, setRolling] = useState<RollingSignal[]>([])
  const [projections, setProjections] = useState<Projection[]>([])
  const [evaluation, setEvaluation] = useState<Evaluation>()
  const [mon, setMonitor] = useState<Monitoring | null>(null)
  const [plan, setPlan] = useState<{sid: string; data: Plan} | null>(null)
  const [demoDataset, setDemoDataset] = useState('')
  const [demoSimulation, setDemoSimulation] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [online, setOnline] = useState(false)
  const [live, setLive] = useState(false)
  const [revision, setRevision] = useState(0)
  const refresh = useCallback(() => setRevision(i => i + 1), [])
  const requestNonce = useRef(0)
  const cursor = useRef(0)
  const simulationId = page === 'demo' ? demoSimulation : selectedSimulation || simulations[0]?.id || ''
  const current = simulations.find(item => item.id === simulationId)
  const dataset = datasets.find(d => d.id === selectedDataset && d.state === 'ready') || overview?.dataset || undefined
  const demo = datasets.find(d => d.id === demoDataset)
  const currentPlan = plan?.sid === simulationId ? plan?.data || null : null

  const go = useCallback((next: Page, section?: 'baselines') => {
    const hash = section ? `#${section}` : ''
    if (window.location.pathname !== pageHref(next) || window.location.hash !== hash) {
      window.history.pushState(null, '', pageHref(next) + hash)
    }
    setPage(next)
    setMenu(false)
    if (section) document.getElementById(section)?.scrollIntoView()
    else window.scrollTo(0, 0)
  }, [])
  const follow = (event: MouseEvent<HTMLAnchorElement>, next: Page, section?: 'baselines') => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    go(next, section)
  }
  useEffect(() => {
    if (page === 'lab' && window.location.hash === '#baselines') document.getElementById('baselines')?.scrollIntoView()
  }, [page])
  useEffect(() => {
    const sync = () => {
      const next = pageFromLocation()
      const {pathname, hash, search} = window.location
      if (pathname === '/' && hash === `#${next}`) window.history.replaceState(null, '', pageHref(next) + search)
      setPage(next)
      setMenu(false)
    }
    sync()
    window.addEventListener('popstate', sync)
    window.addEventListener('hashchange', sync)
    return () => {
      window.removeEventListener('popstate', sync)
      window.removeEventListener('hashchange', sync)
    }
  }, [])

  useEffect(() => {
    let stopped = false, socket: WebSocket | undefined, retry: number | undefined
    const connect = () => {
      const url = new URL('/api/live', window.location.href)
      url.protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      url.searchParams.set('after', String(cursor.current))
      socket = new WebSocket(url)
      socket.onopen = () => {setLive(true); refresh()}
      socket.onmessage = message => {
        const content = JSON.parse(message.data) as Event
        if (content.id) {
          cursor.current = Math.max(cursor.current, content.id)
          refresh()
        }
      }
      socket.onclose = () => {
        setLive(false)
        if (!stopped) retry = window.setTimeout(connect, 2000)
      }
    }
    connect()
    const poll = window.setInterval(refresh, 3600)
    void request<Scenario[]>('/scenarios').then(setScenarios).catch(() => null)
    void request<{id: string}>('/demo/baseline', {}).then(value => {setDemoDataset(value.id); refresh()}).catch(() => null)
    return () => {stopped = true; clearInterval(poll); clearTimeout(retry); socket?.close()}
  }, [refresh])

  useEffect(() => {
    const nonce = ++requestNonce.current
    void Promise.all([
      request<Dataset[]>('/datasets'),
      request<Summary>(selectedDataset ? `/overview?dataset_id=${selectedDataset}` : '/overview'),
      request<Simulation[]>('/simulations'),
    ]).then(([sources, headline, sims]) => {
      if (nonce !== requestNonce.current) return
      setDatasets(sources); setOverview(headline); setSimulations(sims); setOnline(true)
    }).catch(() => {if (nonce === requestNonce.current) setOnline(false)})
  }, [revision, selectedDataset])

  useEffect(() => {
    let current = true
    const load = async () => {
      const opts = new URLSearchParams({direction})
      if (simulationId) opts.set('sid', simulationId)
      if (root) opts.set('root', root)
      if (['lab','lineage'].includes(page)) {
        const lineage = await request<GraphData>(`/lineage?${opts}`)
        if (current) setGraph(lineage)
        if (page === 'lineage' && simulationId && root) {
          const sample = await request<Projection[]>(`/lineage/${simulationId}/projections?node=${root}&limit=4`)
          if (current) setProjections(sample)
        } else if (current) setProjections([])
      }
      if (simulationId && ['incidents','demo'].includes(page)) {
        const item = await request<Evidence>(`/incidents/${simulationId}/evidence`)
        if (current) setEvidence(item)
      }
      if (page === 'anomalies' && simulationId) {
        const [items, signals] = await Promise.all([
          request<Anomaly[]>(`/incidents/${simulationId}/anomalies`),
          request<RollingSignal[]>(`/incidents/${simulationId}/rolling`),
        ])
        if (current) {setAnomalies(items); setRolling(signals)}
      }
      if (['ml','anomalies'].includes(page)) {
        const results = await request<Evaluation[]>('/models/evaluations')
        if (current) setEvaluation(results[0])
      }
      if (page === 'monitoring') {
        const telemetry = await request<Monitoring>('/monitoring')
        if (current) setMonitor(telemetry)
      }
    }
    void load().catch(() => null)
    return () => {current = false}
  }, [page, revision, simulationId, root, direction])

  const run = useCallback(async (work: () => Promise<void>) => {
    setBusy(true); setError('')
    try {await work(); refresh()} catch (failure) {setError(failure instanceof Error ? failure.message : 'Request failed')}
    finally {setBusy(false)}
  }, [refresh])
  const pick = (id: string) => {setSimulation(id); setEvidence(null); setAnomalies([]); setRolling([]); setProjections([])}
  const openIncident = (id: string) => {pick(id); go('incidents')}
  const newBaseline = () => void run(async () => {
    const next = await request<{id: string}>('/demo/baseline', {})
    setDemoDataset(next.id)
  })
  const startDemo = () => void run(async () => {
    const next = await request<{id: string}>('/simulations', {dataset_id: demoDataset, failures:['duplicate_transactions']})
    setEvidence(null); setDemoSimulation(next.id)
  })
  const createPreview = () => void run(async () => {
    const data = await request<Plan>(`/recovery/${simulationId}/preview`, {})
    setPlan({sid: simulationId, data})
  })
  const approve = () => void run(async () => {
    if (currentPlan) await request(`/recovery/${simulationId}/execute`, {preview_id: currentPlan.preview_id, approved: true})
  })
  const pickNode = (id: string) => {setRoot(id); setProjections([]); if (page === 'lab') go('lineage')}
  const active = pages[page]
  const readyDatasets = datasets.filter(item => item.state === 'ready')
  const latest = readyDatasets[0] || (!selectedDataset ? overview?.dataset : undefined)
  const explicitBaseline = selectedDataset ? overview?.dataset : undefined
  const baselineChoices = explicitBaseline?.id === selectedDataset && explicitBaseline && !readyDatasets.some(item => item.id === selectedDataset)
    ? [...readyDatasets, explicitBaseline] : readyDatasets
  const baselineOptions = <>
    <option value="" disabled={!latest}>{latest ? `Auto · ${latest.size} · seed ${latest.seed}` : 'No baseline ready'}</option>
    {baselineChoices.map(item => <option key={item.id} value={item.id}>{item.size} · seed {item.seed} · {item.id.slice(0, 6)}</option>)}
    <option value="generate">Generate a baseline…</option>
  </>
  const changeBaseline = (value: string) => {
    if (value === 'generate') go('lab', 'baselines')
    else setDataset(value)
  }

  return <div className="shell">
    {menu && <button aria-label="Close navigation" className="nav-overlay" onClick={() => setMenu(false)}/>}
    <aside className={`sidebar ${menu ? 'sidebar-open' : ''}`}>
      <a href={pageHref('overview')} className="brand" onClick={e => follow(e, 'overview')}>
        <span className="brand-mark"><Dna size={25} strokeWidth={1.65}/></span>
        <strong>Data<em>DNA</em></strong>
      </a>
      <details className="workspace-switcher" key={page}>
        <summary><span className="workspace-icon"><LayersIcon/></span><span><strong>Retail enterprise</strong><small>Synthetic sandbox</small></span><ChevronDown className="workspace-caret" size={15}/></summary>
        <div className="workspace-details">
          <label htmlFor="sandbox-baseline">Sandbox baseline</label>
          <select id="sandbox-baseline" value={selectedDataset} onChange={event => changeBaseline(event.target.value)}>
            {baselineOptions}
          </select>
          <a href={`${pageHref('lab')}#baselines`} onClick={e => follow(e, 'lab', 'baselines')}>Manage baselines <ArrowUpRight size={13}/></a>
        </div>
      </details>
      <nav aria-label="Main navigation">
        {groups.map(group => <div className="nav-group" key={group.label}><p>{group.label}</p>{group.items.map(key => {
          const {icon: Icon, label} = pages[key]
          return <a href={pageHref(key)} key={key} aria-current={page === key ? 'page' : undefined} onClick={e => follow(e, key)}>
            <Icon size={18} strokeWidth={1.8}/><span>{label}</span>
          </a>
        })}</div>)}
      </nav>
      <div className="sidebar-bottom">
        <a href={pageHref('demo')} className={`nav-demo ${page === 'demo' ? 'nav-demo-active' : ''}`} aria-current={page === 'demo' ? 'page' : undefined}
          onClick={e => follow(e, 'demo')}><Play size={16}/> Guided demo <ArrowUpRight size={15}/></a>
        <a href="/docs" target="_blank" rel="noreferrer"><HelpCircle size={16}/> API documentation <ArrowUpRight size={14}/></a>
      </div>
    </aside>
    <div className="main-shell">
      <header className="topbar">
        <div className="breadcrumbs"><button className="icon-button mobile-menu" onClick={() => setMenu(!menu)} aria-label="Open navigation" aria-expanded={menu}><Menu size={20}/></button>
          <span>Workspace</span><span aria-hidden="true">/</span><strong>{active.label}</strong></div>
        <div className="top-actions">
          <span className={`connection ${online ? 'connected' : ''}`}><span/>{online ? (live ? 'Live' : 'Polling') : 'Connecting'}</span>
          <label className="top-select"><Database size={15}/><select aria-label="Active baseline" value={selectedDataset} onChange={e => changeBaseline(e.target.value)}>
            {baselineOptions}</select><ChevronDown size={14}/></label>
        </div>
      </header>
      <main className={`content ${page === 'overview' ? 'content-overview' : ''}`} data-entry={pageOrder.indexOf(page) % 2 ? 'right' : 'left'}>
        {page !== 'overview' && <div className="page-heading" key={`heading-${page}`}><div><h1>{active.title}</h1><p>{active.subtitle}</p></div>
          {['lineage','anomalies','incidents','recovery'].includes(page) && <IncidentPicker items={simulations} current={simulationId} onPick={pick}/>}
        </div>}
        {error && <div className="error-banner" role="alert"><span>{error}</span><button className="icon-button" onClick={() => setError('')} aria-label="Dismiss error"><X size={17}/></button></div>}
        <div key={`view-${page}`} className="workspace-view">
          {page === 'overview' && <Overview data={overview} onDemo={() => go('demo')} onLab={() => go('lab')} onIncident={openIncident}/>}
          {page === 'lab' && <Lab datasets={datasets} selected={dataset?.id || ''} scenarios={scenarios} current={current} graph={graph}
            onPickNode={pickNode} selectSimulation={pick} busy={busy} run={run}/>}
          {page === 'lineage' && <Lineage graph={graph} projections={projections} root={root} direction={direction} onSelect={pickNode} setDirection={setDirection}/>}
          {page === 'anomalies' && <Anomalies items={anomalies} rolling={rolling} sim={current} evaluation={evaluation} goEvaluation={() => go('ml')}/>}
          {page === 'incidents' && <Incidents sim={current} evidence={evidence} goRecovery={() => go('recovery')} run={run}/>}
          {page === 'recovery' && <Recovery sim={current} plan={currentPlan} busy={busy} createPreview={createPreview} approve={approve}/>}
          {page === 'sql' && <SqlExplorer dataset={dataset} run={run} busy={busy}/>}
          {page === 'ml' && <MlEvaluation dataset={dataset} evaluation={evaluation} run={run} busy={busy}/>}
          {page === 'monitoring' && <Monitor data={mon}/>}
          {page === 'demo' && <Demo dataset={demo} sim={current} evidence={evidence} plan={currentPlan} busy={busy}
            baseline={newBaseline} run={run} inject={startDemo} preview={createPreview} approve={approve} onReport={() => openIncident(simulationId)}/>}
        </div>
      </main>
    </div>
  </div>
}

function LayersIcon() {return <ListChecks size={18} strokeWidth={1.8}/>}
const root = document.getElementById('root')
if (root) createRoot(root).render(<App/>)
