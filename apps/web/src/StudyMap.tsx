import { useEffect, useRef, useState, useMemo } from 'react'
import { useEditor, RoadAction, type Editor } from './scenarios'
import {
  ArrowLeft,
  Compass,
  Crosshair,
  Layers,
  Link2,
  LocateFixed,
  MapPin,
  Maximize2,
  Minimize2,
  Network,
  Route,
  Search,
  Share2,
  X,
} from 'lucide-react'
import type { Study } from './App'
import { RoutePlanner } from './RoutePlanner'
import {
  defaultLayers,
  layerNames,
  loadVectors,
  mount,
  title,
  type Entry,
  type Geo,
  type Key,
} from './cartography'
import 'leaflet/dist/leaflet.css'
import './map.css'

const keys: Key[] = [
  'roads',
  'bridges',
  'buildings',
  'neighbourhoods',
  'hospitals',
  'water',
  'land',
  'vegetation',
  'coverage',
  'flood',
]
const date = (d: string) =>
  new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })

function Details({
  entry,
  geo,
  close,
  editor,
  planning,
}: {
  entry: Entry
  geo: Geo
  close: () => void
  editor: Editor
  planning: boolean
}) {
  const f = entry.feature
  const p = f.properties
  const road = entry.key === 'roads' || entry.key === 'bridges'
  return (
    <div className="inspection">
      <button onClick={close}>
        <ArrowLeft />
        {planning ? 'Back to routes' : 'All layers'}
      </button>
      <div className="eyebrow">{layerNames[entry.key]}</div>
      <h2>{title(entry)}</h2>
      {road && <RoadAction editor={editor} entry={entry} />}
      <dl>
        <dt>Feature ID</dt>
        <dd>{f.id}</dd>
        {road && (
          <>
            <dt>OSM way</dt>
            <dd>{p.way}</dd>
            <dt>Road class</dt>
            <dd>{p.highway}</dd>
            <dt>Length</dt>
            <dd>{p.length_m?.toFixed(1)} m</dd>
            <dt>Direction</dt>
            <dd>{p.one_way ? 'One way' : 'Two way'}</dd>
            <dt>Nodes</dt>
            <dd>
              {p.start} {p.one_way ? '→' : '↔'} {p.end}
            </dd>
            <dt>Bridge</dt>
            <dd>{p.bridge ?? 'Untagged'}</dd>
            <dt>Tunnel</dt>
            <dd>{p.tunnel ?? 'Untagged'}</dd>
            <dt>OSM layer</dt>
            <dd>{p.layer ?? 'Untagged'}</dd>
            <dt>Access tag</dt>
            <dd>{p.access ?? 'Untagged'}</dd>
          </>
        )}
        {p.nearest && (
          <>
            <dt>Nearest node</dt>
            <dd>{p.nearest}</dd>
            <dt>Offset</dt>
            <dd>{p.offset_m} m</dd>
            <dt>Road link</dt>
            <dd>{p.eligible ? 'Linked' : 'Excluded'}</dd>
          </>
        )}
        {p.category && (
          <>
            <dt>Type</dt>
            <dd>{p.category}</dd>
          </>
        )}
        {entry.key === 'coverage' && (
          <>
            <dt>Acquired</dt>
            <dd>{date(geo.radar_date)}</dd>
          </>
        )}
      </dl>
      {p.boundary && (
        <p>
          Within {geo.boundary_m} m of the study edge. Connections outside this area may be missing.
        </p>
      )}
      {entry.key === 'hospitals' && (
        <p>
          Mapped hospital point. The entrance is unverified.{' '}
          {f.id === 'n7153255125' && 'Open Radar to check this point in the full Nagaon scenes.'}
        </p>
      )}
      {entry.key === 'anchor' && <p>Fixed reference node on the largest connected component.</p>}
      {entry.key === 'coverage' && (
        <p>This outline shows radar coverage only. Open Radar to inspect water masks.</p>
      )}
      <small>
        {entry.key === 'coverage' ? 'Sen1Floods11' : 'OpenStreetMap · ' + date(geo.snapshot)}
      </small>
    </div>
  )
}

