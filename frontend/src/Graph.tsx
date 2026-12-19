import {useEffect, useRef, useState} from 'react'
import {Boxes, Database, GitBranch, LayoutDashboard, Workflow} from 'lucide-react'
import {count, human} from './api'
import type {GraphData} from './api'
import {Badge, Empty} from './ui'

const positions: Record<string, [number, number]> = {
  customers: [12, 25], products: [12, 73], orders: [31, 49], payments: [51, 15],
  shipping: [51, 49], inventory: [51, 83], pipeline: [69, 49], warehouse: [69, 82],
  finance: [88, 17], bi: [88, 49], features: [88, 81],
}

export function Graph({data, root, onSelect}: {data: GraphData | null; root?: string; onSelect: (value: string) => void}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const trace = useRef({key: '', started: 0})
  const [zoom, setZoom] = useState(100)
  const related = new Set(data?.traversal.map(row => row.node))
  const selected = data?.nodes.find(node => node.id === root)
  useEffect(() => {
    const flat = canvas.current
    if (!flat || !data) return
    const graph = data
    const ctx = flat.getContext('2d')
    if (!ctx) return
    const palette = getComputedStyle(flat)
    const pathColor = palette.getPropertyValue('--spruce').trim()
    const affectedColor = palette.getPropertyValue('--danger').trim()
    const edgeColor = palette.getPropertyValue('--sapphire').trim()
    const signalColor = palette.getPropertyValue('--coral').trim()
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const highlighted = new Set(graph.traversal.flatMap(({path}) => path.slice(1).map((id, index) => `${path[index]}/${id}`)))
    const traceKey = [...highlighted].sort().join(',')
    if (trace.current.key !== traceKey) trace.current = {key: traceKey, started: performance.now()}
    const {started} = trace.current
    const signalDuration = 2300
    let frame = 0

    const resizeCanvas = () => {
      cancelAnimationFrame(frame)
      const {clientWidth: width, clientHeight: height} = flat
      const ratio = window.devicePixelRatio || 1
      flat.width = width * ratio
      flat.height = height * ratio
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      const paths = graph.edges.map(edge => {
        const [a, b] = positions[edge.source] || [5, 5]
        const [c, d] = positions[edge.target] || [5, 5]
        const x = a * width / 100, y = b * height / 100, ex = c * width / 100, ey = d * height / 100
        const direction = highlighted.has(`${edge.source}/${edge.target}`) ? 1 :
          highlighted.has(`${edge.target}/${edge.source}`) ? -1 : 0
        const active = [edge.source, edge.target].every(id => graph.nodes.find(node => node.id === id)?.records)
        const path = new Path2D()
        path.moveTo(x, y)
        if (x === ex) path.lineTo(ex, ey)
        else path.bezierCurveTo((x + ex) / 2, y, (x + ex) / 2, ey, ex, ey)
        return {path, direction, active}
      })

      const draw = (now: number) => {
        const elapsed = now - started
        const animate = highlighted.size > 0 && elapsed < signalDuration && !reducedMotion.matches
        ctx.clearRect(0, 0, width, height)
        for (const {path, direction, active} of paths) {
          ctx.strokeStyle = direction ? pathColor : active ? affectedColor : edgeColor
          ctx.lineWidth = direction || active ? 2 : 1.2
          ctx.stroke(path)
          if (animate && direction) {
            ctx.save()
            ctx.strokeStyle = signalColor
            ctx.lineWidth = 3
            ctx.setLineDash([5, 15])
            ctx.lineDashOffset = -direction * elapsed / 38
            ctx.globalAlpha = Math.min(1, elapsed / 260, (signalDuration - elapsed) / 420)
            ctx.stroke(path)
            ctx.restore()
          }
        }
        if (animate) frame = requestAnimationFrame(draw)
      }
      draw(performance.now())
    }
    const resize = new ResizeObserver(resizeCanvas)
    resize.observe(flat)
    resizeCanvas()
    return () => {resize.disconnect(); cancelAnimationFrame(frame)}
  }, [data, zoom])
  if (!data?.nodes.length) return <Empty>Loading the enterprise dependency graph.</Empty>
  return <>
    <div className="graph-frame">
      <div className="graph-scroll">
        <div className="graph-board" style={{width: `${zoom}%`}}>
          <canvas ref={canvas} aria-hidden="true"/>
          {data.nodes.map(node => {
            const [x, y] = positions[node.id] || [5, 5]
            const Icon = node.category === 'Pipeline' ? Workflow : node.category === 'Consumer' ? LayoutDashboard :
              node.category === 'Storage' ? Boxes : Database
            return <button key={node.id} onClick={() => onSelect(node.id)} aria-pressed={root === node.id}
              className={`graph-node node-${node.status} ${root === node.id ? 'node-selected' : ''} ${root && related.size && !related.has(node.id) ? 'node-dim' : ''}`}
              style={{left: `${x}%`, top: `${y}%`}}>
              <Icon size={15}/><span>{node.label}</span><i aria-label={node.status}/>
            </button>
          })}
        </div>
      </div>
      <div className="graph-toolbar">
        <span><GitBranch size={15}/> {count(data.nodes.length)} systems</span>
        <div><button className="icon-button" aria-label="Zoom out" disabled={zoom <= 100} onClick={() => setZoom(z => z - 25)}>−</button><span>{zoom}%</span>
          <button className="icon-button" aria-label="Zoom in" disabled={zoom >= 175} onClick={() => setZoom(z => z + 25)}>+</button></div>
      </div>
    </div>
    {selected && <div className="selected-node"><div><strong>{selected.label}</strong><span>{human(selected.category)} · {count(selected.records)} affected orders</span></div>
      <Badge status={selected.status}/></div>}
  </>
}
