import { apiRoot } from './studyRouting'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ChartNoAxesColumn,
  ChevronLeft,
  ChevronRight,
  MapPin,
  RotateCcw,
  Undo2,
} from 'lucide-react'
import type { components } from './api'
import { catalogLoader, useRoutingData, type Catalog, type Result } from './planner'
import { title, type Entry } from './cartography'
import './scenarios.css'

type Schema = components['schemas']
type Snapshot = Schema['Summary']
type Mode = Schema['RankRequest']['mode']
type Ranking = Schema['Ranking']
type Action = Exclude<Schema['Edit']['action'], 'snapshot'>
export type Editor = ReturnType<typeof useEditor>

export function useEditor(study: string, graph: string, enabled: boolean, onEdit: () => void) {
  const key = enabled
    ? new URLSearchParams({ study_id: study, graph_sha256: graph }).toString()
    : ''
  const data = useRoutingData(
    key,
    useMemo(() => catalogLoader(key), [key]),
  )
  const [created, setCreated] = useState<Snapshot[]>([])
  const [id, select] = useState(
    () => new URLSearchParams(location.hash.split('?')[1]).get('scenario') || 'open',
  )
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])
  const catalog = useMemo(() => {
    if (!data.value) return
    const previous = data.value.scenarios.filter((s) => !created.some((c) => c.id === s.id))
    return {
      ...data.value,
      scenarios: [
        ...previous.filter((s) => !s.created_at),
        ...created,
        ...previous.filter((s) => s.created_at),
      ],
    }
  }, [created, data.value])
  const active =
    catalog?.scenarios.find((s) => s.id === id && !s.run_id) ??
    catalog?.scenarios.find((s) => s.id === 'open')
  const places = useMemo(
    () =>
      data.value &&
      new Set([...data.value.origins, ...data.value.hospitals].map((place) => place.id)),
    [data.value],
  )
  function choose(next: string) {
    if (pending.current) return
    setError('')
    select(next)
  }
  async function edit(action: Action, unit?: string, label?: string) {
    if (!active || pending.current) return false
    const task = new AbortController()
    pending.current = task
    setSaving(true)
    setError('')
    try {
      const body: Schema['Edit'] = {
        action,
        unit,
        label,
        study_version: study,
        graph_sha256: graph,
        parent_id: active.id,
        parent_digest: active.scenario_digest,
        run_id: active.run_id,
        unknown_policy: active.unknown_policy,
      }
      const response = await fetch(apiRoot + '/scenarios', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.any([task.signal, AbortSignal.timeout(20000)]),
      })
      if (!response.ok) throw new Error((await response.json()).message)
      const record: Snapshot = await response.json()
      if (
        record.parent_id !== active.id ||
        record.graph_sha256 !== graph ||
        record.run_id !== active.run_id
      )
        throw new Error('Snapshot mismatch. Reload the study.')
      if (task.signal.aborted) return false
      setCreated((old) => [record, ...old])
      select(record.id)
      onEdit()
      return true
    } catch (err) {
      if (!task.signal.aborted)
        setError(err instanceof Error ? err.message : 'Could not save this edit.')
      return false
    } finally {
      pending.current = null
      setSaving(false)
    }
  }
  return {
    places,
    active,
    catalog,
    choose,
    edit,
    saving,
    error,
    loadError: data.error,
    retry: data.retry,
  }
}

export function RoadAction({ editor, entry }: { editor: Editor; entry: Entry }) {
  const { active, catalog, saving, edit, error } = editor
  if (!active || !catalog) return null
  const segment = entry.feature.id
  const members = Object.values(catalog.group_members).find((ids) => ids.includes(segment))
  const closed = active.closed.includes(segment)
  return (
    <div className="roadEdit">
      <span>{active.label}</span>
      <button
        disabled={saving}
        className={closed ? 'reopenUnit' : 'closeUnit'}
        onClick={() => void edit(closed ? 'reopen' : 'close', segment)}
      >
        {saving
          ? 'Saving…'
          : (closed ? 'Reopen ' : 'Close ') + (members ? 'bridge group' : 'road segment')}
      </button>
      <small>
        {members
          ? 'Applies to all ' + members.length + ' segments of this crossing.'
          : entry.key === 'bridges'
            ? 'No verified crossing group. Only this segment will change.'
            : 'Applies to every mapped direction of this segment.'}
      </small>
      {error && <div role="alert">{error}</div>}
    </div>
  )
}

