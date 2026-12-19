export type Dataset = {
  id: string
  size: string
  state: string
  seed: number
  summary?: {orders: number; records: number; baseline_revenue_cents: number; counts: Record<string, number>; reconciled: boolean}
}
export type Event = {id: number; kind: string; simulation_id?: string; created_at: string; detail: Record<string, unknown>}
export type Monitoring = {
  database: string; transport: string; wal: {active: boolean; lag_bytes: number; checkpoint: string} | null
  queue: Record<string, number>; events_per_minute: number; active_workers: number
  api_requests: number; api_latency_ms: number | null; api_errors: number
  samples: {sampled_at: string; queue_depth: number; events_per_minute: number; wal_lag_bytes: number}[]
}
export type Overview = {
  dataset: Dataset | null; health_score: number | null; systems: number; active_incidents: number
  exposure_cents: number; detection_latency_ms: number | null
  trend: {day: string; orders: number; revenue_cents: number}[]
  activity: Event[]; monitoring: Monitoring
}
export type Impact = {
  affected_customers: number; corrupted_records: number; affected_orders: number; affected_systems: number
  downstream_systems: string[]; depth: number; critical_systems: string[]; severity: string
  reporting_discrepancy_cents: number; duplicate_exposure_cents: number; inventory_discrepancy_units: number
  simulated_exposure_cents: number; reliability_score: number; recovery_complexity: string
  system_records: Record<string, number>; methodology: Record<string, string>
  regional: Record<string, {orders: number; simulated_exposure_cents: number}>
}
export type Difference = {order_id: string; source: string; changes: {field: string; before_recovery: unknown; restored: unknown}[]}
export type Simulation = {
  id: string; dataset_id: string; state: string; title: string; created_at: string; error?: string
  config: {failures: string[]; severity: string; seed: number; percentage: number}
  impact?: Impact
  verification?: {reconciled: boolean; verified_orders: number; removed_projections: number; simulated_exposure_after_cents: number; comparison: Difference[]}
}
export type History = {id: string; title: string; description: string; resolution: string; score: number}
export type Evidence = {
  title: string; timeline: Event[]; root_nodes: string[]; classification: string; inferred_root: string | null
  wal_inserts: number; first_change: {position: string | null; operation: string; created_at: string} | null
  detection_latency_ms: number | null; similar: History[]
}
export type Plan = {
  preview_id: string; records: number; systems: string[]; actions: string[]; examples: Difference[]
  simulated_exposure_before_cents: number; expected_exposure_after_cents: number; similar_incidents: History[]
}
export type GraphNode = {id: string; label: string; category: string; critical: boolean; records: number; status: string}
export type GraphData = {
  nodes: GraphNode[]; edges: {source: string; target: string}[]
  traversal: {node: string; depth: number; path: string[]; critical: boolean}[]
}
export type Scenario = {id: string; name: string; target: string}
export type RollingSignal = {day: string; baseline: number; transactions: number; rolling_mean: number | null; z_score: number | null; flagged: boolean}
export type Projection = {change_id: string; order_id: string; depth: number; path: string[]; before: Record<string, unknown>; after: Record<string, unknown>}
export type ModelScore = {artifact_id: string; outlier: boolean; flags: string[]; scores: Record<string, number>; contributors: {feature: string; robust_deviation: number; reconstruction_error: number}[]}
export type Anomaly = {
  change_id: string; node: string; detected_at: string
  evidence: {order_id: string; confidence: string; rules: string[]; features: Record<string, number>; model: ModelScore | null}
}
export type Evaluation = {
  id: string; created_at: string; result: {
    version: string; training_ms: number; inference_ms_per_record: number
    training_rows: number; calibration_rows: number; clean_test_rows: number; injected_test_rows: number
    drift: {feature: string; statistic: number; p_value: number; significant: boolean}[]
    models: Record<string, {precision: number; recall: number; f1: number; pr_auc_average_precision: number
      false_positive_rate: number; confusion: Record<string, number>; curve: {recall: number; precision: number}[]
      category_recall: Record<string, number>}>
  }
}

export async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch('/api' + path, body === undefined ? undefined : {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    const detail = error?.detail
    throw new Error(Array.isArray(detail) ? detail.map((item: {msg: string}) => item.msg).join(' · ')
      : typeof detail === 'string' ? detail : `Request failed (${response.status})`)
  }
  return response.json()
}

export const count = (n: number | null | undefined) => n == null ? '—' : new Intl.NumberFormat('en-US').format(n)
export const money = (n: number | null | undefined) => n == null ? '—' :
  new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 2}).format(n / 100)
export const human = (value: string) => value.replaceAll('_', ' ').replace(/^./, letter => letter.toUpperCase())
export const clock = (value: string) => new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z')
  .toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false})
