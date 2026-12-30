import { apiRoot } from './studyRouting'
import { useMemo, useRef, useState } from 'react'
import {
  CheckCircle2,
  ChevronDown,
  CircleDot,
  Crosshair,
  Dices,
  Download,
  FileJson,
  GitBranch,
  Hospital,
  Info,
  Layers,
  MapPin,
  MapPinned,
  Route,
  Shuffle,
} from 'lucide-react'
import type { components } from './api'
import { nearestDistance, useRoutingData } from './planner'
import './disruptions.css'

type Schema = components['schemas']
type Bundle = Schema['Bundle']
type Parent = Schema['Summary']
type Simulation = Schema['Simulation']

async function request<T>(path: string, body?: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(apiRoot + '/' + path, {
    signal,
    ...(body === undefined
      ? {}
      : {
          method: 'POST',
          body,
          headers: { 'Content-Type': 'application/json' },
        }),
  })
  if (!response.ok) {
    const msg = (await response.json()).message ?? 'Unable to load simulations.'
    if (response.status === 404 && /no completed result for this scene/i.test(msg)) {
      throw new Error(
        'This radar scene expired after a server restart. Please re-run it in Radar and try again.',
      )
    }
    throw new Error(msg)
  }
  return response.json()
}

function distance(m: number | null) {
  return m == null ? 'No path' : m.toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
}

function change(a: number | null, b: number | null) {
  if (a === b) return '—'
  if (b == null) return 'Lost path'
  if (a == null) return 'New path'
  return '+' + (b - a).toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
}

function liveAccess(id: string, digest: string) {
  return async (signal: AbortSignal) => {
    const query = new URLSearchParams({ planner: 'true', scenario_digest: digest })
    const result = await request<Schema['Access']>(
      'scenarios/' + encodeURIComponent(id) + '/access?' + query,
      undefined,
      signal,
    )
    if (result.version.scenario_digest !== digest || !result.scenario)
      throw new Error('The selected road network changed. Reload this scene.')
    return result.scenario
  }
}

