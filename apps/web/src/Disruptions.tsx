import { apiRoot } from './studyRouting'
import { useRef, useState } from 'react'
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
import './disruptions.css'

type Schema = components['schemas']
type Bundle = Schema['Bundle']
type Parent = Schema['Summary']
type Simulation = Schema['Simulation']

function expectedVersions(studyVersion: string): string[] {
  if (studyVersion.startsWith('custom-')) {
    return ['custom-route-boundary-v3', 'custom-boundary-v1']
  }
  if (studyVersion === 'canning-v1') {
    return ['canning-route-boundary-v3', 'canning-boundary-v1']
  }
  return ['nagaon-route-boundary-v3', 'nagaon-boundary-v1']
}

async function request<T>(path: string, body?: string, signal?: AbortSignal): Promise<T> {
  const timeout = AbortSignal.timeout(60000)
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout
  const response = await fetch(apiRoot + '/' + path, {
    signal: combined,
    ...(body === undefined
      ? {}
      : {
          method: 'POST',
          body,
          headers: { 'Content-Type': 'application/json' },
        }),
  })
  const text = await response.text()
  let parsed: unknown = null
  if (text) {
    try {
      parsed = JSON.parse(text)
    } catch {
      parsed = null
    }
  }
  if (!response.ok) {
    const obj = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null
    const rawMsg =
      typeof obj?.message === 'string'
        ? obj.message
        : typeof obj?.detail === 'string'
          ? obj.detail
          : ''
    const msg = rawMsg || 'Unable to load simulations.'
    if (response.status === 404 && /no completed result for this scene/i.test(msg)) {
      throw new Error(
        'This radar scene expired after a server restart. Please re-run it in Radar and try again.',
      )
    }
    throw new Error(msg)
  }
  if (parsed === null) {
    throw new Error('Received an invalid response from the server.')
  }
  return parsed as T
}

function distance(m: number | null) {
  return m == null ? 'No path' : m.toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
}

function change(a: number | null, b: number | null) {
  if (a === b) return '—'
  if (b == null) return 'Lost path'
  if (a == null) return 'New path'
  const delta = b - a
  const rounded = Number(delta.toFixed(1))
  if (rounded === 0) return '0 m'
  return (rounded > 0 ? '+' : '') + delta.toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'
}