export function EditControls({ editor }: { editor: Editor }) {
  const { active, saving, choose, error } = editor
  if (!active) return null
  return (
    <>
      <div className="editTools">
        <button disabled={saving || !active.parent_id} onClick={() => choose(active.parent_id!)}>
          <Undo2 />
          Undo
        </button>
        <button disabled={saving || !active.closed_units.length} onClick={() => choose('open')}>
          <RotateCcw />
          Reset
        </button>
      </div>
      {saving && <div className="editHint" role="status">Saving changes…</div>}
      {error && (
        <div className="saveError" role="alert">
          {error}
        </div>
      )}
    </>
  )
}

async function getRanking(
  root: string,
  mode: Mode,
  digest: string,
  impactQuery: string,
  signal: AbortSignal,
): Promise<Ranking> {
  const timeout = AbortSignal.any([signal, AbortSignal.timeout(90000)])
  const url = root + '/rank'
  const response = await fetch(url + '?' + impactQuery, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }),
    signal: timeout,
  })
  if (!response.ok)
    throw new Error(
      response.status === 409
        ? 'Study version changed. Reload the map.'
        : 'Could not load road rankings.',
    )
  const result: Ranking = await response.json()
  if (result.scenario_digest !== digest || result.mode !== mode ||
      result.destination !== new URLSearchParams(impactQuery).get('destination'))
    throw new Error('Ranking version changed. Reload the map.')
  return result
}

type ListProps = {
  trip: Result
  editor: Editor
  active: Snapshot
  catalog: Catalog
  roads: Map<string, Entry>
  inspect: (entry: Entry) => void
}
export function ImpactPanel(props: ListProps) {
  const { active, editor, catalog, trip } = props
  const { routes, access, impactQuery } = trip
  const names = new Map([...catalog.origins, ...catalog.hospitals].map((p) => [p.id, p.name]))
  const target = routes.hospital
  const rows = access.scenario!.rows
  const reachable = rows.filter((r) => r.current_m[target] != null).length
  const selected = rows.find((r) => r.origin === routes.origin)!
  const before = selected.baseline_m[target]
  const now = selected.current_m[target]
  const change = now == null ? 'No route' : before == null || !active.closed_units.length
    ? 'Connected' : before === now ? 'Unchanged'
      : (now > before ? '+' : '') + (now - before).toFixed(1) + ' m'
  const network = access.connectivity!
  const [mode, setMode] = useState<Mode>(active.closed_units.length ? 'recovery' : 'criticality')
  const recovery = mode === 'recovery'
  const empty = recovery && !active.closed_units.length
  const root = apiRoot + '/scenarios/' + encodeURIComponent(active.id)
  const digest = active.scenario_digest
  const data = useRoutingData(
    empty ? '' : impactQuery + mode,
    useMemo(() => async (signal) => {
      const result = await getRanking(root, mode, digest, impactQuery, signal)
      if (result.reachable !== reachable || result.eligible !== rows.length)
        throw new Error('Road impact has changed. Reload the map.')
      return result
    }, [root, digest, mode, impactQuery, reachable, rows.length]),
  )
  return (
    <div className="impacts">
      <div className="impactHead">
        <h2>
          <ChartNoAxesColumn />
          Road impact
        </h2>
        <div className="impactModes">
          <button
            disabled={editor.saving}
            aria-pressed={recovery}
            onClick={() => setMode('recovery')}
          >
            Reopenings ({active.closed_units.length})
          </button>
          <button
            disabled={editor.saving}
            aria-pressed={!recovery}
            onClick={() => setMode('criticality')}
          >
            Top 5 critical roads
          </button>
        </div>
      </div>
      <div className="connectionSummary" aria-live="polite">
        <div>
          <span>Selected trip</span>
          <strong>{names.get(routes.origin)} → {names.get(target)}</strong>
          <small>{change}{now != null && ' · ' + now.toLocaleString('en-IN', { maximumFractionDigits: 1 }) + ' m'}</small>
        </div>
        <div>
          <span>Access to {names.get(target)}</span>
          <strong>{reachable} of {rows.length} starting places</strong>
          <small>{rows.filter((r) => r.lost_last).length} lost access due to closures</small>
        </div>
        <div>
          <span>Whole road network</span>
          <strong>{network.reachable_pairs} of {network.total_pairs} trips available</strong>
          <small>Each direction counts separately</small>
        </div>
      </div>
      {empty ? (
        <p>
          Click a road on the map to close it, or choose <b>Critical roads</b> to rank every open
          road by potential loss of access to {names.get(target)}.
        </p>
      ) : data.error ? (
        <div role="alert">
          {data.error}
          <button onClick={data.retry}>Retry ranking</button>
        </div>
      ) : !data.value ? (
        <p role="status">Ranking {recovery ? 'closed' : 'open'} roads…</p>
      ) : (
        <RankingList key={digest + mode} {...props} result={data.value} />
      )}
    </div>
  )
}

