import { useEffect, useLayoutEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowDownUp,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  MapPin,
  Route,
  Search,
  Waves,
} from 'lucide-react'
import { comparisonKey, resultLoader, samePath, useRoutingData, type Catalog, type RouteDisplay, type RouteKey, type Result } from './planner'
import type { mount, Entry } from './cartography'
import { EditControls, ImpactPanel, type Editor } from './scenarios'
import { crossings, sections } from './routeLevels'
import './planner.css'

const labels = {
  current: 'Shortest route',
  flood_aware: 'Flood-aware route',
  backup: 'Independent backup',
  detour: 'Safest path',
  least_exposed: 'Lowest exposure',
}
const reasons: Record<string, string> = {
  EVIDENCE_REQUIRED: 'Flood analysis required',
  OUTSIDE_COVERAGE: 'Outside usable map coverage',
  BASELINE_DISCONNECTED: 'No baseline path',
  SCENARIO_DISCONNECTED: 'Disconnected by simulated closures',
  NO_QUALIFYING_ROUTE: 'No route meets the flood-avoidance criteria.',
  PROXIMITY_UNAVAILABLE: 'Proximity layer incomplete',
  NO_INDEPENDENT_BACKUP: 'No independent backup for this route.',
  SELF_CROSSING_REQUIRED: 'Requires a route that crosses itself',
  MAPPED_WATER_BLOCKED: 'No mapped crossing available',
  RADAR_WATER_BLOCKED: 'Blocked by the water filter',
  NO_DRY_ROUTE: 'No fully scanned path avoids water.',
  NO_DETOUR: 'No safest path available',
  SAME_NODE: 'Same road node',
}
const metres = (v?: number | null) =>
  v == null ? '—' : v.toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
const change = (v?: number | null) => (v == null ? '' : (v > 0 ? '+' : '') + metres(v))
type Props = {
  editor: Editor
  visible: boolean
  roads: Map<string, Entry>
  inspect: (entry: Entry) => void
  map: ReturnType<typeof mount> | null
  onConnectivity?: (info: { reachable: number; total: number }) => void
}

export function RoutePlanner(props: Props) {
  const { catalog, active, loadError, retry } = props.editor
  if (!catalog || !active)
    return (
      <div className="routePending">
        {loadError ? (
          <>
            <span role="alert">{loadError}</span>
            <button onClick={retry}>Retry</button>
          </>
        ) : (
          'Loading places…'
        )}
      </div>
    )
  if (catalog.origins.length + catalog.hospitals.length < 2)
    return <p>At least two linked places are needed to compare routes.</p>
  return <Planner {...props} catalog={catalog} preset={active} />
}