function AccessChanges({
  id,
  digest,
  names,
  scene,
  region,
  regionLabel,
  originRegions,
  batch,
  onShowOnMap,
}: {
  id: string
  digest: string
  names: Record<string, string>
  scene: string
  region: Schema['RegionInfo']['id']
  regionLabel: string
  originRegions: Record<string, string>
  batch?: Bundle
  onShowOnMap?: () => void
}) {
  const state = useRoutingData(
    id + digest,
    useMemo(() => liveAccess(id, digest), [id, digest]),
  )
  if (state.error)
    return (
      <div role="alert">
        {state.error}
        <button onClick={state.retry}>Retry</button>
      </div>
    )
  if (!state.value) return <p role="status">Calculating access…</p>
  const rows = state.value.rows
    .filter((r) => {
      if (batch) return Object.prototype.hasOwnProperty.call(batch.baseline, r.origin)
      return region === 'full' || originRegions[r.origin] === region
    })
    .map((r) => {
      const before = batch ? batch.baseline[r.origin].distance_m : nearestDistance(r.baseline_m)
      const now = nearestDistance(r.current_m)
      return { id: r.origin, name: names[r.origin], before, now }
    })
  const changed = rows.filter((r) => r.before !== r.now)
  const reachable = rows.filter((r) => r.now != null).length
  const lost = changed.filter((r) => r.now == null)
  const added = changed.reduce(
    (total, r) => total + (r.now != null && r.before != null ? r.now - r.before : 0),
    0,
  )
  const first = changed[0]?.id ?? rows[0]?.id
  return (
    <div className="disruptionDetails" aria-live="polite">
      <div className="disruptionHead">
        <h3>
          <Route size={17} aria-hidden="true" />
          {batch ? 'Simulated Hospital Access' : 'Hospital access · Starting scenario'}
          {region !== 'full' ? ' · ' + regionLabel : ''}
        </h3>
        <div className="disruptionActions">
          {onShowOnMap && (
            <button type="button" className="mapJumpBtn" onClick={onShowOnMap}>
              <MapPin size={15} /> Show on map
            </button>
          )}
          <a href={'#overview?scenario=' + id + '&scene=' + scene + '&origin=' + first}>
            <MapPinned size={15} /> Open map
          </a>
        </div>
      </div>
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
              : 'Hospital distances match the baseline.'}
        </span>
      </p>
      <div className="impactScroll">
        <table>
          <thead>
            <tr>
              <th>Place</th>
              <th>{batch ? 'Starting' : 'No closures'}</th>
              <th>Selected</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className={r.before !== r.now ? 'changedAccess' : ''}>
                <td>{r.name}</td>
                <td>{distance(r.before)}</td>
                <td>{distance(r.now)}</td>
                <td>{change(r.before, r.now)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Comparison({
  batch,
  item,
  edit,
  busy,
  names,
  region,
  regionLabel,
  originRegions,
  onShowOnMap,
}: {
  batch: Bundle
  item: Simulation
  edit: () => void
  busy: boolean
  names: Record<string, string>
  region: Schema['RegionInfo']['id']
  regionLabel: string
  originRegions: Record<string, string>
  onShowOnMap?: () => void
}) {
  return (
    <div className="disruptionDetails">
      <AccessChanges
        id={item.scenario_id}
        digest={item.scenario_digest}
        names={names}
        scene={batch.run_id}
        region={region}
        regionLabel={regionLabel}
        originRegions={originRegions}
        batch={batch}
        onShowOnMap={onShowOnMap}
      />
      {item.reopenings.some((r) => r.gain > 0) && (
        <>
          <h3>Hospital connections restored by reopening one road</h3>
          {item.reopenings
            .filter((r) => r.gain > 0)
            .map((r) => (
              <div className="disruptionRoad" key={r.unit}>
                <code>{r.unit}</code>
                <strong>+{r.gain}</strong>
              </div>
            ))}
        </>
      )}
      <button className="primary" disabled={busy} onClick={edit}>
        <GitBranch size={16} /> Edit a new copy
      </button>
    </div>
  )
}

export function Disruptions({
  scene,
  parent,
  names,
  region,
  regionLabel,
  originRegions,
  onSelectRoads,
}: {
  scene: string
  parent: Parent
  names: Record<string, string>
  region: Schema['RegionInfo']['id']
  regionLabel: string
  originRegions: Record<string, string>
  onSelectRoads?: (
    selection: { label: string; segments: string[] } | null,
    scrollToMap?: boolean,
  ) => void
}) {
  const [batch, setBatch] = useState<Bundle>()
  const [active, choose] = useState(0)
  const [busy, wait] = useState('')
  const [error, fail] = useState('')
  const file = useRef<HTMLInputElement>(null)
  const form = useRef<HTMLFormElement>(null)
  const root = 'scenes/' + scene
  const item = batch?.scenarios[active]
  async function run(label: string, task: () => Promise<Bundle | undefined>) {
    if (busy) return
    wait(label)
    fail('')
    try {
      const next = await task()
      if (next) {
        setBatch(next)
        choose(0)
        const first = next.scenarios[0]
        onSelectRoads?.(
          first ? { label: 'Scenario 1', segments: first.added_segments } : null,
        )
      }
    } catch (err) {
      fail(err instanceof Error ? err.message : 'Simulation failed.')
    } finally {
      wait('')
    }
  }

  function generate() {
    const data = new FormData(form.current!)
    const plan: Schema['Generate'] = {
      parent_id: parent.id,
      parent_digest: parent.scenario_digest,
      graph_sha256: parent.graph_sha256,
      seed: Number(data.get('seed')),
      radius_m: Number(data.get('radius')),
      limit: Number(data.get('limit')),
    }
    void run('Generating scenarios…', () =>
      request(root + '/generate?planner=true', JSON.stringify(plan)),
    )
  }

  function replay(f: File) {
    void run('Checking the bundle and replaying…', async () => {
      if (f.size > 8 * 1024 * 1024) throw new Error('Choose a replay JSON file under 8 MB.')
      const raw = await f.text()
      const data = JSON.parse(raw)
      if (data?.version !== 'nagaon-route-boundary-v3' && data?.version !== 'canning-route-boundary-v3' && data?.version !== 'custom-route-boundary-v3')
        throw new Error('Choose a disruption bundle for this study.')
      if (data?.parameters?.parent_id !== parent.id) {
        throw new Error('Select the original starting scenario before replaying this bundle.')
      }
      return request('disruptions/replay?scene_id=' + encodeURIComponent(scene), raw)
    })
  }

  function edit() {
    if (!item) return
    void run('Saving a copy…', async () => {
      const copy = await request<Parent>(
        'scenarios',
        JSON.stringify({
          study_version: parent.study_version,
          graph_sha256: parent.graph_sha256,
          parent_id: item.scenario_id,
          parent_digest: item.scenario_digest,
          action: 'save',
          label: 'Manual copy · ' + item.scenario_id.slice(0, 10),
        }),
      )
      location.hash = 'overview?scenario=' + copy.id + '&scene=' + scene
      return undefined
    })
  }

  return (
    <details className="disruptions">
      <summary>
        <Shuffle size={18} /> Generate Disruption Scenarios
        <ChevronDown size={18} />
      </summary>
      <section>
          <p>
            Test road closures near possible new water
            {region !== 'full' ? (
              <>
                {' '}
                in <b>{regionLabel}</b>
              </>
            ) : null}{' '}
            starting from <b>{parent.label}</b>. Only roads with at least 80% radar coverage inside
            the selected area qualify. Each result changes at least one hospital route belonging to
            that area. The radius also limits the separation of paired roads.
          </p>
          <form
            key={batch?.checksum}
            ref={form}
            onSubmit={(e) => {
              e.preventDefault()
              generate()
            }}
          >
            <label>
              Radius (m)
              <span className="disruptionFieldWrap">
                <CircleDot size={15} aria-hidden="true" />
                <input
                  required
                  type="number"
                  name="radius"
                  min="1"
                  max="500"
                  defaultValue={batch?.parameters.radius_m ?? 500}
                />
              </span>
            </label>
            <label>
              Random seed
              <span className="disruptionFieldWrap">
                <Dices size={15} aria-hidden="true" />
                <input
                  required
                  type="number"
                  name="seed"
                  min="0"
                  max="2147483647"
                  defaultValue={batch?.parameters.seed ?? 42}
                />
              </span>
            </label>
            <label>
              Maximum scenarios
              <span className="disruptionFieldWrap">
                <Layers size={15} aria-hidden="true" />
                <input
                  required
                  type="number"
                  name="limit"
                  min="1"
                  max="20"
                  defaultValue={batch?.parameters.limit ?? 6}
                />
              </span>
            </label>
            <button className="primary" disabled={!!busy}>
              <Shuffle size={16} /> Generate and Save
            </button>
          </form>
          <div className="disruptionHead disruptionFileBar">
            <input
              ref={file}
              hidden
              type="file"
              accept=".json,application/json"
              aria-label="Replay bundle"
              onChange={(e) => {
                const picked = e.target.files?.[0]
                if (picked) replay(picked)
                e.target.value = ''
              }}
            />
            <button disabled={!!busy} onClick={() => file.current?.click()}>
              <FileJson size={15} /> Replay JSON
            </button>
            {batch && (
              <a
                href={apiRoot + '/disruptions/' + batch.checksum}
                download={batch.version.split('-')[0] + '-' + batch.checksum.slice(0, 8) + '.json'}
              >
                <Download size={15} /> Export JSON
              </a>
            )}
          </div>
          {busy && <p role="status">{busy}</p>}
          {error && <p role="alert">{error}</p>}
          {batch && (
            <>
              <p className="batchInfo">
                <CheckCircle2 size={17} aria-hidden="true" />
                <span>
                  {batch.detector} · {batch.parameters.radius_m} m · seed {batch.parameters.seed}
                  {' · '}
                  {batch.candidates.length} eligible roads · {batch.pre_existing.length} inherited
                  closures
                </span>
              </p>
              <details className="reviewPool">
                <summary>{batch.review_crossings.length} crossings held for review</summary>
                <p>
                  These stay outside automatic selection. Inspect crossings manually on the map.
                </p>
                {batch.review_crossings.map((id) => (
                  <code key={id}>{id}</code>
                ))}
              </details>
              {batch.explanation && <p role="status">{batch.explanation}</p>}
              {item && (
                <div className="disruptionCompare">
                  <div className="disruptionListWrap">
                    <div className="disruptionListHead">
                      <Layers size={16} aria-hidden="true" />
                      <span>Scenarios ({batch.scenarios.length})</span>
                    </div>
                    <div className="disruptionList">
                      {batch.scenarios.map((c, i) => {
                        const hitNames = Object.entries(c.access)
                          .filter(([id, a]) => a.distance_m !== batch.baseline[id].distance_m)
                          .map(([, a]) => a.name)
                          .join(', ')
                        return (
                          <button
                            key={c.scenario_id}
                            aria-pressed={i === active}
                            onClick={() => {
                              choose(i)
                              onSelectRoads?.({
                                label: `Scenario ${i + 1}`,
                                segments: c.added_segments,
                              })
                            }}
                          >
                            <div className="scenarioCardTop">
                              <span className="scenarioNum">{i + 1}</span>
                              <b>{c.selected.length === 1 ? 'Single closure' : 'Nearby pair'}</b>
                              <Crosshair size={14} className="scenarioHintIcon" aria-hidden="true" />
                            </div>
                            {c.selected.map((id) => (
                              <code key={id}>{id}</code>
                            ))}
                            {c.added_segments.length !== c.selected.length && (
                              <span className="segmentCount">
                                {c.added_segments.length} road segments on map
                              </span>
                            )}
                            {hitNames && (
                              <span className="scenarioPlaces">
                                <MapPin size={12} aria-hidden="true" />
                                <span>{hitNames}</span>
                              </span>
                            )}
                          </button>
                        )
                      })}
                    </div>
                  </div>
                  <Comparison
                    key={item.scenario_id}
                    names={names}
                    batch={batch}
                    item={item}
                    busy={!!busy}
                    edit={edit}
                    region={region}
                    regionLabel={regionLabel}
                    originRegions={originRegions}
                    onShowOnMap={
                      onSelectRoads
                        ? () =>
                            onSelectRoads(
                              {
                                label: `Scenario ${active + 1}`,
                                segments: item.added_segments,
                              },
                              true,
                            )
                        : undefined
                    }
                  />
                </div>
              )}
            </>
          )}
      </section>
    </details>
  )
}
