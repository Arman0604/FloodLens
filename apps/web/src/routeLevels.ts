import type { Entry } from './cartography'
import type { Comparison } from './planner'

type XY = [number, number]
export type Section = { level: number; points: XY[]; wet?: boolean }
export type Crossing = { kind: 'Underpass' | 'Flyover'; extent: XY[]; at: XY }

// Only a crossing inside both lines counts. A shared endpoint can be a real turn.
function intersection(a: XY, b: XY, c: XY, d: XY): XY | undefined {
  const x = b[0] - a[0], y = b[1] - a[1]
  const u = d[0] - c[0], v = d[1] - c[1]
  const det = x * v - y * u
  if (!det) return
  const dx = c[0] - a[0], dy = c[1] - a[1]
  const t = (dx * v - dy * u) / det
  const s = (dx * y - dy * x) / det
  if (t <= 0 || t >= 1 || s <= 0 || s >= 1) return
  return [a[0] + t * x, a[1] + t * y]
}

// Keep the API's directed coordinates. The road layer supplies just the level
// and vertex count, since an undirected feature may run the other way.
export function sections(route: Comparison['current'], roads: Map<string, Entry>, markWater = false) {
  const points = route.geometry?.coordinates ?? []
  if (!points.length) return []
  const water = new Set(markWater ? route.water_segments : [])
  const fallback = [{ level: 0, points, wet: water.size > 0 }]
  const parts: Section[] = []
  let start = 0
  for (const id of route.segment_ids) {
    const road = roads.get(id)
    if (!road || road.feature.geometry.type !== 'LineString') return fallback
    const p = road.feature.properties
    const level = Number(p.layer) || (p.tunnel && p.tunnel !== 'no' ? -1 : road.key === 'bridges' ? 1 : 0)
    const end = start + road.feature.geometry.coordinates.length - 1
    if (end >= points.length) return fallback
    const previous = parts.at(-1)
    const wet = water.has(id)
    if (previous?.level === level && previous.wet === wet) previous.points.push(...points.slice(start + 1, end + 1))
    else parts.push({ level, wet, points: points.slice(start, end + 1) })
    start = end
  }
  return start === points.length - 1 ? parts : fallback
}

export function crossings(parts: Section[]) {
  const hits = new Map<Section, Crossing>()
  for (const [i, first] of parts.entries()) {
    for (let j = i + 1; j < parts.length; j++) {
      const second = parts[j]
      if (first.level === second.level) continue
      const structure = first.level === 0 ? second : first
      for (let a = 1; a < first.points.length; a++) {
        for (let b = 1; b < second.points.length; b++) {
          const at = intersection(first.points[a - 1], first.points[a], second.points[b - 1], second.points[b])
          if (!at) continue
          // Include the connecting ramp in the zoom window, excluding long approaches.
          const extent = [at, ...first.points.slice(a),
            ...parts.slice(i + 1, j).flatMap((part) => part.points), ...second.points.slice(0, b)]
          const previous = hits.get(structure)
          if (previous) previous.extent.push(...extent)
          else hits.set(structure, { at, extent, kind: structure.level < 0 ? 'Underpass' : 'Flyover' })
        }
      }
    }
  }
  return [...hits.values()]
}
