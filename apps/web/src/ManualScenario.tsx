import { apiRoot } from './studyRouting'
import { fetchJsonWithRetry } from './layerCache'
import { useCallback, useMemo, useState } from 'react'
import {
  ArrowUpDown,
  ArrowUpRight,
  ChevronDown,
  Droplets,
  Hospital,
  Info,
  Layers,
  MapPin,
  MapPinned,
  Plus,
  Route,
  Save,
  Search,
  Shuffle,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react'
import type { components } from './api'
import { nearestDistance, useRoutingData } from './planner'
import './disruptions.css'

type Schema = components['schemas']
type Impact = Schema['Impact']
type Parent = Schema['Summary']
type Road = Schema['RoadExposure']
type Category = Exclude<Road['state'], 'outside'> | ''

const titles: Record<Exclude<Road['state'], 'outside'>, string> = {
  flagged: 'Flagged',
  review: 'Review crossing',
  unknown: 'Unknown',
  unflagged: 'Unflagged',
}

const badgeColors: Record<Exclude<Road['state'], 'outside'>, string> = {
  flagged: '#bd3813',
  review: '#8e268d',
  unknown: '#756798',
  unflagged: '#475569',
}

function distance(m: number | null) {
  return m == null ? 'No path' : m.toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
}

function changeText(a: number | null, b: number | null) {
  if (a === b) return '—'
  if (b == null) return 'Lost path'
  if (a == null) return 'New path'
  return (b > a ? '+' : '') + (b - a).toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
}

async function request<T>(path: string, body?: string, signal?: AbortSignal): Promise<T> {
  try {
    return await fetchJsonWithRetry<T>(
      apiRoot + '/' + path,
      body === undefined
        ? {}
        : {
            method: 'POST',
            body,
            headers: { 'Content-Type': 'application/json' },
          },
      { signal, retries: 2, timeoutMs: 60000 },
    )
  } catch (err) {
    if (err instanceof TypeError) {
      throw new Error('Connection interrupted while calculating access. Please retry.', {
        cause: err,
      })
    }
    throw err
  }
}

export function ManualScenario({
  scene,
  parent,
  data,
  names,
  originRegions,
  groupMembers,
  inspectedRoad,
  onSelectRoads,
}: {
  scene: string
  parent: Parent
  data: Impact
  names: Record<string, string>
  originRegions: Record<string, string>
  groupMembers: Record<string, readonly string[]>
  inspectedRoad: string
  onSelectRoads?: (
    selection: { label: string; segments: string[] } | null,
    scrollToMap?: boolean,
  ) => void
}) {
  const [isOpen, setIsOpen] = useState(false)
  const [filter, setFilter] = useState<Category>('')
  const [query, setQuery] = useState('')
  const [picked, setPicked] = useState('')
  const [selectedUnits, setSelectedUnits] = useState<string[]>([])
  const [saved, setSaved] = useState<Parent | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')

  const closedInParent = useMemo(() => new Set(parent.closed), [parent.closed])
  const segmentToUnit = useMemo(() => {
    const map = new Map<string, string>()
    for (const [unit, members] of Object.entries(groupMembers)) {
      for (const seg of members) map.set(seg, unit)
    }
    return map
  }, [groupMembers])

  const unitFor = useCallback(
    (segmentId: string) => segmentToUnit.get(segmentId) ?? segmentId,
    [segmentToUnit],
  )
  const expandUnit = useCallback(
    (unit: string) => [...(groupMembers[unit] ?? [unit])],
    [groupMembers],
  )
  const expandAll = useCallback(
    (units: string[]) => [...new Set(units.flatMap((u) => expandUnit(u)))],
    [expandUnit],
  )

  const selectedUnitSet = useMemo(() => new Set(selectedUnits), [selectedUnits])
  const expandedSegments = useMemo(() => expandAll(selectedUnits), [expandAll, selectedUnits])

  const inRegionIds = useMemo(
    () =>
      Object.keys(data.roads).filter(
        (id) => data.roads[id].state !== 'outside' && !closedInParent.has(id),
      ),
    [data.roads, closedInParent],
  )

  const matchesCategory = useCallback(
    (road: Road, active: Category) => {
      if (road.state === 'outside') return false
      if (!active) return true
      return road.state === active || (active === 'unknown' && road.coverage + 1e-12 < data.min_coverage)
    },
    [data.min_coverage],
  )

  const availableSegments = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return inRegionIds
      .filter((id) => {
        if (selectedUnitSet.has(unitFor(id))) return false
        if (!matchesCategory(data.roads[id], filter)) return false
        if (needle && !id.toLowerCase().includes(needle)) return false
        return true
      })
      .sort((a, b) => {
        const diff = data.roads[b].exposed_m - data.roads[a].exposed_m
        return diff !== 0 ? diff : data.roads[b].total_m - data.roads[a].total_m
      })
  }, [inRegionIds, selectedUnitSet, unitFor, matchesCategory, data.roads, filter, query])

  function applyUnits(next: string[], scrollToMap = false) {
    setSelectedUnits(next)
    setSaved(null)
    setSaveError('')
    const segments = expandAll(next)
    onSelectRoads?.(
      segments.length ? { label: 'Manual scenario', segments } : null,
      scrollToMap,
    )
  }

  function addSegment(segmentId: string) {
    if (!segmentId || !data.roads[segmentId] || data.roads[segmentId].state === 'outside') return
    if (closedInParent.has(segmentId)) return
    const unit = unitFor(segmentId)
    if (selectedUnitSet.has(unit)) return
    applyUnits([...selectedUnits, unit])
    setPicked('')
  }

  function removeUnit(unit: string) {
    applyUnits(selectedUnits.filter((u) => u !== unit))
  }

  const canAddInspected =
    !!inspectedRoad &&
    !!data.roads[inspectedRoad] &&
    data.roads[inspectedRoad].state !== 'outside' &&
    !closedInParent.has(inspectedRoad) &&
    !selectedUnitSet.has(unitFor(inspectedRoad))

  const hasHospital = data.facilities.length > 0
  const parentAccessKey = !hasHospital || !isOpen ? '' : parent.id + '|' + parent.scenario_digest + '|base'
  const parentAccess = useRoutingData(
    parentAccessKey,
    useCallback(
      async (signal: AbortSignal) => {
        const q = new URLSearchParams({ planner: 'true', scenario_digest: parent.scenario_digest })
        const res = await request<Schema['Access']>(
          'scenarios/' + encodeURIComponent(parent.id) + '/access?' + q,
          undefined,
          signal,
        )
        if (res.version.scenario_digest !== parent.scenario_digest || !res.scenario)
          throw new Error('The starting road network changed. Reload this scene.')
        return res.scenario
      },
      [parent.id, parent.scenario_digest],
    ),
  )

  const previewKey = hasHospital && selectedUnits.length
    ? parent.id + '|' + parent.scenario_digest + '|' + [...selectedUnits].sort().join(',')
    : ''
  const previewBody = useMemo(
    () => JSON.stringify({ closed_units: selectedUnits }),
    [selectedUnits],
  )
  const previewAccess = useRoutingData(
    previewKey,
    useCallback(
      async (signal: AbortSignal) => {
        const q = new URLSearchParams({ planner: 'true', scenario_digest: parent.scenario_digest })
        const res = await request<Schema['Access']>(
          'scenarios/' + encodeURIComponent(parent.id) + '/access/preview?' + q,
          previewBody,
          signal,
        )
        if (res.version.scenario_digest !== parent.scenario_digest || !res.scenario)
          throw new Error('The starting road network changed. Reload this scene.')
        return res.scenario
      },
      [parent.id, parent.scenario_digest, previewBody],
    ),
  )

  async function saveScenario() {
    if (!selectedUnits.length || saving) return
    setSaving(true)
    setSaveError('')
    try {
      const regionTag = data.region === 'full' ? 'Full' : data.region.toUpperCase()
      const merged = [...new Set([...parent.closed_units, ...selectedUnits])]
      const label = `Manual · ${regionTag} · ${selectedUnits.length} ${selectedUnits.length === 1 ? 'road' : 'roads'}`
      const created = await request<Parent>(
        'scenarios',
        JSON.stringify({
          study_version: parent.study_version,
          graph_sha256: parent.graph_sha256,
          parent_id: parent.id,
          parent_digest: parent.scenario_digest,
          action: 'snapshot',
          closed_units: merged,
          label,
        }),
      )
      setSaved(created)
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Unable to save manual scenario.')
    } finally {
      setSaving(false)
    }
  }

  const rows = useMemo(() => {
    const base = parentAccess.value
    const after = previewAccess.value
    if (!base || !after) return null
    const baseByOrigin = new Map(base.rows.map((r) => [r.origin, r]))
    return after.rows
      .filter((r) => data.region === 'full' || originRegions[r.origin] === data.region)
      .map((r) => {
        const before = nearestDistance(baseByOrigin.get(r.origin)?.current_m ?? {})
        const now = nearestDistance(r.current_m)
        return { id: r.origin, name: names[r.origin] ?? r.origin, before, now }
      })
  }, [parentAccess.value, previewAccess.value, data.region, originRegions, names])

  const changed = rows?.filter((r) => r.before !== r.now) ?? []
  const reachable = rows?.filter((r) => r.now != null).length ?? 0
  const lost = changed.filter((r) => r.now == null)
  const added = changed.reduce(
    (sum, r) => sum + (r.now != null && r.before != null ? r.now - r.before : 0),
    0,
  )
  const firstOrigin = changed[0]?.id ?? rows?.[0]?.id

  return (
    <details
      className="disruptions manualScenario"
      onToggle={(e) => setIsOpen(e.currentTarget.open)}
    >
      <summary>
        <SlidersHorizontal size={18} /> Manual Road Closure Scenario
        <ChevronDown size={18} />
      </summary>
      <section>
        <p>
          Pick any road segments inside <b>{data.region_label}</b> starting from{' '}
          <b>{parent.label}</b>. Selected segments are highlighted as flagged on the{' '}
          <b>Road evidence</b> map. {hasHospital ? "The table shows changes in distance to the nearest hospital." : "No hospital found on the mapped road network."}
        </p>

        <div className="manualControls">
          <label>
            Category filter
            <span className="manualFieldWrap">
              <Layers size={15} aria-hidden="true" />
              <select
                value={filter}
                onChange={(e) => {
                  setFilter(e.target.value as Category)
                  setPicked('')
                }}
              >
                <option value="">All in-region roads · {inRegionIds.length}</option>
                {(Object.keys(titles) as Exclude<Road['state'], 'outside'>[]).map((k) => (
                  <option key={k} value={k}>
                    {titles[k]} · {inRegionIds.filter((id) => matchesCategory(data.roads[id], k)).length}
                  </option>
                ))}
              </select>
            </span>
          </label>
          <label>
            Search segment ID
            <span className="manualFieldWrap">
              <Search size={15} aria-hidden="true" />
              <input
                type="search"
                placeholder="e.g. w129385…"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value)
                  setPicked('')
                }}
              />
            </span>
          </label>
          <label>
            Road segment ({availableSegments.length} available)
            <span className="manualFieldWrap">
              <Route size={15} aria-hidden="true" />
              <select value={picked} onChange={(e) => setPicked(e.target.value)}>
                <option value="">Choose a segment</option>
                {availableSegments.map((id) => {
                  const road = data.roads[id]
                  const stateLabel = road.state === 'outside' ? 'Outside' : titles[road.state]
                  return (
                    <option key={id} value={id}>
                      {road.exposed_m > 0 ? `${road.exposed_m.toFixed(1)} m exp · ` : ''}
                      {road.total_m.toFixed(1)} m · {stateLabel} · {id}
                    </option>
                  )
                })}
              </select>
            </span>
          </label>
          <button
            type="button"
            className="primary"
            disabled={!picked}
            onClick={() => addSegment(picked)}
          >
            <Plus size={16} /> Add Segment
          </button>
        </div>

        <div className="disruptionHead manualToolbar">
          <div className="disruptionActions">
            {canAddInspected && (
              <button type="button" onClick={() => addSegment(inspectedRoad)}>
                <Plus size={15} /> Add inspected road ({inspectedRoad.slice(0, 18)}…)
              </button>
            )}
            {selectedUnits.length > 0 && (
              <>
                <button
                  type="button"
                  onClick={() =>
                    onSelectRoads?.(
                      { label: 'Manual scenario', segments: expandedSegments },
                      true,
                    )
                  }
                >
                  <MapPin size={15} /> Show on map
                </button>
                <button type="button" disabled={saving} onClick={() => void saveScenario()}>
                  <Save size={15} /> {saving ? 'Saving…' : 'Save scenario'}
                </button>
                <button type="button" onClick={() => applyUnits([])}>
                  <Trash2 size={15} /> Clear all
                </button>
              </>
            )}
          </div>
          {saved && (
            <span className="manualSaved">
              Saved as <code>{saved.id.slice(0, 10)}</code>{' '}
              <a
                href={
                  '#overview?scenario=' +
                  encodeURIComponent(saved.id) +
                  '&scene=' +
                  encodeURIComponent(scene) +
                  (firstOrigin ? '&origin=' + encodeURIComponent(firstOrigin) : '')
                }
              >
                <MapPinned size={15} /> Open map
              </a>
            </span>
          )}
        </div>

        {saveError && <p role="alert">{saveError}</p>}

        {selectedUnits.length > 0 ? (
          <>
            <div className="manualChips" aria-label="Selected manual closure segments">
              {selectedUnits.map((unit) => {
                const members = expandUnit(unit)
                const road = data.roads[members[0]]
                const st = road && road.state !== 'outside' ? road.state : 'unknown'
                return (
                  <div className="manualChip" key={unit}>
                    <span className="manualBadge" style={{ background: badgeColors[st] }}>
                      {titles[st]}
                    </span>
                    <code>{unit}</code>
                    <span className="manualChipSep" aria-hidden="true">|</span>
                    <small>
                      <Droplets size={13} aria-hidden="true" />
                      {members.length > 1
                        ? `${members.length} segments closed`
                        : road
                          ? `${road.total_m.toFixed(1)} m · ${road.exposed_m.toFixed(1)} m water`
                          : ''}
                    </small>
                    <button
                      type="button"
                      aria-label={`Remove ${unit}`}
                      onClick={() => removeUnit(unit)}
                    >
                      <X size={14} />
                    </button>
                  </div>
                )
              })}
            </div>

            <div className="disruptionDetails manualTable" aria-live="polite">
              <div className="disruptionHead">
                <h3>
                  <Hospital size={17} aria-hidden="true" />
                  Manual Scenario Hospital Access
                  {data.region !== 'full' ? ' · ' + data.region_label : ''}
                </h3>
                <span className="manualFlaggedCount">
                  <Route size={14} aria-hidden="true" />
                  {expandedSegments.length} flagged{' '}
                  {expandedSegments.length === 1 ? 'segment' : 'segments'}
                </span>
              </div>

              {!hasHospital ? null : parentAccess.error || previewAccess.error ? (
                <div role="alert">
                  {parentAccess.error ?? previewAccess.error}{' '}
                  <button
                    type="button"
                    onClick={() => {
                      if (parentAccess.error) parentAccess.retry()
                      if (previewAccess.error) previewAccess.retry()
                    }}
                  >
                    Retry
                  </button>
                </div>
              ) : !rows ? (
                <p role="status">Calculating hospital access…</p>
              ) : (
                <>
                  <div className="disruptionMetrics">
                    <div className="disruptionMetricCard disruptionMetricOk">
                      <span className="disruptionMetricIcon"><Hospital size={19} aria-hidden="true" /></span>
                      <div>
                        <span>Can reach hospital</span>
                        <b>
                          {reachable} / {rows.length}
                        </b>
                      </div>
                    </div>
                    <div className="disruptionMetricCard">
                      <span className="disruptionMetricIcon"><Shuffle size={19} aria-hidden="true" /></span>
                      <div>
                        <span>Changed routes</span>
                        <b>{changed.length}</b>
                      </div>
                    </div>
                    <div className="disruptionMetricCard">
                      <span className="disruptionMetricIcon"><Route size={19} aria-hidden="true" /></span>
                      <div>
                        <span>Total extra distance</span>
                        <b>{reachable ? distance(added) : 'No path'}</b>
                      </div>
                    </div>
                  </div>
                  <p className="disruptionSummaryLine">
                    <Info size={15} aria-hidden="true" />
                    <span>
                      {lost.length
                        ? lost.length +
                          ' lost access.' +
                          (reachable ? ' Extra distance counts reachable routes only.' : '')
                        : changed.length
                          ? 'Longer routes from ' + changed.map((r) => r.name).join(', ') + '.'
                          : 'Hospital distances match the starting scenario.'}
                    </span>
                  </p>
                  <div className="impactScroll">
                    <table>
                      <thead>
                        <tr>
                          <th><span className="thIcon"><MapPin size={14} aria-hidden="true" /> Place</span></th>
                          <th><span className="thIcon"><ArrowUpRight size={14} aria-hidden="true" /> Starting</span></th>
                          <th><span className="thIcon"><Route size={14} aria-hidden="true" /> Manual scenario</span></th>
                          <th><span className="thIcon"><ArrowUpDown size={14} aria-hidden="true" /> Change</span></th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr key={r.id} className={r.before !== r.now ? 'changedAccess' : ''}>
                            <td>{r.name}</td>
                            <td>{distance(r.before)}</td>
                            <td>{distance(r.now)}</td>
                            <td>{changeText(r.before, r.now)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          </>
        ) : (
          <p className="manualEmpty">
            No segments selected yet. Choose a road segment above or click a road on the map and
            use <b>Add inspected road</b>.
          </p>
        )}
      </section>
    </details>
  )
}