function Planner({
  catalog,
  map,
  editor,
  preset,
  roads,
  inspect,
  visible,
  onConnectivity,
}: Props & { catalog: Catalog; preset: Catalog['scenarios'][number] }) {
  const places = [...catalog.origins, ...catalog.hospitals]
  const query = new URLSearchParams(location.hash.split('?')[1])
  const [origin, pick] = useState(() =>
    places.find((p) => p.id === query.get('origin'))?.id ?? places[0].id)
  const [target, destination] = useState(() =>
    places.find((p) => p.id !== origin && p.id === query.get('destination'))?.id ??
      catalog.hospitals.find((h) => h.id !== origin)?.id ?? places.find(p => p.id !== origin)!.id)
  const scenario = preset.id
  function swap() {
    pick(target)
    destination(origin)
  }
  const key = new URLSearchParams({
    study_version: catalog.study_version,
    graph_sha256: catalog.graph_sha256,
    scenario,
    scenario_digest: preset.scenario_digest,
    origin,
    destination: target,
    planner: 'true',
    ...(catalog.scene ? { scene_id: catalog.scene } : {}),
    objective: 'distance',
    backup: 'false',
    avoid_self_crossings: 'true',
    avoid_radar_water: 'false',
  }).toString()
  const [display, setDisplay] = useState<{ trip: Result; mode: RouteDisplay }>()
  const data = useRoutingData(
    key,
    useMemo(() => resultLoader(key), [key]),
  )
  const connectivity = data.value?.access.connectivity
  useEffect(() => {
    if (connectivity && onConnectivity) {
      onConnectivity({ reachable: connectivity.reachable_pairs, total: connectivity.total_pairs })
    }
  }, [connectivity, onConnectivity])
  const r = data.value?.routes
  const accessRows = data.value?.access.scenario?.rows
  const affected = accessRows?.filter((row) => row.current_m[target] !== row.baseline_m[target])
  const baseline = accessRows?.find((row) => row.origin === origin)?.baseline_m[target]
  const destinationName = places.find((p) => p.id === target)?.name
  const mode = display && display.trip === data.value ? display.mode : 'all'
  const comparison = r ? comparisonKey(r) : 'detour'
  const exposed = comparison === 'least_exposed'
  const focus = mode === 'all' ? 'current' : mode
  const selectMode = (mode: RouteDisplay) => {
    setDisplay(data.value && mode !== 'all' ? { trip: data.value, mode } : undefined)
  }
  const identical = !!r && samePath(r.current, r[comparison])
  const nwStart = catalog.origins.find((p) => p.name === 'Daccapatty')
  const nwEnd = catalog.origins.find((p) => p.name === 'Mission Market')
  const levels = useMemo(() => {
    if (!r) return []
    return crossings(sections(r[focus], roads))
  }, [r, roads, focus])
  useLayoutEffect(() => {
    map?.drawClosures(preset.closed)
    return () => map?.drawClosures([])
  }, [map, preset.closed])
  useLayoutEffect(() => {
    map?.routes(r, preset.closed, mode, -1, visible)
    return () => map?.routes(undefined, [], 'all', -1)
  }, [map, r, preset, mode, visible])
  const quadrantOrder = [
    ['nw', 'Q1 · North-West'],
    ['ne', 'Q2 · North-East'],
    ['sw', 'Q3 · South-West'],
    ['se', 'Q4 · South-East'],
  ] as const
  const hospitalIds = new Set(catalog.hospitals.map((h) => h.id))
  const options = quadrantOrder.map(([id, label]) => {
    const items = places.filter((p) => (p.region ?? 'nw') === id)
    if (!items.length) return null
    return (
      <optgroup key={id} label={label}>
        {items.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
            {hospitalIds.has(o.id) ? ' (Hospital)' : ''}
          </option>
        ))}
      </optgroup>
    )
  })
  return (
    <>
      <div className="routeSidebar">
        <div className="planner">
          <div className="row plannerHead">
            <h2>
              <Route />
              Route Planner
            </h2>
            <button
              onClick={() => map?.routes(r, preset.closed, mode, -1, true, true)}
              disabled={!r}
            >
              Fit Routes
            </button>
          </div>
          <label>
            Source
            <select
              value={origin}
              onChange={(e) => (e.target.value === target ? swap() : pick(e.target.value))}
            >
              {options}
            </select>
          </label>
          <button
            className="swapPlaces"
            aria-label="Swap source and destination"
            title="Swap source and destination"
            onClick={swap}
          >
            <ArrowDownUp size={15} />
          </button>
          <label>
            Destination
            <select
              value={target}
              onChange={(e) => (e.target.value === origin ? swap() : destination(e.target.value))}
            >
              {options}
            </select>
          </label>
          <label>
            Scenario
            <select
              value={scenario}
              disabled={editor.saving}
              onChange={(e) => editor.choose(e.target.value)}
            >
              {catalog.scenarios
                .filter((p) => !p.created_at && !p.run_id && !p.region)
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              {quadrantOrder.map(([id, label]) => {
                const items = catalog.scenarios.filter(
                  (p) => !p.created_at && !p.run_id && p.region === id,
                )
                if (!items.length) return null
                return (
                  <optgroup key={id} label={label}>
                    {items.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </optgroup>
                )
              })}
              {preset.created_at && <option value={preset.id}>{preset.label}</option>}
            </select>
          </label>
          <EditControls key={scenario} editor={editor} />
          {preset.closed.length > 0 && (
            <button className="fitClosures" onClick={() => map?.fitClosures()}>
              <span aria-hidden="true">×</span>
              {preset.closed.length === 1 ? 'Locate closed road' : 'Show closed roads'}
            </button>
          )}
        </div>
        {data.error ? (
          <div className="routePending" role="alert">
            {data.error}
            <button onClick={data.retry}>Retry</button>
          </div>
        ) : !r || !data.value ? (
          <div className="routePending">Comparing routes…</div>
        ) : (
          <div className="routeSummaryCard" aria-live="polite">
            <div className="routeSummaryHead">
              <Route size={19} strokeWidth={2.1} aria-hidden="true" />
              <h2>Route Summary</h2>
            </div>
            {r.current.geometry && catalog.scene && r[comparison].geometry && (
              <div className="routeDisplay">
                <div role="group" aria-label="Routes shown on map">
                  {(['all', 'current', comparison] as const).map((id) => (
                    <button key={id} className={'view-' + id} aria-pressed={mode === id}
                      onClick={() => selectMode(id)}>
                      {id === 'all' ? 'Compare' : (
                        <>
                          <span><i />{id === 'current' ? 'Shortest' : exposed ? 'Min. overlap' : 'Safest'}</span>
                          <small>{metres(r[id].distance_m)}</small>
                        </>
                      )}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {(() => {
              const activePath = r[focus]
              const distText =
                activePath.status === 'FOUND' ? metres(activePath.distance_m) : reasons[activePath.status]
              const waterVal = activePath.water_m
              const newWaterVal = activePath.exposed_m
              const unassessedVal = activePath.unassessed_m
              return (
                <>
                  <div className="summaryMetricList">
                    <div className="summaryMetric">
                      <span><Search size={15} aria-hidden="true" />Distance</span>
                      <b>{distText}</b>
                    </div>
                    <div className="summaryMetric">
                      <span><Waves size={15} aria-hidden="true" />Water on route</span>
                      <b>{waterVal != null ? metres(waterVal) : '—'}</b>
                    </div>
                    <div className="summaryMetric">
                      <span><BarChart3 size={15} aria-hidden="true" />New water (vs. baseline)</span>
                      <b>{newWaterVal != null ? metres(newWaterVal) : '—'}</b>
                    </div>
                    {unassessedVal != null && unassessedVal > 0 && (
                      <div className="summaryMetric">
                        <span><MapPin size={15} aria-hidden="true" />Unassessed</span>
                        <b>{metres(unassessedVal)}</b>
                      </div>
                    )}
                  </div>
                  {exposed ? (
                    <div className="summaryCallout summaryCalloutInfo" role="status">
                      <AlertTriangle size={16} aria-hidden="true" />
                      <span>
                        No dry path found. Water overlap:{' '}
                        {r.current.water_m != null ? metres(r.current.water_m) + ' shortest · ' : ''}
                        {metres(r.least_exposed.water_m)} minimum.
                        {identical ? ' Both routes follow the same roads.' : ''}
                      </span>
                    </div>
                  ) : catalog.scene && r.current.geometry && r.detour.geometry ? (
                    identical ? (
                      <div className="summaryCallout summaryCalloutOk" role="status">
                        <CheckCircle2 size={16} aria-hidden="true" />
                        <span>Shortest and safest follow the same route in this scenario.</span>
                      </div>
                    ) : (
                      <div className="summaryCallout summaryCalloutInfo" role="status">
                        <CheckCircle2 size={16} aria-hidden="true" />
                        <span>
                          Shortest and safest take different roads.
                          {(r.current.unassessed_m ?? 0) > (r.detour.unassessed_m ?? 0) &&
                            ' Safest cuts unassessed distance by ' +
                              metres((r.current.unassessed_m ?? 0) - (r.detour.unassessed_m ?? 0)) + '.'}
                        </span>
                      </div>
                    )
                  ) : (
                    <div className="summaryCallout summaryCalloutInfo" role="status">
                      <AlertTriangle size={16} aria-hidden="true" />
                      <span>{!r.current.geometry
                        ? 'No route is available for this trip. Water distances cannot be measured.'
                        : catalog.scene
                          ? 'The selected scan does not cover a complete comparison route.'
                          : 'A whole-area radar scan is needed to compare flood exposure.'}</span>
                    </div>
                  )}
                </>
              )
            })()}
            <details className="summaryMore">
              <summary>All route details</summary>
              <div className="routeSummary">
              {r.current.status === 'MAPPED_WATER_BLOCKED' && (
                <p>No open road crosses the mapped water at a tagged bridge or tunnel.</p>
              )}
              {catalog.scene && r.current.geometry && focus === 'current' &&
                (r.current.exposed_m ?? 0) > 0 && (
                  <p className="routeExposure">The shortest route overlaps {metres(r.current.exposed_m)} of possible new water. It is shown for distance comparison.</p>
                )}
              {catalog.scene && r.current.geometry && r.detour.geometry && !identical && (
                <div className="pathComparison">
                  <strong>Shortest and safest take different roads.</strong>
                  {(r.current.unassessed_m ?? 0) > (r.detour.unassessed_m ?? 0) && (
                    <span>Safest reduces unassessed distance by {metres((r.current.unassessed_m ?? 0) - (r.detour.unassessed_m ?? 0))}.</span>
                  )}
                </div>
              )}
              {nwStart && nwEnd && catalog.scene &&
                (origin !== nwStart.id || target !== nwEnd.id) &&
                (identical || !r.detour.geometry) && preset.closed.length === 0 && (
                  <button className="nwExample" onClick={() => {
                    pick(nwStart.id)
                    destination(nwEnd.id)
                    selectMode('all')
                  }}>
                    Try Daccapatty <ArrowRight size={13} /> Mission Market
                  </button>
                )}
              <div className="baseline">
                Baseline <b>{metres(baseline)}</b>
                <span>
                  {r.version.evidence_date
                    ? 'Whole area · ' + r.version.evidence_date + ' · ' + r.version.model
                    : 'A whole-area radar scan is needed to compare flood exposure.'}
                </span>
              </div>
              {(
                [
                  'current',
                  'flood_aware',
                  ...(catalog.scene ? [comparison] : []),
                ] as RouteKey[]
              ).map((k) => {
                const path = r[k]
                const delta = k === 'current'
                  ? baseline != null && path.distance_m != null ? path.distance_m - baseline : null
                  : path.added_vs_current_m
                return (
                  <div key={k} className={'routeRow ' + k}>
                    <strong>
                      <i />
                      {labels[k]}
                    </strong>
                    <b>
                      {path.status === 'FOUND' ? metres(path.distance_m) : reasons[path.status]}
                    </b>
                    {k !== 'current' && samePath(path, r.current) && (
                      <small>Same roads as shortest</small>
                    )}
                    {k === comparison && !identical && samePath(path, r.flood_aware) && (
                      <small>Same roads as flood-aware</small>
                    )}
                    {delta != null && delta !== 0 && (
                      <small>
                        {change(delta)} vs {k === 'current' ? 'baseline' : 'shortest'}
                      </small>
                    )}
                    {path.near_m != null && <small>{metres(path.near_m)} in band</small>}
                    {path.status === 'FOUND' &&
                      (path.exposed_m != null || path.bridges > 0 || path.untagged_water > 0) && (
                        <small>
                          {[
                            ...(path.exposed_m != null ? [metres(path.exposed_m) + ' new water'] : []),
                            ...(path.unassessed_m != null && path.unassessed_m > 0
                              ? [metres(path.unassessed_m) + ' unassessed']
                              : []),
                            ...(path.bridges > 0
                              ? [path.bridges + (path.bridges === 1 ? ' bridge' : ' bridges')]
                              : []),
                          ].join(' · ')}
                        </small>
                      )}
                    {path.warnings.length > 0 && (
                      <small className="hazards">
                        {path.warnings
                          .map((w) =>
                            w === 'unknown'
                              ? 'Unassessed roads'
                              : w === 'flagged'
                                ? 'Flagged roads'
                                : w === 'review'
                                  ? 'Crossing review'
                                  : w === 'water_crossing'
                                    ? 'Untagged waterway'
                                    : 'Study edge',
                          )
                          .join(' · ')}
                      </small>
                    )}
                  </div>
                )
              })}
              {levels.length > 0 && (
                <div className="routeLevels">
                  <strong>{labels[focus]} crossings</strong>
                  <p>
                    {data.value.needsLevelCrossing && 'Every available route needs a crossing. '}
                    These roads cross at different heights. Follow the arrows to see where the route turns.
                  </p>
                  {levels.map((crossing) => (
                    <button key={crossing.at.join(',')} onClick={() => map?.focusCrossing(crossing)}>
                      View {crossing.kind.toLowerCase()} <ArrowRight size={13} />
                    </button>
                  ))}
                </div>
              )}
              {preset.closed.length > 0 && baseline != null && r.current.distance_m === baseline && (
                <p className="tripStatus">
                  This trip’s shortest distance is unchanged.
                  {!!affected?.length &&
                    ' Access to ' + destinationName + ' changed for ' +
                      affected
                        .map((row) => places.find((o) => o.id === row.origin)?.name)
                        .join(', ') +
                      '.'}
                </p>
              )}
              {r.flood_aware.status === 'FOUND' && !!r.current.evidence.flagged && (
                <p>
                  Flood-aware route avoids {r.current.evidence.flagged} flagged segment(s) on the
                  shortest route.
                </p>
              )}
              </div>
            </details>
          </div>
        )}
      </div>
      {r && data.value && (
        <Analysis
          impact={
            <ImpactPanel
              key={scenario}
              trip={data.value}
              editor={editor}
              active={preset}
              catalog={catalog}
              roads={roads}
              inspect={inspect}
            />
          }
          key={key}
          result={data.value}
          catalog={catalog}
          pick={(id) => {
            pick(id)
            selectMode('all')
          }}
        />
      )}
    </>
  )
}

function Analysis({
  impact,
  result,
  catalog,
  pick,
}: {
  impact: React.ReactNode
  result: Result
  catalog: Catalog
  pick: (id: string) => void
}) {
  const { routes: r, access: a } = result
  const matrix = a.scenario
  const places = [...catalog.origins, ...catalog.hospitals]
  const name = (id: string) => places.find((o) => o.id === id)?.name ?? id
  const area = (id: string) => {
    const r = places.find((o) => o.id === id)?.region
    return r === 'nw' ? 'Q1 · NW' : r === 'ne' ? 'Q2 · NE' : r === 'sw' ? 'Q3 · SW' : r === 'se' ? 'Q4 · SE' : '—'
  }
  const distances = (m: Record<string, number | null>) => m[r.hospital] == null ? 'No route' : metres(m[r.hospital])
  return (
    <div className="routeDetails">
      {impact}
      <div className="routesCard">
        <div className="routesCardHead">
          <h2>
            <MapPin size={18} strokeWidth={2.2} aria-hidden="true" /> Routes to {name(r.hospital)}
          </h2>
          {matrix && (
            <span className="routesCardMeta">
              {matrix.lost_last} lost access · {matrix.newly_isolated} newly isolated
            </span>
          )}
        </div>
        <p>Choose a starting place to show its route to {name(r.hospital)}.
          Baseline and current distances use the same map filters, before and after closures.</p>
        <div className="matrix">
          <table>
            <thead>
              <tr>
                <th>Starting place</th>
                <th>Area</th>
                <th>Baseline</th>
                <th>Current</th>
                <th>Destination access</th>
                <th>Main network</th>
              </tr>
            </thead>
            <tbody>
              {matrix?.rows.map((row) => (
                <tr
                  key={row.origin}
                  className={
                    r.origin === row.origin
                      ? 'picked'
                      : ''
                  }
                >
                  <td>
                    <button
                      onClick={() => {
                        pick(row.origin)
                      }}
                    >
                      {name(row.origin)}
                      <ArrowRight size={13} />
                    </button>
                  </td>
                  <td>{area(row.origin)}</td>
                  <td>{distances(row.baseline_m)}</td>
                  <td>{distances(row.current_m)}</td>
                  <td>
                    {row.lost_last ? (
                      <span className="statusPill statusPillBad">Lost access</span>
                    ) : row.baseline_unreachable ? (
                      <span className="statusPill statusPillNeutral">No baseline path</span>
                    ) : (
                      <span className="statusPill statusPillOk">Retained</span>
                    )}
                  </td>
                  <td>
                    {row.newly_isolated
                      ? 'Newly isolated'
                      : row.current_anchor
                        ? 'Connected'
                        : 'No baseline path'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