export function StudyMap({ study, geo }: { study: Study; geo: Geo }) {
  const host = useRef<HTMLDivElement>(null)
  const controller = useRef<ReturnType<typeof mount> | null>(null)
  const [items, setItems] = useState<Entry[]>([])
  const [active, setActive] = useState<Key[]>(defaultLayers)
  const [selected, setSelected] = useState<Entry>()
  const [query, setQuery] = useState('')
  const [failed, setFailed] = useState(false)
  const [attempt, retry] = useState(0)
  const [large, expand] = useState(false)
  const hasPlanner = study.id.startsWith('custom-') || ['nagaon-v1', 'canning-v1'].includes(study.id)
  const [planning, plan] = useState(hasPlanner)
  const [trips, setTrips] = useState<{ reachable: number; total: number } | null>(null)
  const editor = useEditor(study.id, geo.graph_sha256, hasPlanner, () => {
    controller.current?.clear()
    plan(true)
  })
  const places = editor.places
  const extraOrigins = useMemo(
    () =>
      (editor.catalog?.origins ?? []).filter(
        (o) => o.lon != null && o.lat != null,
      ),
    [editor.catalog?.origins],
  )
  useEffect(() => {
    if (hasPlanner && !places) return
    const abort = new AbortController()
    setFailed(false)
    loadVectors(study.id, abort.signal)
      .then((entries) => {
        if (abort.signal.aborted || !host.current) return
        const filtered = entries.filter(
          (i) =>
            i.key !== 'anchor' &&
            (!places ||
              !['hospitals', 'neighbourhoods'].includes(i.key) ||
              places.has(i.feature.id)),
        )
        const existing = new Set(filtered.map((i) => i.feature.id))
        for (const o of extraOrigins) {
          if (existing.has(o.id) || o.lon == null || o.lat == null) continue
          filtered.push({
            key: 'neighbourhoods',
            feature: {
              type: 'Feature',
              id: o.id,
              geometry: { type: 'Point', coordinates: [o.lon, o.lat] },
              properties: {
                name: o.name,
                node: o.node,
                nearest: o.node ?? undefined,
                nearest_lon_lat: o.nearest_lon_lat ?? undefined,
                offset_m: o.offset_m ?? undefined,
                eligible: Boolean(o.node),
                boundary: Boolean(o.boundary),
              },
            },
          })
        }
        controller.current = mount(host.current, geo, filtered, setSelected, study.id.startsWith('custom-') ? study.name.split(',')[0] : undefined)
        setItems(filtered)
      })
      .catch(() => {
        if (!abort.signal.aborted) setFailed(true)
      })
    return () => {
      abort.abort()
      controller.current?.destroy()
      controller.current = null
    }
  }, [study.id, study.name, geo, attempt, places, extraOrigins, hasPlanner])
  useEffect(() => {
    controller.current?.display(active)
  }, [active, items])
  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setQuery('')
        expand(false)
        controller.current?.clear()
      }
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [])
  const ready = items.length > 0
  const roads = useMemo(
    () =>
      new Map(
        items.filter((i) => i.key === 'roads' || i.key === 'bridges').map((i) => [i.feature.id, i]),
      ),
    [items],
  )
  const search = query.trim().toLowerCase()
  const results = search
    ? items
        .filter((i) => i.key !== 'vegetation')
        .filter(({ feature: f }) =>
          [f.id, f.properties.name, f.properties.ref].some((s) =>
            s?.toLowerCase().includes(search),
          ),
        )
        .slice(0, 6)
    : []
  const bridges = items.filter((i) => i.key === 'bridges').length
  function toggle(key: Key) {
    controller.current?.clear()
    if (key === 'coverage' && !active.includes(key)) controller.current?.full()
    setActive(active.includes(key) ? active.filter((v) => v !== key) : [...active, key])
  }
  function choose(entry: Entry) {
    if (!active.includes(entry.key)) setActive([...active, entry.key])
    setQuery('')
    controller.current?.inspect(entry, true)
  }
  const km = (study.roads.reduce((total, r) => total + r.length_m, 0) / 1000).toFixed(1)
  return (
    <>
      <div className="kpiRow" aria-label="Network summary">
        <div className="kpiCard">
          <span className="kpiIcon"><Route size={20} strokeWidth={2.1} aria-hidden="true" /></span>
          <div className="kpiText">
            <span>Total Road Network</span>
            <b>{km} km</b>
          </div>
        </div>
        <div className="kpiCard">
          <span className="kpiIcon"><Link2 size={20} strokeWidth={2.1} aria-hidden="true" /></span>
          <div className="kpiText">
            <span>Places Linked</span>
            <b>{places?.size ?? study.origins.length}</b>
          </div>
        </div>
        <div className="kpiCard">
          <span className="kpiIcon"><Network size={20} strokeWidth={2.1} aria-hidden="true" /></span>
          <div className="kpiText">
            <span>Network Components</span>
            <b>{geo.components}</b>
          </div>
        </div>
        <div className="kpiCard">
          <span className="kpiIcon"><Share2 size={20} strokeWidth={2.1} aria-hidden="true" /></span>
          <div className="kpiText">
            <span>Trips Available</span>
            <b>{trips ? `${trips.reachable} / ${trips.total}` : '—'}</b>
          </div>
        </div>
      </div>
      <section
        className={'atlas' + (large ? ' expanded' : '') + (planning ? '' : ' layersOnly')}
        aria-label="Study map"
      >
      <div className="mapMain">
        <div className="tools">
          <div className="searchBox">
            <Search size={17} />
            <input
              aria-label="Find a feature"
              type="search"
              placeholder="Search roads, places or IDs"
              value={query}
              disabled={!ready}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && results[0]) choose(results[0])
              }}
            />
            {search && (
              <div className="results">
                {results.length ? (
                  results.map((entry) => (
                    <button key={entry.key + entry.feature.id} onClick={() => choose(entry)}>
                      <MapPin />
                      {title(entry)}
                      <small>{entry.feature.id}</small>
                    </button>
                  ))
                ) : (
                  <p>No matching features</p>
                )}
              </div>
            )}
          </div>
          <button
            title="Centre on the city"
            aria-label="City centre"
            onClick={() => controller.current?.city()}
          >
            <LocateFixed />
            <span>City</span>
          </button>
          <button
            title="Fit study bounds"
            aria-label="Full study area"
            onClick={() => controller.current?.full()}
          >
            <Crosshair />
            <span>Full area</span>
          </button>
          {hasPlanner && (
            <button
              className="switchPanel"
              aria-label={planning ? 'Map layers' : 'Route planner'}
              onClick={() => {
                controller.current?.clear()
                plan(!planning)
              }}
            >
              {planning ? <Layers /> : <Route />}
              <span>{planning ? 'Layers' : 'Routes'}</span>
            </button>
          )}
          <button aria-label={large ? 'Restore map' : 'Expand map'} onClick={() => expand(!large)}>
            {large ? <Minimize2 /> : <Maximize2 />}
          </button>
        </div>
        <div className="mapFrame">
          <div ref={host} className="mapView" aria-label={study.name + ' road network'} />
          {!ready && (
            <div className="mapLoad">
              {failed || editor.loadError ? (
                <>
                  <span>Could not load map data.</span>
                  <button onClick={() => (editor.loadError ? editor.retry() : retry((n) => n + 1))}>
                    Retry
                  </button>
                </>
              ) : (
                'Loading local map…'
              )}
            </div>
          )}
        </div>
        <div className="mapStats">
          <span>
            <Route /> <b>{km} km</b> of roads
          </span>
          <span>
            <Link2 /> <b>{places?.size ?? study.origins.length}</b> places linked
          </span>
          <span title="Connected components of the road network">
            <Compass /> <b>{geo.components}</b> components
          </span>
        </div>
      </div>
      {hasPlanner && ready && (
        <RoutePlanner
          editor={editor}
          roads={roads}
          visible={planning}
          inspect={(entry) => {
            choose(entry)
            host.current?.scrollIntoView({ block: 'center' })
          }}
          map={controller.current}
          onConnectivity={(next) => {
            setTrips((prev) =>
              prev && prev.reachable === next.reachable && prev.total === next.total ? prev : next,
            )
          }}
        />
      )}
      {(!planning || selected) && (
        <aside>
          {selected ? (
            <Details
              entry={selected}
              geo={geo}
              editor={editor}
              planning={planning}
              close={() => controller.current?.clear()}
            />
          ) : (
            <>
              <div className="row mapHead">
                <h2>
                  <Layers />
                  Map layers
                </h2>
                <button
                  disabled={!ready}
                  onClick={() => {
                    setActive(defaultLayers)
                    controller.current?.city()
                    setQuery('')
                  }}
                >
                  Reset
                </button>
              </div>
              <div className="source">OpenStreetMap · {date(geo.snapshot)}</div>
              {keys.map((key) => {
                const count =
                  key === 'bridges'
                    ? bridges
                    : key === 'roads'
                      ? geo.layers.roads - bridges
                      : key === 'neighbourhoods' || key === 'hospitals' || key === 'vegetation'
                        ? items.filter((i) => i.key === key).length
                        : geo.layers[key]
                return (
                  <div key={key}>
                    {key === 'vegetation' && <div className="source">ESA WorldCover · 2021</div>}
                    {key === 'coverage' && (
                      <div className="source radar">Sen1Floods11 · {date(geo.radar_date)}</div>
                    )}
                    <label className="layerRow">
                      <span className={'sample ' + key} />
                      {layerNames[key]}
                      <small>
                        {key === 'flood'
                          ? 'No road data'
                          : ready
                            ? count.toLocaleString('en-US')
                            : '…'}
                      </small>
                      <input
                        type="checkbox"
                        role="switch"
                        aria-label={layerNames[key]}
                        checked={active.includes(key)}
                        disabled={!ready || !count}
                        onChange={() => toggle(key)}
                      />
                    </label>
                  </div>
                )
              })}
              <p className="mapTip">
                <Compass />
                <span>
                  {active.includes('coverage')
                    ? 'Purple outlines show the original Sen1Floods11 tiles. Open Radar for full scenes.'
                    : 'Select a road, building or place for details.'}
                </span>
              </p>
            </>
          )}
        </aside>
      )}
      {selected && (
        <div className="selectionBar">
          <span>{title(selected)}</span>
          <button aria-label="Close feature" onClick={() => controller.current?.clear()}>
            <X />
          </button>
        </div>
      )}
      </section>
    </>
  )
}
