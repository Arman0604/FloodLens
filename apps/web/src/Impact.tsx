import { apiRoot, sceneArtifact } from './studyRouting'
import {
  fetchJsonWithRetry,
  loadCachedCatalog,
  loadCachedInventory,
  loadCachedLayer,
  loadCachedSceneJson,
  peekCachedCatalog,
  peekCachedInventory,
  peekCachedSceneJson,
  preloadImage,
} from './layerCache'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import L from 'leaflet'
import {
  ArrowRight,
  Car,
  Construction,
  Crosshair,
  GitFork,
  Hospital,
  Info,
  Layers,
  MapPinned,
  RefreshCw,
  Route,
  ShieldCheck,
  Shuffle,
  Signpost,
} from 'lucide-react'
import { eventInventory, resolveActiveScene, setActiveScene } from './activeScene'
import type { components } from './api'
import type { Study } from './App'
import { useRoutingData } from './planner'
import { Disruptions } from './Disruptions'
import { ManualScenario } from './ManualScenario'
import './impact.css'

type Schema = components['schemas']
type Impact = Schema['Impact']
type Proposal = Schema['Proposal']
type Road = Schema['RoadExposure']
type Scene = Schema['Scene']
type Parent = Schema['Summary']
type Endpoint = Schema['Endpoint']
type Threshold = Schema['Decision']['exposure_pct']
type Category = Exclude<Road['state'], 'outside'> | ''
type DisruptionSelection = {
  scope: string
  label: string
  segments: string[]
  seq: number
}

const matchesFilter = (road: Road, active: Category, minCoverage: number) =>
  active !== '' &&
  road.state !== 'outside' &&
  (road.state === active || (active === 'unknown' && road.coverage + 1e-12 < minCoverage))

const shortRegion: Record<Schema['RegionInfo']['id'], string> = {
  full: 'Whole',
  nw: 'Q1 · NW',
  ne: 'Q2 · NE',
  sw: 'Q3 · SW',
  se: 'Q4 · SE',
}

async function api<T>(path: string, signal: AbortSignal, body?: string): Promise<T> {
  try {
    return await fetchJsonWithRetry<T>(
      apiRoot + '/' + path,
      body ? { method: 'POST', body, headers: { 'Content-Type': 'application/json' } } : {},
      { signal, retries: 2, timeoutMs: 90000 },
    )
  } catch (err) {
    if (err instanceof TypeError) {
      throw new Error('Connection interrupted while loading impact data. Please retry.', {
        cause: err,
      })
    }
    throw err
  }
}

function useData<T>(path: string, body?: string) {
  const cacheable =
    body === undefined &&
    /^scenes\/[^/]+(\/impact\?exposure_pct=(20|40))?$/.test(path)
  const state = useRoutingData(
    path && path + (body ?? ''),
    useCallback(
      (signal: AbortSignal) =>
        cacheable ? loadCachedSceneJson<T>(path, signal) : api<T>(path, signal, body),
      [path, body, cacheable],
    ),
  )
  const warm = cacheable && path ? peekCachedSceneJson<T>(path) : undefined
  return state.value !== undefined || state.error ? state : { ...state, value: warm }
}

const percent = (x: number | null) => (x == null ? 'Unknown' : (100 * x).toFixed(1) + '%')
const titles: Record<Road['state'], string> = {
  flagged: 'Flagged',
  review: 'Review crossing',
  unknown: 'Unknown',
  unflagged: 'Unflagged',
  outside: 'Outside area',
}
const colors: Record<Road['state'], string> = {
  flagged: '#bd3813',
  review: '#8e268d',
  unknown: '#756798',
  unflagged: '#61728a',
  outside: '#c6d1df',
}
const scenePath = (s: Scene) => 'scenes/' + s.job.id