function AccessChanges({
  batch,
  item,
  names,
  region,
  regionLabel,
  originRegions,
  busy,
  onOpenMap,
  onShowOnMap,
}: {
  batch: Bundle
  item: Simulation
  names: Record<string, string>
  region: Schema['RegionInfo']['id']
  regionLabel: string
  originRegions: Record<string, string>
  busy: boolean
  onOpenMap: (originId?: string) => void
  onShowOnMap?: () => void
}) {
  const originIds = [...new Set([...Object.keys(batch.baseline), ...Object.keys(item.access)])]
  const rows = originIds
    .filter(
      (originId) => region === 'full' || !originRegions[originId] || originRegions[originId] === region,
    )
    .map((originId) => {
      const base = batch.baseline[originId]
      const curr = item.access[originId]
      return {
        id: originId,
        name: names[originId] ?? curr?.name ?? base?.name ?? originId,
        before: base ? base.distance_m : null,
        now: curr ? curr.distance_m : null,
      }
    })
  const changed = rows.filter((r) => r.before !== r.now)
  const reachable = rows.filter((r) => r.now != null).length
  const lost = changed.filter((r) => r.before != null && r.now == null)
  const gained = changed.filter((r) => r.before == null && r.now != null)
  const shorter = changed.filter((r) => r.before != null && r.now != null && r.now < r.before)
  const added = changed.reduce(
    (total, r) => total + (r.now != null && r.before != null ? r.now - r.before : 0),
    0,
  )
  const totalExtra = Number(added.toFixed(1)) === 0 ? 0 : added
  const first = changed[0]?.id ?? rows[0]?.id
  return (
    <div className="disruptionDetails" aria-live="polite">
      <div className="disruptionHead">
        <h3>
          <Route size={17} aria-hidden="true" />
          Simulated Hospital Access
          {region !== 'full' ? ' · ' + regionLabel : ''}
        </h3>
        <div className="disruptionActions">
          {onShowOnMap && (
            <button type="button" className="mapJumpBtn" onClick={onShowOnMap}>
              <MapPin size={15} /> Show on map
            </button>
          )}
          <button
            type="button"
            className="mapJumpBtn"
            disabled={busy}
            onClick={() => onOpenMap(first)}
          >
            <MapPinned size={15} /> Open map
          </button>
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
            <b>{reachable ? distance(totalExtra) : 'No path'}</b>
          </div>
        </div>
      </div>
      <p className="disruptionSummaryLine">
        <Info size={15} aria-hidden="true" />
        <span>
          {!rows.length
            ? 'No mapped origins in this area.'
            : lost.length
              ? lost.length +
                ' lost access.' +
                (reachable ? ' Extra distance counts reachable routes only.' : '')
              : gained.length || shorter.length
                ? 'Changed routes from ' + changed.map((r) => r.name).join(', ') + '.'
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
              <th>Starting</th>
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
  edit: (originId?: string) => void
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
        batch={batch}
        item={item}
        names={names}
        region={region}
        regionLabel={regionLabel}
        originRegions={originRegions}
        busy={busy}
        onOpenMap={edit}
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
      <button type="button" className="primary" disabled={busy} onClick={() => edit()}>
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
    const seed = Number(data.get('seed'))
    const radius_m = Number(data.get('radius'))
    const limit = Number(data.get('limit'))
    if (!Number.isInteger(radius_m) || radius_m < 1 || radius_m > 500) {
      fail('Radius must be a whole number between 1 and 500 m.')
      return
    }
    if (!Number.isInteger(seed) || seed < 0 || seed > 2147483647) {
      fail('Random seed must be a whole number between 0 and 2147483647.')
      return
    }
    if (!Number.isInteger(limit) || limit < 1 || limit > 20) {
      fail('Maximum scenarios must be a whole number between 1 and 20.')
      return
    }
    const plan: Schema['Generate'] = {
      parent_id: parent.id,
      parent_digest: parent.scenario_digest,
      graph_sha256: parent.graph_sha256,
      seed,
      radius_m,
      limit,
    }
    void run('Generating scenarios…', () =>
      request(root + '/generate?planner=true', JSON.stringify(plan)),
    )
  }

  function exportBatch() {
    if (!batch) return
    const blob = new Blob([JSON.stringify(batch, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = batch.version.split('-')[0] + '-' + batch.checksum.slice(0, 8) + '.json'
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  function replay(f: File) {
    void run('Checking the bundle and replaying…', async () => {
      if (f.size > 8 * 1024 * 1024) throw new Error('Choose a replay JSON file under 8 MB.')
      const raw = await f.text()
      let parsed: unknown
      try {
        parsed = JSON.parse(raw)
      } catch {
        throw new Error('The selected file is not valid JSON.')
      }
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Choose a disruption bundle for this study.')
      }
      const data = parsed as Record<string, unknown>
      if (
        data.study_version !== parent.study_version ||
        typeof data.version !== 'string' ||
        !expectedVersions(parent.study_version).includes(data.version)
      ) {
        throw new Error('Choose a disruption bundle for this study.')
      }
      const params =
        data.parameters && typeof data.parameters === 'object'
          ? (data.parameters as Record<string, unknown>)
          : null
      if (!params || params.parent_id !== parent.id) {
        throw new Error('Select the original starting scenario before replaying this bundle.')
      }
      if (
        params.graph_sha256 !== parent.graph_sha256 ||
        params.parent_digest !== parent.scenario_digest
      ) {
        throw new Error('The road network or starting scenario changed since this bundle was exported.')
      }
      return request('disruptions/replay?scene_id=' + encodeURIComponent(scene), raw)
    })
  }

  function edit(originId?: string) {
    if (!batch || !item) return
    void run('Saving a copy…', async () => {
      const regionTag = region === 'full' ? 'Full' : region.toUpperCase()
      const closedUnits = [...new Set([...batch.pre_existing, ...item.selected])]
      const copy = await request<Parent>(
        'scenarios',
        JSON.stringify({
          study_version: parent.study_version,
          graph_sha256: parent.graph_sha256,
          parent_id: parent.id,
          parent_digest: parent.scenario_digest,
          action: 'snapshot',
          closed_units: closedUnits,
          label:
            'Disruption · ' +
            regionTag +
            ' · ' +
            item.selected.length +
            (item.selected.length === 1 ? ' road' : ' roads'),
        }),
      )
      const query = new URLSearchParams({ scenario: copy.id, scene })
      if (originId) query.set('origin', originId)
      location.hash = 'overview?' + query.toString()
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
            <button type="button" disabled={!!busy} onClick={() => file.current?.click()}>
              <FileJson size={15} /> Replay JSON
            </button>
            {batch && (
              <button type="button" onClick={exportBatch}>
                <Download size={15} /> Export JSON
              </button>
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
                          .filter(([id, a]) => {
                            const base = batch.baseline[id]
                            return (
                              (region === 'full' || !originRegions[id] || originRegions[id] === region) &&
                              (!base || a.distance_m !== base.distance_m)
                            )
                          })
                          .map(([id, a]) => names[id] ?? a.name)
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
