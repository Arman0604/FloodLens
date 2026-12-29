import { apiRoot } from './studyRouting'
import { useEffect, useState } from 'react'
import { eventInventory, eventYear, getActiveScene } from './activeScene'
import type { components } from './api'

type Schema = components['schemas']
export type Comparison = Schema['Comparison']
export type Catalog = Schema['Catalog'] & { scene?: string }
export type Access = Schema['Access']
export type RouteKey = 'current' | 'flood_aware' | 'backup' | 'detour' | 'least_exposed'
export type RouteDisplay = 'all' | 'current' | 'detour' | 'least_exposed'
export type Result = { routes: Comparison; access: Access; impactQuery: string; needsLevelCrossing: boolean }

export function samePath(a: Comparison[RouteKey], b: Comparison[RouteKey]) {
  return a.status === 'FOUND' && b.status === 'FOUND' && a.directed_ids.length > 0 &&
    a.directed_ids.length === b.directed_ids.length &&
    a.directed_ids.every((id, i) => id === b.directed_ids[i])
}

export function comparisonKey(result: Comparison) {
  return !result.detour.geometry && result.least_exposed?.geometry ? 'least_exposed' : 'detour'
}

export function routeGroups(result: Comparison, mode: RouteDisplay): RouteKey[][] {
  const radar = result.version.evidence_source === 'radar'
  const shown: RouteKey[] = mode === 'all' ? ['current', 'flood_aware', 'backup'] : [mode]
  const comparison = comparisonKey(result)
  if (mode === 'all') shown.push(comparison)
  const groups: RouteKey[][] = []
  for (const key of shown) {
    if ((key === 'detour' || key === 'least_exposed') && (!radar || key !== comparison)) continue
    if (!result[key]?.geometry) continue
    // Keep a blue overlay even when the two paths coincide exactly.
    const match = groups.find(([first]) =>
      !(key === comparison && first === 'current') && samePath(result[first], result[key]))
    if (match) match.push(key)
    else groups.push([key])
  }
  return groups
}

async function read<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(url.includes('custom-') ? 90000 : 20000)]),
  })
  if (!response.ok)
    throw new Error(
      response.status === 409
        ? 'Study version changed. Reload the map.'
        : 'Could not load route data.',
    )
  return response.json()
}

// Key the displayed value synchronously so even the first render after an input change is clean.
export function useRoutingData<T>(key: string, loader: (signal: AbortSignal) => Promise<T>) {
  const [attempt, retry] = useState(0)
  const [entry, set] = useState<{ request: string; value?: T; error?: string }>()
  const request = JSON.stringify([key, attempt])
  useEffect(() => {
    if (!key) return
    const pending = new AbortController()
    loader(pending.signal)
      .then((value) => {
        if (!pending.signal.aborted) set({ request, value })
      })
      .catch((e: unknown) => {
        if (!pending.signal.aborted)
          set({ request, error: e instanceof Error ? e.message : 'Request failed' })
      })
    return () => pending.abort()
  }, [key, request, loader])
  return { ...(entry?.request === request ? entry : {}), retry: () => retry((n) => n + 1) }
}

// A full analysis of a small radar tile can still miss part of the road network.
export function routingScene(inventory: Schema['Inventory'], requested: string | null, saved: string) {
  const area = inventory.regions.find((region) => region.id === 'full')?.bounds
  if (!area) return
  const scans = inventory.scenes.filter(({ job, header }) => {
    const [west, south, east, north] = header.bounds
    return job.state === 'succeeded' && header.region === 'full' &&
      west <= area[0] && south <= area[1] && east >= area[2] && north >= area[3]
  })
  const preferred = scans.find((s) => s.job.id === requested) ?? scans.find((s) => s.job.id === saved)
  if (preferred) return preferred.job.id
  if (eventYear) return scans[0]?.job.id
  return scans.sort((a, b) => b.header.acquired.localeCompare(a.header.acquired) ||
    b.job.created_at.localeCompare(a.job.created_at))[0]?.job.id
}

export function catalogLoader(key: string) {
  return async (signal: AbortSignal): Promise<Catalog> => {
    const study = new URLSearchParams(key).get('study_id')
    const [catalog, inventory] = await Promise.all([
      read<Catalog>(apiRoot + '/scenarios?' + key, signal),
      read<Schema['Inventory']>(apiRoot + '/studies/' + study + '/scenes', signal).catch(
        () => undefined,
      ),
    ])
    const requested = new URLSearchParams(location.hash.split('?')[1]).get('scene')
    const scene = inventory && routingScene(eventInventory(inventory), requested, study ? getActiveScene(study) : '')
    return { ...catalog, scene }
  }
}

export function resultLoader(key: string) {
  return async (signal: AbortSignal): Promise<Result> => {
    const q = new URLSearchParams(key)
    const root = apiRoot + '/scenarios/' + encodeURIComponent(q.get('scenario')!)
    q.delete('scenario')
    const versions = new URLSearchParams({
      planner: 'true',
      study_version: q.get('study_version')!,
      graph_sha256: q.get('graph_sha256')!,
      scenario_digest: q.get('scenario_digest')!,
      destination: q.get('destination')!,
      avoid_self_crossings: q.get('avoid_self_crossings')!,
      avoid_radar_water: q.get('avoid_radar_water')!,
      ...(q.has('scene_id') ? { scene_id: q.get('scene_id')! } : {}),
    })
    const [initial, access] = await Promise.all([
      read<Comparison>(root + '/routes?' + q, signal),
      read<Access>(root + '/access?' + versions, signal),
    ])
    // Prefer a simple line. If the only way through uses an overpass,
    // retain the selected water rules, closures, direction and radar scene.
    const needsLevelCrossing = q.get('avoid_self_crossings') === 'true' &&
      initial.current.status === 'SELF_CROSSING_REQUIRED'
    if (needsLevelCrossing) q.set('avoid_self_crossings', 'false')
    const routes = needsLevelCrossing
      ? await read<Comparison>(root + '/routes?' + q, signal)
      : initial
    const selected = access.scenario?.rows.find((row) => row.origin === routes.origin)
    if (
      access.connectivity?.destination !== routes.hospital ||
      access.connectivity.prefer_no_self_crossings !== (versions.get('avoid_self_crossings') === 'true') ||
      access.connectivity.avoid_radar_water !== (versions.get('avoid_radar_water') === 'true') ||
      (access.connectivity.avoid_radar_water && access.version.run_id !== routes.version.run_id) ||
      !selected || selected.current_m[routes.hospital] !== (routes.current.distance_m ?? null) ||
      routes.version.scenario_digest !== access.version.scenario_digest ||
      routes.version.scenario_digest !== q.get('scenario_digest') ||
      routes.version.graph_sha256 !== q.get('graph_sha256') ||
      routes.version.study_version !== q.get('study_version') ||
      routes.origin !== q.get('origin') ||
      routes.hospital !== q.get('destination') ||
      (q.has('scene_id') && routes.version.run_id !== q.get('scene_id')) ||
      routes.objective !== q.get('objective') ||
      String(routes.backup_requested) !== q.get('backup')
    )
      throw new Error('Study version changed. Reload the map.')
    return { routes, access, impactQuery: versions.toString(), needsLevelCrossing }
  }
}

export function nearestDistance(values: Record<string, number | null>) {
  const distances = Object.values(values).filter((n): n is number => n != null)
  return distances.length ? Math.min(...distances) : null
}