function ExposureMap({
  study,
  data,
  places,
  filter,
  selected,
  select,
  closed,
  changes,
  disruption,
  onClearDisruption,
}: {
  study: Study
  data: Impact
  places: { origins: Endpoint[]; hospitals: Endpoint[] }
  filter: Category
  selected: string
  select: (s: string) => void
  closed: Set<string>
  changes: Set<string>
  disruption: DisruptionSelection | null
  onClearDisruption: () => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const map = useRef<L.Map | null>(null)
  const lines = useRef(new Map<string, L.Polyline>())
  const roadsDataRef = useRef(data.roads)
  const originsLayer = useRef<L.LayerGroup | null>(null)
  const hospitalsLayer = useRef<L.LayerGroup | null>(null)
  const regionRectRef = useRef<L.Rectangle | null>(null)
  const disruptionLayer = useRef<L.LayerGroup | null>(null)
  const disruptionRenderer = useRef<L.SVG | null>(null)
  const onSelectRef = useRef(select)
  const waterRef = useRef(true)
  const lastFitKey = useRef('')
  const lastFittedSeq = useRef(0)
  const [overlayError, setOverlayError] = useState('')
  const [overlayRetry, setOverlayRetry] = useState(0)
  const [layerError, setLayerError] = useState('')
  const [layerRetry, setLayerRetry] = useState(0)
  const [water, showWater] = useState(true)
  const image = useRef<L.ImageOverlay | null>(null)
  const [loaded, setLoaded] = useState(0)
  const disruptionSet = useMemo(
    () => new Set(disruption?.segments ?? []),
    [disruption],
  )
  useEffect(() => {
    onSelectRef.current = select
  }, [select])
  useEffect(() => {
    roadsDataRef.current = data.roads
  }, [data.roads])
  useEffect(() => {
    waterRef.current = water
  }, [water])
  const frame = useMemo(() => {
    const [x, y, e, n] = study.geography!.bounds
    return L.latLngBounds([y, x], [n, e])
  }, [study])
  const regionFrame = useMemo(() => {
    if (data.region === 'full' || !data.region_bounds) return null
    const [x, y, e, n] = data.region_bounds
    return L.latLngBounds([y, x], [n, e])
  }, [data.region, data.region_bounds])
  useEffect(() => {
    const m = L.map(host.current!, { preferCanvas: true, zoomSnap: 0.25, maxZoom: 19, minZoom: 10 })
    map.current = m
    const pane = m.createPane('disruptionPane')
    pane.style.zIndex = '420'
    disruptionRenderer.current = L.svg({ pane: 'disruptionPane' })
    originsLayer.current = L.layerGroup().addTo(m)
    hospitalsLayer.current = L.layerGroup().addTo(m)
    disruptionLayer.current = L.layerGroup().addTo(m)
    m.fitBounds(frame, { padding: [12, 12] })
    L.control.scale({ imperial: false }).addTo(m)
    m.attributionControl
      .setPrefix(false)
      .addAttribution('© OpenStreetMap contributors · Copernicus')
    const observer = new ResizeObserver(() => m.invalidateSize())
    observer.observe(host.current!)
    return () => {
      observer.disconnect()
      m.remove()
      map.current = null
      lines.current = new Map()
      originsLayer.current = null
      hospitalsLayer.current = null
      regionRectRef.current = null
      disruptionLayer.current = null
      disruptionRenderer.current = null
      image.current = null
      lastFitKey.current = ''
    }
  }, [frame, study.id])
  useEffect(() => {
    const m = map.current
    if (!m) return
    const ctrl = new AbortController()
    setLayerError('')
    const paths = new Map<string, L.Polyline>()
    Promise.all([
      loadCachedLayer(study.id, 'roads', ctrl.signal),
      loadCachedLayer(study.id, 'hospitals', ctrl.signal),
    ])
      .then(([roads, hospitals]) => {
        if (ctrl.signal.aborted || map.current !== m) return
        for (const old of lines.current.values()) old.remove()
        const roadGroup = L.geoJSON(roads, {
          onEachFeature: (f, road) => {
            const id = String(f.id)
            if (!(road instanceof L.Polyline) || !roadsDataRef.current[id]) return
            paths.set(id, road)
            road.on('click', () => {
              if (roadsDataRef.current[id]?.state !== 'outside') onSelectRef.current(id)
            })
          },
        }).addTo(m)
        roadGroup.bringToBack()
        lines.current = paths
        hospitalsLayer.current?.clearLayers()
        if (hospitalsLayer.current) {
          L.geoJSON(hospitals, {
            pointToLayer: (f, point) =>
              L.circleMarker(point, {
                radius: 7,
                fillColor: '#005444',
                fillOpacity: 1,
                color: 'white',
                weight: 2,
              }).bindTooltip(String(f.properties.name), { permanent: true, direction: 'top' }),
          }).addTo(hospitalsLayer.current)
        }
        setLoaded((n) => n + 1)
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setLayerError('Could not load map layers.')
      })
    return () => ctrl.abort()
  }, [study.id, layerRetry])
  useEffect(() => {
    const group = originsLayer.current
    if (!group) return
    group.clearLayers()
    for (const o of places.origins) {
      if (o.lon == null || o.lat == null) continue
      const inArea = data.region === 'full' || o.region === data.region
      L.circleMarker([o.lat, o.lon], {
        radius: inArea ? 5.5 : 4,
        fillColor: inArea ? '#1d4ed8' : '#94a3b8',
        fillOpacity: inArea ? 0.95 : 0.45,
        color: 'white',
        weight: 1.5,
      })
        .bindTooltip(
          `${o.name}${o.region ? ' · ' + shortRegion[o.region] : ''}`,
          { direction: 'top' },
        )
        .addTo(group)
    }
  }, [places, data.region, loaded])
  useEffect(() => {
    const m = map.current
    if (!m) return
    regionRectRef.current?.remove()
    regionRectRef.current = null
    if (regionFrame) {
      regionRectRef.current = L.rectangle(regionFrame, {
        interactive: false,
        color: '#075af1',
        weight: 2.2,
        dashArray: '6 4',
        fill: false,
      }).addTo(m)
    }
    const fitKey = study.id + '|' + data.region
    if (lastFitKey.current !== fitKey) {
      lastFitKey.current = fitKey
      m.fitBounds(regionFrame ?? frame, { padding: [12, 12] })
    }
  }, [regionFrame, frame, study.id, data.region])
  useEffect(() => {
    const m = map.current
    if (!m) return
    const ctrl = new AbortController()
    setOverlayError('')
    image.current?.remove()
    image.current = null
    preloadImage(sceneArtifact(data.scene_id, 'preview.png'), ctrl.signal, 2)
      .then((resolvedUrl) => {
        if (ctrl.signal.aborted || map.current !== m) return
        const overlay = L.imageOverlay(resolvedUrl, frame, {
          opacity: waterRef.current ? 0.78 : 0,
          className: 'waterPreview',
        }).addTo(m)
        overlay.bringToBack()
        image.current = overlay
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setOverlayError('Could not load the water overlay.')
      })
    return () => ctrl.abort()
  }, [data.scene_id, frame, overlayRetry])
  useEffect(() => {
    image.current?.setOpacity(water ? 0.78 : 0)
  }, [water, loaded])
  useEffect(() => {
    const highlighted: L.Polyline[] = []
    for (const [id, line] of lines.current) {
      const road = data.roads[id]
      const state = road.state
      const isClosed = closed.has(id)
      const isDisruption = disruptionSet.has(id)
      const activeMatch = matchesFilter(road, filter, data.min_coverage)
      if (isClosed) {
        line.setStyle({
          color: '#182536',
          weight: 3.6,
          opacity: 1,
          dashArray: changes.has(id) ? '4 4' : '',
        })
        highlighted.push(line)
      } else if (isDisruption) {
        line.setStyle({
          color: colors.flagged,
          weight: 5,
          opacity: 1,
          dashArray: '',
        })
        highlighted.push(line)
      } else if (activeMatch) {
        line.setStyle({
          color: filter === 'unflagged' ? '#334155' : colors[filter as Exclude<Category, ''>],
          weight: filter === 'unflagged' ? 2.4 : 3.6,
          opacity: 0.96,
          dashArray: filter === 'unknown' || changes.has(id) ? '4 4' : '',
        })
        highlighted.push(line)
      } else {
        line.setStyle({
          color: state === 'outside' ? '#c6d1df' : '#8b9bb0',
          weight: state === 'outside' ? 0.9 : 1.05,
          opacity: state === 'outside' ? 0.3 : 0.38,
          dashArray: changes.has(id) ? '4 4' : '',
        })
      }
    }
    for (const line of highlighted) line.bringToFront()
    const focus = lines.current.get(selected)
    if (focus)
      focus.setStyle({ weight: 6, color: '#075af1', opacity: 1, dashArray: '' }).bringToFront()
    const overlay = disruptionLayer.current
    const renderer = disruptionRenderer.current
    if (overlay && renderer) {
      overlay.clearLayers()
      if (disruption) {
        for (const id of disruption.segments) {
          const line = lines.current.get(id)
          if (!line) continue
          const coords = line.getLatLngs() as L.LatLng[] | L.LatLng[][]
          const isInspected = id === selected
          const stroke = isInspected ? '#075af1' : colors.flagged
          L.polyline(coords, {
            pane: 'disruptionPane',
            renderer,
            color: '#ffffff',
            weight: 10,
            opacity: 0.95,
            lineCap: 'round',
            lineJoin: 'round',
            interactive: false,
          }).addTo(overlay)
          L.polyline(coords, {
            pane: 'disruptionPane',
            renderer,
            color: stroke,
            weight: 5.5,
            opacity: 1,
            lineCap: 'round',
            lineJoin: 'round',
            interactive: false,
          }).addTo(overlay)
          L.circleMarker(line.getCenter(), {
            pane: 'disruptionPane',
            renderer,
            radius: 6.5,
            fillColor: stroke,
            fillOpacity: 1,
            color: '#ffffff',
            weight: 2,
          })
            .bindTooltip(
              `${disruption.label} · ${isInspected ? 'Selected' : 'Flagged'} · ${id}`,
              { direction: 'top' },
            )
            .on('click', () => onSelectRef.current(id))
            .addTo(overlay)
        }
      }
    }
  }, [data, filter, selected, closed, changes, disruption, disruptionSet, loaded])
  useEffect(() => {
    const focus = lines.current.get(selected)
    if (focus) map.current?.fitBounds(focus.getBounds(), { padding: [40, 40], maxZoom: 17 })
  }, [selected, loaded])
  useEffect(() => {
    if (!loaded || !disruption || !disruption.segments.length) {
      if (!disruption) lastFittedSeq.current = 0
      return
    }
    if (disruption.seq === lastFittedSeq.current) return
    const group = L.featureGroup(
      disruption.segments
        .map((id) => lines.current.get(id))
        .filter((line): line is L.Polyline => !!line),
    )
    const bounds = group.getBounds()
    if (bounds.isValid()) {
      lastFittedSeq.current = disruption.seq
      map.current?.fitBounds(bounds, { padding: [64, 64], maxZoom: 16 })
    }
  }, [disruption, loaded])
  return (
    <div className="impactMapBox" id="road-evidence-map">
      <div className="row">
        <h2>
          <MapPinned />
          Road Evidence
        </h2>
        <label>
          <input type="checkbox" checked={water} onChange={(e) => showWater(e.target.checked)} />
          Water
        </label>
        {regionFrame && (
          <button
            onClick={() => {
              select('')
              map.current?.fitBounds(regionFrame, { padding: [12, 12] })
            }}
          >
            Focus area
          </button>
        )}
        <button
          onClick={() => {
            select('')
            map.current?.fitBounds(frame, { padding: [12, 12] })
          }}
        >
          <Crosshair />
          {regionFrame ? 'Full map' : 'Fit area'}
        </button>
      </div>
      <div className="impactMap" ref={host} aria-label="Road exposure map" />
      {(overlayError || layerError) && (
        <p role="alert">
          {overlayError || layerError}{' '}
          <button
            type="button"
            onClick={() => {
              if (overlayError) setOverlayRetry((n) => n + 1)
              if (layerError) setLayerRetry((n) => n + 1)
            }}
          >
            Retry
          </button>
        </p>
      )}
      <div className="impactKey">
        {filter ? (
          <span>
            <i style={{ background: filter === 'unflagged' ? '#334155' : colors[filter] }} />
            {titles[filter]}
          </span>
        ) : !disruptionSet.size ? (
          <span>Select a category in Show roads to highlight roads</span>
        ) : null}
        {disruption && !!disruptionSet.size && (
          <span className="disruptionKey">
            <i className="disruptionKeySwatch" />
            {disruption.label} · Flagged ({disruption.segments.length}{' '}
            {disruption.segments.length === 1 ? 'road' : 'roads'})
            <button type="button" onClick={onClearDisruption}>
              Clear
            </button>
          </span>
        )}
        {!!closed.size && (
          <span>
            <i style={{ background: '#182536' }} />
            Already closed
          </span>
        )}
        <span>
          <i style={{ background: '#075af1' }} />
          Selected
        </span>
      </div>
      {water && (
        <div className="impactKey waterKey">
          <span>
            <i style={{ background: '#00a1a4' }} />
            Possible new water
          </span>
          <span>
            <i style={{ background: '#145ba5' }} />
            Prior water
          </span>
          <span>
            <i style={{ background: '#bed1b4' }} />
            Other assessed
          </span>
          <span>
            <i style={{ background: '#958aad' }} />
            No reference
          </span>
          <span>
            <i style={{ background: '#ffaf2e' }} />
            Water, change unknown
          </span>
          <span>
            <i style={{ background: '#edf2f6' }} />
            No radar
          </span>
        </div>
      )}
    </div>
  )
}

function Review({
  data,
  study,
  places,
  parent,
  pct,
  selected,
  select,
  disruption,
  onClearDisruption,
}: {
  data: Impact
  study: Study
  places: { origins: Endpoint[]; hospitals: Endpoint[] }
  parent: Parent
  pct: Threshold
  selected: string
  select: (id: string) => void
  disruption: DisruptionSelection | null
  onClearDisruption: () => void
}) {
  const [filterState, setFilterState] = useState<{ scope: string; value: Category }>({
    scope: '',
    value: '',
  })
  const [changesState, setChangesState] = useState<{ scope: string; set: Set<string> }>({
    scope: '',
    set: new Set<string>(),
  })
  const filterScope = data.scene_id
  const changeScope = data.scene_id + '|' + parent.id + '|' + pct
  const filter: Category = filterState.scope === filterScope ? filterState.value : ''
  const changes = useMemo(
    () => (changesState.scope === changeScope ? changesState.set : new Set<string>()),
    [changesState, changeScope],
  )
  const filterBy = (next: Category) => setFilterState({ scope: filterScope, value: next })
  const closed = useMemo(() => new Set(parent.closed), [parent])
  const inRegionIds = useMemo(
    () => Object.keys(data.roads).filter((s) => data.roads[s].state !== 'outside'),
    [data],
  )
  const list = useMemo(
    () =>
      (filter
        ? inRegionIds.filter((s) => matchesFilter(data.roads[s], filter, data.min_coverage))
        : inRegionIds
      ).sort((a, b) => data.roads[b].exposed_m - data.roads[a].exposed_m),
    [data, filter, inRegionIds],
  )
  const item = data.roads[selected]
  const body: Schema['Decision'] = {
    parent_id: parent.id,
    parent_digest: parent.scenario_digest,
    exposure_pct: pct,
    measurement_id: data.measurement_id,
    omit: [...changes].filter((s) => data.roads[s].state === 'flagged'),
    reviewed: [...changes].filter((s) => data.roads[s].state === 'review'),
  }
  const path = 'scenes/' + data.scene_id + '/impact/'
  const preview = useData<Proposal>(path + 'preview', JSON.stringify(body))
  const proposal = preview.value
  function toggle() {
    const next = new Set(changes)
    if (next.has(selected)) next.delete(selected)
    else next.add(selected)
    setChangesState({ scope: changeScope, set: next })
  }
  const network = proposal?.network
  const changed = data.threshold_changes
  const idx = list.indexOf(selected)
  return (
    <>
      <div className="impactStats" aria-live="polite">
        <div className="impactStatCard impactStatFlagged">
          <span className="impactStatIcon"><Route size={19} aria-hidden="true" /></span>
          <div><span>Flagged at {pct}%</span><b>{data.flagged_segments} segments</b></div>
        </div>
        <div className="impactStatCard">
          <span className="impactStatIcon"><Layers size={19} aria-hidden="true" /></span>
          <div><span>Flagged length</span><b>{data.flagged_km.toFixed(2)} km</b></div>
        </div>
        <div className="impactStatCard impactStatClosures">
          <span className="impactStatIcon"><Construction size={19} aria-hidden="true" /></span>
          <div><span>New closures</span><b>{proposal?.additions.length ?? '…'}</b></div>
        </div>
        <div className="impactStatCard">
          <span className="impactStatIcon"><Shuffle size={19} aria-hidden="true" /></span>
          <div><span>Crossings to review</span><b>{data.review_segments}</b></div>
        </div>
        {places.hospitals.length > 0 && <>
        <div className="impactStatCard">
          <span className="impactStatIcon"><Car size={19} aria-hidden="true" /></span>
          <div><span>Longer hospital trips</span><b>{network?.longer ?? '…'}</b></div>
        </div>
        <div className="impactStatCard">
          <span className="impactStatIcon"><Hospital size={19} aria-hidden="true" /></span>
          <div><span>Lost hospital access</span><b>{network?.disconnected ?? '…'}</b></div>
        </div>
        </>}
      </div>
      <div className="impactExplanation">
        <p>
          <Info size={15} aria-hidden="true" />
          <span>{changed.length} segments meet 20% exposure but fall below 40%.</span>
          {changed.length > 0 && (
            <button onClick={() => {
              const st = data.roads[changed[0]].state
              filterBy(st === 'outside' ? '' : st)
              select(changed[0])
            }}>
              Inspect an example <ArrowRight size={14} aria-hidden="true" />
            </button>
          )}
        </p>
        <p>
          <GitFork size={15} aria-hidden="true" />
          <span>
            {!places.hospitals.length ? "No hospital found on the mapped road network. Road exposure and manual closures are still available." : network
              ? `Hospital changes count the ${network.reachable_before.toLocaleString('en-IN')} road nodes${data.region !== 'full' ? ' inside ' + data.region_label : ''} with an initial route to the hospital. Uncertain roads stay open in this preview unless explicitly closed.`
              : (preview.error ?? 'Calculating hospital access…')}
          </span>
        </p>
      </div>
      <div className="impactGrid">
        <ExposureMap
          data={data}
          study={study}
          places={places}
          filter={filter}
          select={select}
          selected={selected}
          closed={closed}
          changes={changes}
          disruption={disruption}
          onClearDisruption={onClearDisruption}
        />
        <div className="inspectRoad">
          <h2>
            <MapPinned size={18} aria-hidden="true" />
            Inspect a Segment
          </h2>
          <p>Choose a road category to mark it on the map, or click any road in this area.</p>
          <label>
            Show roads
            <span className="inspectSelectWrap">
              <Layers size={15} aria-hidden="true" />
              <select
                value={filter}
                onChange={(e) => {
                  filterBy(e.target.value as Category)
                  select('')
                }}
              >
                <option value="">Choose a category</option>
                {Object.entries(titles)
                  .filter(([k]) => k !== 'outside')
                  .map(([k, title]) => (
                    <option key={k} value={k}>
                      {title} ·{' '}
                      {k === 'unknown'
                        ? data.unknown_segments
                        : inRegionIds.filter((s) => data.roads[s].state === k).length}
                    </option>
                  ))}
              </select>
            </span>
          </label>
          <label>
            Physical segment
            <span className="inspectSelectWrap">
              <Route size={15} aria-hidden="true" />
              <select value={selected} onChange={(e) => select(e.target.value)}>
                <option value="">Choose a segment</option>
                {selected && idx === -1 && <option value={selected}>{selected}</option>}
                {list.map((s) => (
                  <option key={s} value={s}>
                    {changes.has(s) ? '✓ ' : ''}
                    {data.roads[s].exposed_m.toFixed(1)} m · {s}
                  </option>
                ))}
              </select>
            </span>
          </label>
          {item ? (
            <>
              <b style={{ color: colors[item.state] }}>
                {titles[item.state]} {item.crossing && '· ' + item.crossing}
              </b>
              <small>{selected}</small>
              {item.state === 'outside' ? (
                <p>Outside {data.region_label}. Not analysed by this radar run.</p>
              ) : (
                <>
                  {item.state === 'review' && item.coverage < data.min_coverage && (
                    <p>Coverage is below the minimum. The crossing status is unknown.</p>
                  )}
                  <dl>
                    <dt>Total length</dt>
                    <dd>{item.total_m.toFixed(2)} m</dd>
                    <dt>Assessed</dt>
                    <dd>
                      {item.assessed_m.toFixed(2)} m · {percent(item.coverage)}
                    </dd>
                    <dt>Exposed</dt>
                    <dd>
                      {item.exposed_m.toFixed(2)} m · {percent(item.exposure)}
                    </dd>
                  </dl>
                  {closed.has(selected) ? (
                    <p>Already closed in the parent. This closure is preserved.</p>
                  ) : (
                    (item.state === 'flagged' || item.state === 'review') && (
                      <label className="override">
                        <input
                          type="checkbox"
                          checked={changes.has(selected)}
                          onChange={toggle}
                        />
                        {item.state === 'review'
                          ? 'I reviewed this crossing. Add to closures.'
                          : 'Leave this candidate open'}
                      </label>
                    )
                  )}
                </>
              )}
            </>
          ) : (
            <p className="inspectSummaryBox">
              <Info size={16} aria-hidden="true" />
              <span>
                {data.flagged_segments.toLocaleString()} flagged ·{' '}
                {data.unknown_segments.toLocaleString()} unknown segments · {data.review_segments}{' '}
                crossings to review
                {data.region !== 'full' && ` inside ${data.region_label}`}. Choose a category to
                mark it on the map, or pick any road above.
              </span>
            </p>
          )}
        </div>
      </div>
    </>
  )
}

function SceneImpact({
  study,
  scene,
  parents,
  places,
  names,
  groupMembers,
  onMissingScene,
}: {
  study: Study
  scene: Scene
  parents: Parent[]
  places: { origins: Endpoint[]; hospitals: Endpoint[] }
  names: Record<string, string>
  groupMembers: Record<string, readonly string[]>
  onMissingScene: (missing: Scene) => boolean
}) {
  const [pct, setPct] = useState<Threshold>(20)
  const [parentId, pick] = useState('open')
  const [selectedState, setSelectedState] = useState({ scope: '', id: '' })
  const [disruptionState, setDisruptionState] = useState<DisruptionSelection | null>(null)
  const parent = parents.find((p) => p.id === parentId) ?? parents[0]
  const root = scenePath(scene)
  const path = root + '/impact?exposure_pct=' + pct
  const evidence = useData<Impact>(path)
  const report = useData<Schema['Report']>(root)
  const data = evidence.value
  useEffect(() => {
    if (evidence.error && /no completed result for this scene/i.test(evidence.error)) {
      onMissingScene(scene)
    }
  }, [evidence.error, onMissingScene, scene])
  const disruptionScope = data ? data.scene_id + '|' + parentId : ''
  const selectScope = disruptionScope ? disruptionScope + '|' + pct : ''
  const selected = selectedState.scope === selectScope ? selectedState.id : ''
  const activeDisruption =
    disruptionState?.scope === disruptionScope ? disruptionState : null
  const selectRoad = useCallback(
    (id: string) => setSelectedState({ scope: selectScope, id }),
    [selectScope],
  )
  const selectDisruption = useCallback(
    (selection: { label: string; segments: string[] } | null, scrollToMap = false) => {
      if (!selection) {
        setDisruptionState(null)
        return
      }
      setSelectedState({ scope: selectScope, id: '' })
      setDisruptionState((prev) => ({
        scope: disruptionScope,
        label: selection.label,
        segments: selection.segments,
        seq: (prev?.seq ?? 0) + 1,
      }))
      if (scrollToMap) {
        document.getElementById('road-evidence-map')?.scrollIntoView({
          behavior: 'smooth',
          block: 'center',
        })
      }
    },
    [disruptionScope, selectScope],
  )
  return (
    <>
      <div className="impactControls">
        <div className="impactControlItem">
          <span className="impactControlIcon"><Signpost size={19} aria-hidden="true" /></span>
          <label>
            Starting scenario
            <select value={parentId} onChange={(e) => pick(e.target.value)}>
              {parents
                .filter((p) => !p.region)
                .map((p) => (
                  <option value={p.id} key={p.id}>
                    {p.label}
                  </option>
                ))}
              {(['nw', 'ne', 'sw', 'se'] as const).map((id) => {
                const items = parents.filter((p) => p.region === id)
                if (!items.length) return null
                return (
                  <optgroup key={id} label={regionText[id]}>
                    {items.map((p) => (
                      <option value={p.id} key={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </optgroup>
                )
              })}
            </select>
          </label>
        </div>
        <div className="impactControlItem">
          <span className="impactControlIcon"><ShieldCheck size={19} aria-hidden="true" /></span>
          <label>
            Minimum exposure
            <select value={pct} onChange={(e) => setPct(Number(e.target.value) as Threshold)}>
              <option value={20}>20% · Default</option>
              <option value={40}>40% · Comparison</option>
            </select>
          </label>
        </div>
        <div className="impactControlItem impactCoverageMeta">
          <span className="impactControlIcon"><Layers size={19} aria-hidden="true" /></span>
          <div>
            Minimum coverage <b>80%</b>
            <br />
            {report.value
              ? `${report.value.region_label} · ${report.value.model_id}`
              : `${regionText[scene.header.region]} · ${scene.header.predictor}`}
            {report.value ? (
              <>
                <br />
                Radar coverage {percent(report.value.radar_cells / report.value.study_cells)}
              </>
            ) : report.error ? (
              <>
                <br />
                {report.error}
              </>
            ) : null}
          </div>
        </div>
      </div>
      {data ? (
        <>
          <Review
            data={data}
            study={study}
            places={places}
            parent={parent}
            pct={pct}
            selected={selected}
            select={selectRoad}
            disruption={activeDisruption}
            onClearDisruption={() => selectDisruption(null)}
          />
          {places.hospitals.length > 0 && <Disruptions
            key={data.scene_id + parentId}
            scene={data.scene_id}
            parent={parent}
            names={names}
            region={data.region}
            regionLabel={data.region_label}
            originRegions={Object.fromEntries(
              places.origins.map((o) => [o.id, o.region ?? 'full']),
            )}
            onSelectRoads={selectDisruption}
          />}
          <ManualScenario
            key={'manual:' + data.scene_id + '|' + parentId}
            scene={data.scene_id}
            parent={parent}
            data={data}
            hasHospital={places.hospitals.length > 0}
            names={names}
            originRegions={Object.fromEntries(
              places.origins.map((o) => [o.id, o.region ?? 'full']),
            )}
            groupMembers={groupMembers}
            inspectedRoad={selected}
            onSelectRoads={selectDisruption}
          />
        </>
      ) : (
        <p role="status">
          {evidence.error ?? 'Measuring road exposure…'}
          {evidence.error && (
            <>
              {' '}
              <button
                type="button"
                onClick={() => {
                  evidence.retry()
                  report.retry()
                }}
              >
                Retry
              </button>
            </>
          )}
        </p>
      )}
    </>
  )
}

const regionText: Record<Schema['RegionInfo']['id'], string> = {
  full: 'Whole study area',
  nw: 'North-West (Q1)',
  ne: 'North-East (Q2)',
  sw: 'South-West (Q3)',
  se: 'South-East (Q4)',
}

export function ImpactPage({ study, initial }: { study: Study; initial: string | null }) {
  const [, syncTick] = useState(0)
  const [failedIds, setFailedIds] = useState<string[]>([])
  useEffect(() => {
    const bump = () => syncTick((n) => n + 1)
    window.addEventListener('floodlens:scene', bump)
    window.addEventListener('storage', bump)
    return () => {
      window.removeEventListener('floodlens:scene', bump)
      window.removeEventListener('storage', bump)
    }
  }, [])
  const scenesState = useRoutingData(
    'inv|' + study.id,
    useCallback(
      (signal: AbortSignal) => loadCachedInventory<Schema['Inventory']>(study.id, signal),
      [study.id],
    ),
  )
  const catalogState = useRoutingData(
    'cat|' + study.id,
    useCallback(
      (signal: AbortSignal) => loadCachedCatalog<Schema['Catalog']>(study.id, signal),
      [study.id],
    ),
  )
  const scenes = {
    ...scenesState,
    value: scenesState.value ?? peekCachedInventory<Schema['Inventory']>(study.id),
  }
  const catalog = {
    ...catalogState,
    value: catalogState.value ?? peekCachedCatalog<Schema['Catalog']>(study.id),
  }
  const completed = useMemo(
    () =>
      scenes.value
        ? eventInventory(scenes.value).scenes.filter((s) => s.job.state === 'succeeded')
        : [],
    [scenes.value],
  )
  const available = useMemo(
    () => completed.filter((s) => !failedIds.includes(s.job.id)),
    [completed, failedIds],
  )
  const scene = resolveActiveScene(study.id, available.length ? available : completed, initial)
  const recoverScene = useCallback(
    (missing: Scene) => {
      if (failedIds.includes(missing.job.id)) return false
      const nextFailed = [...failedIds, missing.job.id]
      const candidates = completed.filter((s) => !nextFailed.includes(s.job.id))
      const replacement =
        candidates.find(
          (s) =>
            s.header.region === missing.header.region &&
            s.header.acquired === missing.header.acquired &&
            s.header.predictor === missing.header.predictor &&
            s.header.tile === missing.header.tile,
        ) ??
        candidates.find(
          (s) =>
            s.header.region === missing.header.region &&
            s.header.acquired === missing.header.acquired,
        ) ??
        candidates.find((s) => s.header.region === missing.header.region)
      setFailedIds(nextFailed)
      if (!replacement) return false
      window.location.hash = 'impact?scene=' + replacement.job.id
      setActiveScene(study.id, replacement.job.id, replacement.header)
      return true
    },
    [completed, failedIds, study.id],
  )
  const parents = catalog.value?.scenarios.filter((p) => !p.run_id && !p.created_at)
  const error = scenes.error || catalog.error
  return (
    <div className="impact">
      <div className="impactBanner">
        <div className="eyebrow">{study.name} · {study.geography?.radar_date}</div>
        <h1>Flood Impact</h1>
        <p>Evaluate how flood conditions and road closures affect {study.hospitals.length ? 'hospital access and routes' : 'the road network'}.</p>
      </div>
      {scene && (
        <div className="activeRadarBadge">
          <div className="activeRadarInfo">
            <span className="activeRadarIcon"><Layers size={20} aria-hidden="true" /></span>
            <div>
              <span>Active from Radar</span>
              <b>
                {regionText[scene.header.region]} · {scene.header.acquired} ·{' '}
                {scene.header.tile ?? 'Upload'} · {scene.header.predictor}
                {scene.header.predictor !== 'baseline' && !scene.header.decision_policy
                  ? ' (initial)'
                  : ''}{' '}
                · {scene.job.id.slice(0, 6)}
              </b>
            </div>
          </div>
          <label className="activeRadarSame">
            <span>Same image and area</span>
            <select
              aria-label="Radar run"
              value={scene.job.id}
              onChange={(e) => {
                const id = e.target.value
                const picked = completed.find((s) => s.job.id === id)
                window.location.hash = 'impact?scene=' + id
                setActiveScene(study.id, id, picked?.header)
              }}
            >
              {completed.filter((s) =>
                s.header.sha256 === scene.header.sha256 &&
                s.header.acquired === scene.header.acquired &&
                s.header.region === scene.header.region
              ).map((s) => (
                <option key={s.job.id} value={s.job.id}>
                  {s.header.predictor} · {s.job.id.slice(0, 6)}
                </option>
              ))}
            </select>
          </label>
          <a className="activeRadarLink" href="#radar">
            <RefreshCw size={15} aria-hidden="true" /> Change in Radar
          </a>
        </div>
      )}
      {error ? (
        <p role="alert">
          {error}
          <button
            onClick={() => {
              catalog.retry()
              scenes.retry()
            }}
          >
            Retry
          </button>
        </p>
      ) : !scenes.value || !parents ? (
        <p>Loading completed scenes…</p>
      ) : scene ? (
        <SceneImpact
          scene={scene}
          parents={parents}
          study={study}
          places={{ origins: catalog.value!.origins, hospitals: catalog.value!.hospitals }}
          names={Object.fromEntries(catalog.value!.origins.map((o) => [o.id, o.name]))}
          groupMembers={catalog.value!.group_members}
          onMissingScene={recoverScene}
        />
      ) : (
        <p>
          Choose a completed scene or <a href="#radar">run a radar sample first</a>.
        </p>
      )}
    </div>
  )
}