function RankingList({ catalog, editor, roads, inspect, result, trip }: ListProps & { result: Ranking }) {
  const [page, go] = useState(0)
  const recover = result.mode === 'recovery'
  const networkFallback = !recover && !result.reachable && result.ranked.length > 0
  const size = 5
  function road(unit: string) {
    return roads.get(catalog.group_members[unit]?.[0] ?? unit)
  }
  const filtered = recover ? result.ranked : result.ranked.slice(0, size)
  const names = new Map([...catalog.origins, ...catalog.hospitals].map((o) => [o.id, o.name]))
  const target = trip.routes.hospital
  const origin = trip.routes.origin
  const selectedRoads = new Set(trip.routes.current.segment_ids)
  const last = Math.max(1, Math.ceil(filtered.length / size))
  return (
    <>
      <div className="rankIntro">
        <p>
          <b>{recover ? 'Reopen one closed road' : 'Close one open road'}</b>
          {' · '}
          {networkFallback
            ? `No open route reaches ${names.get(target)}. Showing critical roads across remaining connected places`
            : `Change in access to ${names.get(target)} with the current route filters`}
        </p>
      </div>
      <div className="scoreHeading">
        <span>Road or crossing</span>
        <span>
          {recover
            ? 'Starting places reconnected'
            : networkFallback
              ? 'Connected places losing access'
              : 'Starting places losing access'}
        </span>
        <span>Simulate</span>
      </div>
      {filtered.slice(page * size, page * size + size).map((row) => {
        const entry = road(row.unit)
        const onRoute = (catalog.group_members[row.unit] ?? [row.unit]).some((id) => selectedRoads.has(id))
        const tripChange = networkFallback
          ? ''
          : row.origins.includes(origin)
            ? recover ? 'Restores selected trip' : 'Disconnects selected trip'
            : !recover && onRoute ? 'Selected trip would reroute' : ''
        return (
          <div className="scoreRow" key={row.unit}>
            <button
              className="locateRoad"
              disabled={!entry}
              onClick={() => {
                if (entry) inspect(entry)
              }}
              title="Inspect on map"
            >
              <MapPin />
              <span>
                {catalog.group_members[row.unit]
                  ? 'Bridge group'
                  : entry
                    ? title(entry)
                    : 'Segment'}
                <small>{row.unit}</small>
              </span>
            </button>
            <div className="benefit">
              <b className={row.gain ? 'positive' : ''}>{row.gain}</b>
              <span>
                {row.gain > 0 && (
                  <strong className="mobileBenefit">
                    {recover ? 'Regain access' : 'Lose last access'} ·{' '}
                  </strong>
                )}
                {row.origins.map((o) => names.get(o) ?? o).join(', ') || 'No change in access'}
                {tripChange && <strong className="tripChange">{tripChange}</strong>}
              </span>
            </div>
            <button
              className={recover ? 'reopenUnit' : 'closeUnit'}
              disabled={editor.saving}
              onClick={() => void editor.edit(recover ? 'reopen' : 'close', row.unit)}
            >
              {recover ? 'Reopen' : 'Close'}
            </button>
          </div>
        )
      })}
      {!filtered.length && <p>No open route to this destination to rank.</p>}
      {last > 1 && (
        <div className="rankPages">
          <button aria-label="Previous roads" disabled={!page} onClick={() => go(page - 1)}>
            <ChevronLeft />
          </button>
          {page + 1} / {last}
          <button aria-label="Next roads" disabled={page + 1 === last} onClick={() => go(page + 1)}>
            <ChevronRight />
          </button>
        </div>
      )}
      <p>
        Counts track whether a route exists. A detour can change distance without changing access.
        {!recover && ' Ties favor roads used by more current routes to the destination.'}
      </p>
    </>
  )
}
