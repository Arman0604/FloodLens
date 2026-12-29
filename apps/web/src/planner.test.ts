import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { sections } from './routeLevels'
import type { Entry } from './cartography'
import { resultLoader, routeGroups, routingScene, useRoutingData, type Comparison } from './planner'

it('removes stale routes, ignores late responses and clears results on errors', async () => {
  let finish!: (v: string) => void
  const slow = () =>
    new Promise<string>((resolve) => {
      finish = resolve
    })
  const current = async () => 'new geometry'
  const failed = async () => {
    throw new Error('Unavailable')
  }
  const { result, rerender } = renderHook(({ key, load }) => useRoutingData(key, load), {
    initialProps: { key: '1', load: slow },
  })
  rerender({ key: '2', load: current })
  await waitFor(() => expect(result.current.value).toBe('new geometry'))
  await act(async () => finish('old geometry'))
  expect(result.current.value).toBe('new geometry')
  rerender({ key: '3', load: failed })
  expect(result.current.value).toBeUndefined()
  await waitFor(() => expect(result.current.error).toBe('Unavailable'))
  expect(result.current.value).toBeUndefined()
})


afterEach(() => vi.unstubAllGlobals())

it.each(['SELF_CROSSING_REQUIRED', 'RADAR_WATER_BLOCKED', 'SCENARIO_DISCONNECTED'])(
  'only relaxes the crossing preference when the server returns %s', async (status) => {
    const version = { scenario_digest: 'test', graph_sha256: 'graph', study_version: 'study', run_id: 'scene' }
    const key = new URLSearchParams({
      scenario: 'open', origin: 'source', destination: 'target', scenario_digest: 'test',
      graph_sha256: 'graph', study_version: 'study', scene_id: 'scene', objective: 'distance',
      planner: 'true', backup: 'false', avoid_self_crossings: 'true', avoid_radar_water: 'true',
    })
    const calls: URLSearchParams[] = []
    vi.stubGlobal('fetch', async (url: string) => {
      if (url.includes('/access?')) {
        const params = new URL(url, 'http://localhost').searchParams
        expect(params.get('destination')).toBe('target')
        expect(params.get('avoid_radar_water')).toBe('true')
        expect(params.get('avoid_self_crossings')).toBe('true')
        return Response.json({
          version,
          connectivity: { destination: 'target', prefer_no_self_crossings: true, avoid_radar_water: true },
          scenario: { rows: [{ origin: 'source', current_m: { target: null } }] },
        })
      }
      const q = new URL(url, 'http://localhost').searchParams
      calls.push(q)
      return Response.json({
        version, origin: 'source', hospital: 'target', objective: 'distance', backup_requested: false,
        current: { status: q.get('avoid_self_crossings') === 'true' ? status : 'FOUND' },
      })
    })
    const result = await resultLoader(key.toString())(new AbortController().signal)
    const retry = status === 'SELF_CROSSING_REQUIRED'
    expect(result.needsLevelCrossing).toBe(retry)
    expect(result.routes.current.status).toBe(retry ? 'FOUND' : status)
    expect(calls).toHaveLength(retry ? 2 : 1)
    for (const call of calls) {
      expect(call.get('avoid_radar_water')).toBe('true')
      expect(call.get('scene_id')).toBe('scene')
    }
  },
)

it('keeps the safest overlay on shared roads and respects the selected map view', () => {
  const route = { status: 'FOUND', directed_ids: ['one'], geometry: { type: 'LineString' } }
  const result = {
    version: { evidence_source: 'radar' },
    current: route, flood_aware: route, detour: route, backup: {},
  } as Comparison
  expect(routeGroups(result, 'all')).toEqual([['current', 'flood_aware'], ['detour']])
  expect(routeGroups(result, 'current')).toEqual([['current']])
  expect(routeGroups(result, 'detour')).toEqual([['detour']])
  result.detour = { ...result.detour, directed_ids: ['two', 'three'] }
  expect(routeGroups(result, 'all')).toEqual([['current', 'flood_aware'], ['detour']])
  result.version.evidence_source = 'none'
  expect(routeGroups(result, 'all')).toEqual([['current', 'flood_aware']])
  result.version.evidence_source = 'radar'
  result.detour = { ...result.detour, status: 'NO_DRY_ROUTE', geometry: null }
  expect(routeGroups(result, 'all')).toEqual([['current', 'flood_aware']])
})

it('keeps the dry route separate from a measured water exposure comparison', () => {
  const route = { status: 'FOUND', directed_ids: ['one'], geometry: { type: 'LineString' } }
  const result = {
    version: { evidence_source: 'radar' },
    current: route, flood_aware: route, detour: { status: 'NO_DRY_ROUTE' },
    least_exposed: route, backup: {},
  } as Comparison
  expect(routeGroups(result, 'all')).toEqual([['current', 'flood_aware'], ['least_exposed']])
  expect(routeGroups(result, 'detour')).toEqual([])
  result.detour = result.current
  expect(routeGroups(result, 'all')).toEqual([['current', 'flood_aware'], ['detour']])
  expect(routeGroups(result, 'least_exposed')).toEqual([])
})

it('interrupts the blue dots on water-affected roads without changing route coordinates', () => {
  const coordinates = [[0, 1], [0, 2], [0, 3], [1, 4]]
  const segment_ids = ['a', 'b', 'c']
  const route = {
    geometry: { type: 'LineString', coordinates }, segment_ids, water_segments: ['b'],
  } as Comparison['least_exposed']
  const roads = new Map(segment_ids.map((id, i) => [id, {
    key: 'roads',
    feature: {
      id, type: 'Feature', properties: {},
      geometry: { type: 'LineString', coordinates: coordinates.slice(i, i + 2) },
    },
  } as Entry]))
  const parts = sections(route, roads, true)
  expect(parts.map((part) => part.wet)).toEqual([false, true, false])
  expect(parts.map((part) => part.points)).toEqual([[coordinates[0], coordinates[1]],
    [coordinates[1], coordinates[2]], [coordinates[2], coordinates[3]]])
  expect(sections(route, roads, false)).toHaveLength(1)
})

it('routes only with completed whole-area scans, including for old links and saved selections', () => {
  const bounds = [92.66, 26.26, 92.77, 26.36]
  const scan = (id: string, acquired: string, region = 'full', extent = bounds, state = 'succeeded') => ({
    job: { id, state, created_at: acquired },
    header: { acquired, region, bounds: extent },
  })
  const inventory = {
    regions: [{ id: 'full', bounds }],
    scenes: [
      scan('south-east', '2023-01-01', 'se'),
      scan('small-tile', '2023-01-02', 'full', [92.66, 26.26, 92.7, 26.36]),
      scan('pending', '2023-01-03', 'full', bounds, 'running'),
      scan('older', '2016-08-12'),
      scan('latest', '2022-06-18', 'full', [92.65, 26.25, 92.78, 26.37]),
    ],
  } as Parameters<typeof routingScene>[0]
  expect(routingScene(inventory, null, 'south-east')).toBe('latest')
  expect(routingScene(inventory, 'south-east', 'small-tile')).toBe('latest')
  expect(routingScene(inventory, 'older', 'latest')).toBe('older')
  expect(routingScene(inventory, null, 'older')).toBe('older')
  expect(routingScene({ ...inventory, scenes: inventory.scenes.slice(0, 3) }, null, 'south-east'))
    .toBeUndefined()
})
