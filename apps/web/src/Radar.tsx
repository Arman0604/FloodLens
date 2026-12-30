import { apiRoot, sceneArtifact } from './studyRouting'
import {
  fetchJsonWithRetry,
  invalidateInventoryCache,
  loadCachedCatalog,
  loadCachedInventory,
  loadCachedLayer,
  loadCachedSceneJson,
  peekCachedCatalog,
  peekCachedInventory,
  peekCachedSceneJson,
  preloadImage,
} from './layerCache'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  Calendar,
  ChevronRight,
  Crosshair,
  Droplets,
  ExternalLink,
  Flag,
  History,
  Hospital,
  Layers,
  Link2,
  MapPin,
  Play,
  Radar as RadarIcon,
  Route,
  Satellite,
  SquareDashed,
  Waves,
} from 'lucide-react'
import L from 'leaflet'
import { eventInventory, eventYear, resolveActiveScene, setActiveScene } from './activeScene'
import type { components } from './api'
import type { Study } from './App'
import './radar.css'

type Schema = components['schemas']
type Report = Schema['Report']
type Inventory = Schema['Inventory']
type Impact = Schema['Impact']
type Job = Schema['Job']
type Region = Schema['RegionInfo']['id']
type RegionInfo = Schema['RegionInfo']
type Endpoint = Schema['Endpoint']

const number = (n: number) => n.toLocaleString('en-IN')
const km = (x: number) => (x > 0 && x < 0.005 ? '<0.01' : x.toFixed(2))
const percent = (x: number | null) => (x == null ? 'Unknown' : (100 * x).toFixed(1) + '%')
const shortLabels: Record<Region, string> = {
  full: 'Whole',
  nw: 'Q1 · NW',
  ne: 'Q2 · NE',
  sw: 'Q3 · SW',
  se: 'Q4 · SE',
}
const facilityStateText = (state: Schema['Facility']['state']) =>
  state === 'possible'
    ? 'possible new water'
    : state === 'outside'
      ? 'outside selected area'
      : state
const legend = [
  ['#00a1a4', 'Possible new water'],
  ['#145ba5', 'Permanent or prior water'],
  ['#bed1b4', 'Other assessed'],
  ['#ffaf2e', 'Water · change unknown'],
  ['#958aad', 'Missing reference'],
  ['#f5f7fb', 'No valid radar'],
]

async function read<T>(
  url: string,
  options: RequestInit = {},
  retries = 2,
): Promise<T> {
  try {
    return await fetchJsonWithRetry<T>(url, options, {
      signal: options.signal ?? undefined,
      retries,
      timeoutMs: 90000,
    })
  } catch (err) {
    if (err instanceof TypeError) {
      throw new Error('Connection interrupted while reading this scene. Please retry.', {
        cause: err,
      })
    }
    throw err
  }
}

function toLatLngBounds(bounds: [number, number, number, number]) {
  const [w, s, e, n] = bounds
  return L.latLngBounds([s, w], [n, e])
}

function Preview({
  study,
  report,
  regions,
  places,
  selectedRegion,
  onSelectRegion,
}: {
  study: Study
  report?: Report
  regions: RegionInfo[]
  places: { origins: Endpoint[]; hospitals: Endpoint[] }
  selectedRegion: Region
  onSelectRegion: (region: Region) => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const rectsRef = useRef(new Map<Region, L.Rectangle>())
  const placeMarkersRef = useRef(new Map<string, { marker: L.CircleMarker; region?: string | null }>())
  const reportRectRef = useRef<L.Rectangle | null>(null)
  const roadsGroupRef = useRef<L.GeoJSON | null>(null)
  const hospitalsGroupRef = useRef<L.GeoJSON | null>(null)
  const originsGroupRef = useRef<L.LayerGroup | null>(null)
  const [overlayError, setOverlayError] = useState('')
  const [overlayRetry, setOverlayRetry] = useState(0)
  const [layerError, setLayerError] = useState('')
  const [layerRetry, setLayerRetry] = useState(0)
  const [loaded, setLoaded] = useState(0)
  const [opacity, setOpacity] = useState(90)
  const opacityRef = useRef(90)
  const overlay = useRef<L.ImageOverlay | null>(null)
  const onSelectRef = useRef(onSelectRegion)
  useEffect(() => {
    onSelectRef.current = onSelectRegion
  }, [onSelectRegion])
  useEffect(() => {
    opacityRef.current = opacity
  }, [opacity])
  const geo = study.geography!

  useEffect(() => {
    const frame = toLatLngBounds(geo.bounds)
    const map = L.map(host.current!, {
      preferCanvas: true,
      zoomSnap: 0.25,
      attributionControl: false,
      zoomControl: false,
      minZoom: 10,
      maxZoom: 18,
    })
    mapRef.current = map
    map.fitBounds(frame, { padding: [10, 10] })
    L.control.zoom({ position: 'topright' }).addTo(map)
    L.control.scale({ imperial: false }).addTo(map)
    L.control
      .attribution({ prefix: false })
      .addAttribution(
        '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
      )
      .addTo(map)
    L.rectangle(frame, {
      interactive: false,
      color: '#7287a1',
      fill: false,
      weight: 1.5,
      dashArray: '5 4',
    }).addTo(map)
    originsGroupRef.current = L.layerGroup().addTo(map)

    const observer = new ResizeObserver(() => map.invalidateSize())
    observer.observe(host.current!)
    return () => {
      observer.disconnect()
      overlay.current = null
      reportRectRef.current = null
      roadsGroupRef.current = null
      hospitalsGroupRef.current = null
      originsGroupRef.current = null
      placeMarkersRef.current = new Map()
      rectsRef.current = new Map()
      mapRef.current = null
      map.remove()
    }
  }, [study.id, geo])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const abort = new AbortController()
    setLayerError('')
    Promise.all([
      loadCachedLayer(study.id, 'roads', abort.signal),
      loadCachedLayer(study.id, 'hospitals', abort.signal),
    ])
      .then(([roads, hospitals]) => {
        if (abort.signal.aborted || mapRef.current !== map) return
        roadsGroupRef.current?.remove()
        hospitalsGroupRef.current?.remove()
        roadsGroupRef.current = L.geoJSON(roads, {
          interactive: false,
          style: { color: '#536c89', opacity: 0.52, weight: 1 },
        }).addTo(map)
        hospitalsGroupRef.current = L.geoJSON(hospitals, {
          pointToLayer: (f, at) =>
            L.circleMarker(at, {
              color: 'white',
              weight: 2,
              fillColor: '#00654d',
              fillOpacity: 1,
              radius: 7,
            }).bindTooltip(String(f.properties.name), { permanent: true, direction: 'bottom' }),
        }).addTo(map)
        setLoaded((n) => n + 1)
      })
      .catch(() => {
        if (!abort.signal.aborted) setLayerError('A map layer could not be loaded.')
      })
    return () => abort.abort()
  }, [study.id, layerRetry])

  useEffect(() => {
    const group = originsGroupRef.current
    if (!group) return
    group.clearLayers()
    const originMarkers = new Map<string, { marker: L.CircleMarker; region?: string | null }>()
    for (const o of places.origins) {
      if (o.lon == null || o.lat == null) continue
      const inArea = selectedRegion === 'full' || o.region === selectedRegion
      const marker = L.circleMarker([o.lat, o.lon], {
        color: 'white',
        weight: 1.5,
        fillColor: inArea ? '#1d4ed8' : '#94a3b8',
        fillOpacity: inArea ? 0.95 : 0.45,
        radius: inArea ? 5 : 4,
      })
        .bindTooltip(
          `${o.name}${o.region ? ' · ' + shortLabels[o.region] : ''}`,
          { direction: 'top' },
        )
        .addTo(group)
      originMarkers.set(o.id, { marker, region: o.region })
    }
    placeMarkersRef.current = originMarkers
  }, [places, selectedRegion, loaded])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const added: L.Layer[] = []
    const rects = new Map<Region, L.Rectangle>()
    for (const part of regions.filter((r) => r.id !== 'full')) {
      const box = toLatLngBounds(part.bounds)
      const rect = L.rectangle(box, {
        color: '#465e7e',
        weight: 1.5,
        dashArray: '6 5',
        fillColor: '#1f5eff',
        fillOpacity: 0,
      }).addTo(map)
      rect.on('click', () => onSelectRef.current(part.id))
      const topLeft = L.latLng(part.bounds[3], part.bounds[0])
      const tag = L.marker(topLeft, {
        interactive: false,
        icon: L.divIcon({
          className: 'quadrantTag',
          html: `<span>${shortLabels[part.id]}</span>`,
          iconSize: [0, 0],
        }),
      }).addTo(map)
      rects.set(part.id, rect)
      added.push(rect, tag)
    }
    rectsRef.current = rects
    return () => {
      for (const layer of added) layer.remove()
      rectsRef.current = new Map()
    }
  }, [regions])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const abort = new AbortController()
    overlay.current?.remove()
    overlay.current = null
    reportRectRef.current?.remove()
    reportRectRef.current = null
    setOverlayError('')
    if (!report) return () => abort.abort()

    if (report.region !== 'full' && report.region_bounds) {
      reportRectRef.current = L.rectangle(toLatLngBounds(report.region_bounds), {
        interactive: false,
        color: '#007678',
        weight: 2.5,
        fill: false,
      }).addTo(map)
    }
    const bounds = toLatLngBounds(report.bounds)
    preloadImage(sceneArtifact(report.scene_id, 'preview.png'), abort.signal, 2)
      .then((resolvedUrl) => {
        if (abort.signal.aborted || mapRef.current !== map) return
        const image = L.imageOverlay(resolvedUrl, bounds, {
          className: 'waterPreview',
          opacity: opacityRef.current / 100,
        }).addTo(map)
        overlay.current = image
        reportRectRef.current?.bringToFront()
      })
      .catch(() => {
        if (!abort.signal.aborted) setOverlayError('Could not load the water overlay.')
      })
    return () => abort.abort()
  }, [report, overlayRetry])

  useEffect(() => {
    overlay.current?.setOpacity(opacity / 100)
  }, [opacity])

  useEffect(() => {
    for (const [id, rect] of rectsRef.current) {
      const chosen = selectedRegion === id
      const whole = selectedRegion === 'full'
      const dim = !whole && !chosen
      rect.setStyle({
        color: chosen ? '#075af1' : '#526a8a',
        weight: chosen ? 3 : 1.3,
        dashArray: chosen ? '' : '6 5',
        fillColor: dim ? '#0f172a' : '#075af1',
        fillOpacity: chosen ? 0.06 : dim ? 0.14 : 0,
      })
      if (chosen) rect.bringToFront()
    }
    for (const { marker, region } of placeMarkersRef.current.values()) {
      const inArea = selectedRegion === 'full' || region === selectedRegion
      marker.setStyle({
        fillColor: inArea ? '#1d4ed8' : '#94a3b8',
        fillOpacity: inArea ? 0.95 : 0.45,
        radius: inArea ? 5 : 4,
      })
      marker.bringToFront()
    }
    reportRectRef.current?.bringToFront()
  }, [selectedRegion, report, regions, places])

  const activeInfo = regions.find((r) => r.id === selectedRegion)
  const reportRegionLabel = report?.region_label ?? 'Whole study area'
  const focusBounds = activeInfo?.bounds ?? report?.region_bounds ?? geo.bounds

  return (
    <div className="radarPreview">
      <div className="row">
        <h2>
          <Layers />
          {report
            ? 'Water mask · ' +
              (report.header.tile ?? report.scene_id.slice(0, 6)) +
              ' · ' +
              reportRegionLabel
            : 'Study grid · ' + (activeInfo?.label ?? 'Whole study area')}
        </h2>
        <div className="previewTools">
          {selectedRegion !== 'full' && (
            <button
              type="button"
              onClick={() => mapRef.current?.fitBounds(toLatLngBounds(focusBounds), { padding: [18, 18] })}
            >
              <Crosshair size={14} />
              Zoom to area
            </button>
          )}
          <button
            type="button"
            onClick={() => mapRef.current?.fitBounds(toLatLngBounds(geo.bounds), { padding: [10, 10] })}
          >
            Whole map
          </button>
          {report && (
            <label>
              Opacity
              <input
                type="range"
                min="0"
                max="100"
                value={opacity}
                onChange={(e) => setOpacity(+e.target.value)}
              />
            </label>
          )}
        </div>
      </div>
      <div className="radarMap" ref={host} aria-label={study.name + ' radar preview'} />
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
      {report && report.region !== selectedRegion && (
        <p className="nextRunHint">
          Next run will analyse <b>{activeInfo?.label ?? selectedRegion}</b>. Click Validate and run
          to update the mask and Impact page.
        </p>
      )}
      {report ? (
        <div className="radarLegend">
          {legend.map(([color, label]) => (
            <span key={label}>
              <i style={{ background: color }} />
              {label}
            </span>
          ))}
        </div>
      ) : (
        <p>
          Click any quadrant on the map (Q1–Q4) or choose Whole study area in the form to run a
          radar analysis.
        </p>
      )}
    </div>
  )
}

function RadarTopMetrics({
  studyId,
  report,
  impact,
  impactError,
  onRetryImpact,
}: {
  studyId: string
  report: Report
  impact?: Impact
  impactError: string
  onRetryImpact: () => void
}) {
  const coveragePct = percent(report.radar_cells / report.study_cells)
  return (
    <div className="radarTopMetrics">
      <div className="radarMetaRow" aria-label="Scene metadata">
        <div className="radarMetaCard">
          <span className="radarMetaIcon"><MapPin size={17} aria-hidden="true" /></span>
          <div>
            <span>Area</span>
            <b>{report.region_label}</b>
          </div>
        </div>
        <div className="radarMetaCard">
          <span className="radarMetaIcon"><Layers size={17} aria-hidden="true" /></span>
          <div>
            <span>Detector</span>
            <b>{report.model_id}</b>
          </div>
        </div>
        <div className="radarMetaCard">
          <span className="radarMetaIcon"><Calendar size={17} aria-hidden="true" /></span>
          <div>
            <span>Acquired</span>
            <b>{report.header.acquired}</b>
          </div>
        </div>
        <div className="radarMetaCard">
          <span className="radarMetaIcon"><RadarIcon size={17} aria-hidden="true" /></span>
          <div>
            <span>Radar coverage</span>
            <b>{coveragePct}</b>
          </div>
        </div>
        <div className="radarMetaCard">
          <span className="radarMetaIcon"><Droplets size={17} aria-hidden="true" /></span>
          <div>
            <span>Water IoU</span>
            <b>{report.water_iou == null ? 'Unlabelled' : report.water_iou.toFixed(3)}</b>
          </div>
        </div>
        <a
          className="radarOpenImpactBtn"
          href={'#impact?scene=' + report.scene_id}
          onClick={() => setActiveScene(studyId, report.scene_id, report.header)}
        >
          <ExternalLink size={16} aria-hidden="true" />
          <span>Open Impact analysis</span>
          <ChevronRight size={16} aria-hidden="true" />
        </a>
      </div>

      {impactError ? (
        <p role="alert">
          {impactError}{' '}
          <button type="button" onClick={onRetryImpact}>
            Retry
          </button>
        </p>
      ) : !impact ? (
        <div className="radarMeasureRow radarMeasurePending" role="status">
          Measuring road exposure for {report.region_label}…
        </div>
      ) : (
        <div className="radarMeasureRow" aria-label="Radar measurements">
          <div className="radarMeasureCard">
            <span className="radarMeasureIcon"><Waves size={17} aria-hidden="true" /></span>
            <div>
              <span>Possible new water</span>
              <b>{km(impact.possible_km2)} km²</b>
            </div>
          </div>
          <div className="radarMeasureCard">
            <span className="radarMeasureIcon"><SquareDashed size={17} aria-hidden="true" /></span>
            <div>
              <span>Unknown area</span>
              <b>{km(impact.unknown_km2)} km²</b>
            </div>
          </div>
          <div className="radarMeasureCard radarMeasureWarn">
            <span className="radarMeasureIcon"><Flag size={17} aria-hidden="true" /></span>
            <div>
              <span>Flagged segments</span>
              <b>{impact.flagged_segments.toLocaleString()}</b>
            </div>
          </div>
          <div className="radarMeasureCard">
            <span className="radarMeasureIcon"><Route size={17} aria-hidden="true" /></span>
            <div>
              <span>Full flagged length</span>
              <b>{km(impact.flagged_km)} km</b>
            </div>
          </div>
          <div className="radarMeasureCard">
            <span className="radarMeasureIcon"><Layers size={17} aria-hidden="true" /></span>
            <div>
              <span>Exposed length</span>
              <b>{km(impact.exposed_km)} km</b>
            </div>
          </div>
          <div className="radarMeasureCard">
            <span className="radarMeasureIcon"><Link2 size={17} aria-hidden="true" /></span>
            <div>
              <span>Unassessed length</span>
              <b>{km(impact.unknown_km)} km</b>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function RadarMeasurements({
  report,
  impact,
  places,
}: {
  report: Report
  impact: Impact
  places: { origins: Endpoint[]; hospitals: Endpoint[] }
}) {
  const inAreaPlaces = [...places.origins, ...places.hospitals].filter(
    (p) => report.region === 'full' || p.region === report.region,
  )
  return (
    <section className="validation radarMeasurements">
      <div className="reportBody">
        {!impact.facilities.length ? <p className="noHospital">No hospital found on the mapped road network.</p> : <div className="facilityLine">
          <Hospital />
          <div>
            <strong>
              {impact.possible_facilities} of {impact.facilities.length} hospital points in possible
              new water · {impact.unknown_facilities} unknown
              {impact.outside_facilities > 0 &&
                ` · ${impact.outside_facilities} outside selected area`}
            </strong>
            <p>
              {impact.facilities
                .map((f) => f.name + ' · ' + facilityStateText(f.state))
                .join(', ')}
              . Road access is evaluated separately on the Impact page.
            </p>
          </div>
        </div>}
        <p>
          Exposed length counts all overlaps once, including partial and review segments (20%
          exposure · 80% coverage). {km(impact.assessed_km)} km assessed.
          {impact.region !== 'full' &&
            ` ${impact.outside_segments.toLocaleString()} segments lie outside ${impact.region_label}.`}
        </p>
        {inAreaPlaces.length > 0 && (
          <p className="placesLine">
            <b>
              {inAreaPlaces.length} mapped {inAreaPlaces.length === 1 ? 'place' : 'places'} in{' '}
              {report.region_label}:
            </b>{' '}
            {inAreaPlaces.map((p) => p.name).join(', ')}.
          </p>
        )}
      </div>
    </section>
  )
}

function CompareDetectors({
  studyId,
  report,
  inventory,
  select,
}: {
  studyId: string
  report: Report
  inventory: Inventory
  select: (id: string) => void
}) {
  const [rows, setRows] = useState<Report[]>([])
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const abort = new AbortController()
    const matches = inventory.detectors.flatMap((d) => {
      const scene = inventory.scenes.find(
        ({ job, header }) =>
          job.state === 'succeeded' &&
          header.sha256 === report.header.sha256 &&
          header.acquired === report.header.acquired &&
          header.region === report.header.region &&
          header.predictor === d.id &&
          (d.id === 'baseline' || !!header.decision_policy),
      )
      return scene ? [scene.job.id] : []
    })
    Promise.all(matches.map((id) => read<Report>(apiRoot + '/scenes/' + id, { signal: abort.signal })))
      .then((items) => {
        if (!abort.signal.aborted)
          setRows(
            items.filter(
              (r) =>
                r.graph_sha256 === report.graph_sha256 &&
                r.reference_sha256 === report.reference_sha256 &&
                r.region === report.region &&
                r.radar_cells === report.radar_cells &&
                r.assessed_cells === report.assessed_cells,
            ),
          )
      })
      .catch(() => {
        if (!abort.signal.aborted) setFailed(true)
      })
    return () => abort.abort()
  }, [report, inventory])
  if (failed) return <p role="alert">Could not load matching detector runs.</p>
  if (!rows.some((r) => r.scene_id === report.scene_id) || rows.length < 2) return null
  return (
    <section className="validation compareModels">
      <div className="sectionHead row">
        <h2>
          <Layers />
          Compare detectors
        </h2>
      </div>
      <div className="reportBody">
        <p>
          Latest matching runs for {report.region_label} · {report.header.acquired} with the same
          radar file and water reference. Select a detector to view its map and sync Impact.
        </p>
        <div className="impactScroll">
          <table>
            <thead>
              <tr>
                <th>Detector</th>
                <th>Water cells</th>
                <th>Possible new water</th>
                <th>Water IoU</th>
                <th>Roads</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.scene_id} aria-current={r.scene_id === report.scene_id}>
                  <td>
                    <button
                      type="button"
                      onClick={() => {
                        setActiveScene(studyId, r.scene_id, r.header)
                        select(r.scene_id)
                      }}
                    >
                      {r.model_id}
                    </button>
                  </td>
                  <td>{number(r.water_cells)}</td>
                  <td>{number(r.new_water_cells)} cells</td>
                  <td>{r.water_iou == null ? 'Unlabelled' : r.water_iou.toFixed(3)}</td>
                  <td>
                    <a href={'#impact?scene=' + r.scene_id} onClick={() => setActiveScene(studyId, r.scene_id, r.header)}>
                      View impact
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  )
}

export function Radar({ study }: { study: Study }) {
  const custom = study.id.startsWith('custom-')
  const prefix = custom ? 'Custom_' : study.id === 'canning-v1' ? 'Canning_' : 'Nagaon_'
  const url = apiRoot + '/studies/' + encodeURIComponent(study.id) + '/scenes'
  const cachedInvRaw = peekCachedInventory<Inventory>(study.id)
  const cachedInv = cachedInvRaw ? eventInventory(cachedInvRaw) : undefined
  const cachedActive = cachedInv
    ? (resolveActiveScene(study.id, cachedInv.scenes) ?? cachedInv.scenes[0])
    : undefined
  const cachedCatalog = peekCachedCatalog<Schema['Catalog']>(study.id)
  const [inventory, setInventory] = useState<Inventory | undefined>(cachedInv)
  const [places, setPlaces] = useState<{ origins: Endpoint[]; hospitals: Endpoint[] }>(() =>
    cachedCatalog
      ? { origins: cachedCatalog.origins, hospitals: cachedCatalog.hospitals }
      : { origins: [], hospitals: [] },
  )
  const [selected, select] = useState(() => cachedActive?.job.id ?? '')
  const [sample, pick] = useState(() => {
    if (!cachedInv) return ''
    const lastTile = cachedActive?.header.tile
    const fullSample = cachedInv.samples.find((s) => s.startsWith(prefix))
    return lastTile && cachedInv.samples.includes(lastTile)
      ? lastTile
      : (fullSample ?? cachedInv.samples[0] ?? '')
  })
  const [region, chooseRegion] = useState<Region>(() => cachedActive?.header.region ?? 'full')
  const [detector, chooseDetector] = useState(() => cachedActive?.header.predictor ?? 'baseline')
  const [file, setFile] = useState<File>()
  const [date, acquire] = useState(() => cachedInv?.acquired ?? '')
  const [report, setReport] = useState<Report | undefined>(() =>
    cachedActive ? peekCachedSceneJson<Report>('scenes/' + cachedActive.job.id) : undefined,
  )
  const [impact, setImpact] = useState<Impact | undefined>(() =>
    cachedActive
      ? peekCachedSceneJson<Impact>('scenes/' + cachedActive.job.id + '/impact?exposure_pct=20')
      : undefined,
  )
  const [impactError, setImpactError] = useState('')
  const [impactRetry, setImpactRetry] = useState(0)
  const [error, fail] = useState('')
  const [busy, setBusy] = useState(false)
  const [retry, refresh] = useState(0)
  const ready = report?.scene_id === selected ? report : undefined
  useEffect(() => {
    if (!ready) return
    const abort = new AbortController()
    const path = 'scenes/' + ready.scene_id + '/impact?exposure_pct=20'
    const warm = peekCachedSceneJson<Impact>(path)
    if (warm) {
      setImpact(warm)
      setImpactError('')
      return () => abort.abort()
    }
    setImpact(undefined)
    setImpactError('')
    loadCachedSceneJson<Impact>(path, abort.signal)
      .then((data) => {
        if (!abort.signal.aborted) setImpact(data)
      })
      .catch((e) => {
        if (!abort.signal.aborted)
          setImpactError(e instanceof Error ? e.message : 'Unable to measure road impact.')
      })
    return () => abort.abort()
  }, [ready, impactRetry])
  useEffect(() => {
    const abort = new AbortController()
    loadCachedCatalog<Schema['Catalog']>(study.id, abort.signal)
      .then((c) => {
        if (!abort.signal.aborted) setPlaces({ origins: c.origins, hospitals: c.hospitals })
      })
      .catch(() => {
        // Non-fatal: preview still renders roads and hospital layer.
      })
    return () => abort.abort()
  }, [study.id])
  const job = inventory?.scenes.find((s) => s.job.id === selected)?.job
  const pending =
    Boolean(selected && !job && !error) || job?.state === 'running' || job?.state === 'queued'
  const local = Boolean(sample)
  const sampleDate = inventory?.sample_dates[sample] ?? inventory?.acquired ?? ''

  useEffect(() => {
    const abort = new AbortController()
    let timer: number
    async function load() {
      try {
        const info = eventInventory(
          await loadCachedInventory<Inventory>(study.id, abort.signal, retry > 0),
        )
        if (abort.signal.aborted) return
        setInventory(info)
        const active =
          info.scenes.find((s) => s.job.id === selected) ??
          resolveActiveScene(study.id, info.scenes) ??
          info.scenes[0]
        if (!selected) {
          const lastTile = active?.header.tile
          const fullSample = info.samples.find((s) => s.startsWith(prefix))
          pick(
            lastTile && info.samples.includes(lastTile)
              ? lastTile
              : (fullSample ?? info.samples[0] ?? ''),
          )
          chooseRegion(active?.header.region ?? 'full')
          if (active) chooseDetector(active.header.predictor)
          acquire(info.acquired)
          if (active) {
            if (active.job.state === 'succeeded')
              setActiveScene(study.id, active.job.id, active.header)
            select(active.job.id)
          }
          return
        }
        const selectedEntry = info.scenes.find((s) => s.job.id === selected)
        if (selectedEntry?.job.state === 'failed') return
        if (selectedEntry?.job.state === 'queued' || selectedEntry?.job.state === 'running') {
          timer = window.setTimeout(load, 850)
          return
        }
        if (selectedEntry?.job.state === 'succeeded' || (!selectedEntry && info.scenes.length > 0)) {
          const result = await loadCachedSceneJson<Report>('scenes/' + selected, abort.signal)
          if (result.scene_id !== selected || result.graph_sha256 !== study.geography?.graph_sha256)
            throw new Error('Scene version mismatch.')
          if (!abort.signal.aborted) {
            setActiveScene(study.id, result.scene_id, result.header)
            setReport((prev) => (prev?.scene_id === result.scene_id ? prev : result))
            if (
              study.id.startsWith('custom-') &&
              info.scenes.some((s) => ['queued', 'running'].includes(s.job.state))
            )
              timer = window.setTimeout(load, 4500)
          }
        }
      } catch (e) {
        if (!abort.signal.aborted) fail(e instanceof Error ? e.message : 'Could not load scenes.')
      }
    }
    void load()
    return () => {
      abort.abort()
      clearTimeout(timer)
    }
  }, [url, retry, selected, study.id, study.geography, prefix])

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!inventory) return
    fail('')
    setBusy(true)
    try {
      const body = new FormData()
      if (local) body.append('sample', sample)
      else if (file) {
        if (file.size > inventory.limits.max_bytes)
          throw new Error('The file exceeds the upload limit.')
        body.append('radar', file)
      } else throw new Error('Select a GeoTIFF first.')
      body.append('acquired', local ? sampleDate : date)
      body.append('predictor', detector)
      body.append('region', region)
      body.append('graph_sha256', study.geography!.graph_sha256)
      const result = await read<Job>(url, { method: 'POST', body }, local ? 1 : 0)
      invalidateInventoryCache(study.id)
      if (result.state === 'succeeded') {
        setActiveScene(study.id, result.id, {
          region,
          predictor: detector,
          acquired: local ? sampleDate : date,
          tile: local ? sample : null,
        })
      }
      select(result.id)
      refresh((i) => i + 1)
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Upload failed.')
    } finally {
      setBusy(false)
    }
  }

  const regions = inventory?.regions ?? []
  const legacySamples = inventory?.samples.filter((t) => !t.startsWith(prefix)) ?? []
  const fullSamples = inventory?.samples.filter((t) => t.startsWith(prefix)) ?? []
  const activeRegionLabel = regions.find((r) => r.id === region)?.label ?? region

  function matchingScenes(nextRegion: Region, nextSample: string, nextDate: string) {
    if (!inventory) return []
    const isLocal = Boolean(nextSample)
    return inventory.scenes.filter(
      ({ job: j, header: h }) =>
        j.state === 'succeeded' &&
        h.region === nextRegion &&
        h.acquired === nextDate &&
        (isLocal ? h.tile === nextSample : Boolean(ready) && h.sha256 === ready?.header.sha256),
    )
  }

  function switchRegion(next: Region) {
    chooseRegion(next)
    fail('')
    const inRegion = matchingScenes(next, sample, local ? sampleDate : date)
    const match =
      inRegion.find((s) => s.header.predictor === detector) ??
      inRegion.find((s) => s.header.predictor === 'assam-unet-4-v1') ??
      inRegion[0]
    if (match) {
      chooseDetector(match.header.predictor)
      setActiveScene(study.id, match.job.id, match.header)
      select(match.job.id)
    }
  }

  function switchDetector(next: string) {
    chooseDetector(next)
    fail('')
    const match = matchingScenes(region, sample, local ? sampleDate : date).find(
      (s) => s.header.predictor === next,
    )
    if (match) {
      setActiveScene(study.id, match.job.id, match.header)
      select(match.job.id)
    }
  }

  function switchSample(next: string) {
    pick(next)
    fail('')
    setFile(undefined)
    if (!next || !inventory) return
    const nextDate = inventory.sample_dates[next] ?? inventory.acquired
    const candidates = matchingScenes(region, next, nextDate)
    const match =
      candidates.find((s) => s.header.predictor === detector) ??
      candidates.find((s) => s.header.predictor === 'assam-unet-4-v1') ??
      candidates[0]
    if (match) {
      chooseDetector(match.header.predictor)
      setActiveScene(study.id, match.job.id, match.header)
      select(match.job.id)
    }
  }

  const selectionDiffers = Boolean(
    ready &&
      (ready.region !== region ||
        ready.header.predictor !== detector ||
        (local && ready.header.tile !== sample)),
  )

  return (
    <div className="radarPage">
      <div className="radarBanner">
        <div className="eyebrow">Radar analysis</div>
        <h1>Radar Scenes</h1>
        <p>Analyze radar measurements, detect water extent and compare detectors for your study area.</p>
      </div>
      {ready && (
        <RadarTopMetrics
          studyId={study.id}
          report={ready}
          impact={impact?.scene_id === ready.scene_id ? impact : undefined}
          impactError={impactError}
          onRetryImpact={() => setImpactRetry((n) => n + 1)}
        />
      )}
      <section className="radarPanel">
        <form className="sceneForm" onSubmit={submit}>
          <h2>
            <Satellite />
            Sentinel-1 Input
          </h2>
          {inventory && (
            <>
              <label>
                Analysis area
                <select
                  value={region}
                  onChange={(e) => switchRegion(e.target.value as Region)}
                  disabled={busy || pending}
                >
                  {regions.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Water detector
                <select
                  value={detector}
                  onChange={(e) => switchDetector(e.target.value)}
                  disabled={busy || pending}
                >
                  {inventory.detectors.map((d) => (
                    <option key={d.id} value={d.id} disabled={!d.available}>
                      {d.name}
                      {!d.available && ' · unavailable'}
                    </option>
                  ))}
                </select>
              </label>
              {inventory.detectors
                .filter((d) => !d.available)
                .map((d) => (
                  <p key={d.id} role="status">
                    {d.problem}
                  </p>
                ))}
              {detector !== 'baseline' && (
                <p>
                  Experimental model trained on one Assam event. Compare with the threshold baseline
                  before interpreting water estimates.
                </p>
              )}
              {custom && <p>Water IoU measures agreement with the optional uploaded mask. Local accuracy is unverified.</p>}
              <label>
                Radar source
                <select
                  value={sample}
                  onChange={(e) => switchSample(e.target.value)}
                >
                  {fullSamples.map((t) => (
                    <option value={t} key={t}>
                      {study.name.split(',')[0]} · {inventory.sample_dates[t]}
                    </option>
                  ))}
                  {legacySamples.map((t) => (
                    <option value={t} key={t}>
                      {t} · partial tile
                    </option>
                  ))}
                  {!custom && <option value="">Upload GeoTIFF</option>}
                </select>
              </label>
              {!local && (
                <label>
                  VV / VH GeoTIFF
                  <input
                    required
                    type="file"
                    accept=".tif,.tiff,image/tiff"
                    onChange={(e) => setFile(e.target.files?.[0])}
                  />
                </label>
              )}
              <label>
                Acquisition date
                <input
                  type="date"
                  value={local ? sampleDate : date}
                  readOnly={local}
                  min={custom ? sampleDate : (eventYear || '2016') + '-01-01'}
                  max={custom ? sampleDate : (eventYear || '2022') + '-12-31'}
                  required
                  onChange={(e) => acquire(e.target.value)}
                />
              </label>
              <p>
                Two float32 bands in dB, VV then VH. Up to {number(inventory.limits.max_pixels)}{' '}
                pixels and {inventory.limits.max_bytes / 1048576} MiB.
              </p>
              {!local && (
                <details>
                  <summary>Required product metadata</summary>
                  <p>
                    Use a pinned India scene or a north-up EPSG:4326 or {study.geography?.crs} GeoTIFF with 8–12
                    m spacing. Other files need dB units on both bands, SENSOR=Sentinel-1,
                    PROCESSING=GRD_sigma0_terrain_corrected and ACQUISITION_DATE=YYYY-MM-DD. This
                    profile covers {eventYear || '2016 through 2022'}.
                  </p>
                </details>
              )}
              {selectionDiffers && ready && (
                <p role="status">
                  Active scene is <b>{ready.region_label} · {ready.header.predictor}</b>. Click{' '}
                  <b>Validate and run</b> to analyse <b>{activeRegionLabel} · {detector}</b> and
                  update Impact.
                </p>
              )}
              <button
                className="primary"
                disabled={
                  busy ||
                  pending ||
                  !inventory.detectors.some((d) => d.id === detector && d.available)
                }
              >
                <Play size={16} />
                {busy ? 'Uploading…' : pending ? 'Processing…' : 'Validate and run'}
              </button>
            </>
          )}
          {error && (
            <p role="alert">
              {error}{' '}
              <button
                type="button"
                onClick={() => {
                  fail('')
                  refresh((i) => i + 1)
                }}
              >
                Refresh
              </button>
            </p>
          )}
          {inventory && inventory.scenes.length > 0 && (
            <div className="sceneHistory">
              <h3>
                <History size={16} />
                Scene history
              </h3>
              <select
                aria-label="Scene history"
                value={selected}
                disabled={busy}
                onChange={(e) => {
                  const nextId = e.target.value
                  const match = inventory.scenes.find((s) => s.job.id === nextId)
                  if (match) {
                    chooseRegion(match.header.region)
                    chooseDetector(match.header.predictor)
                    pick(match.header.tile ?? '')
                    acquire(match.header.acquired)
                    setFile(undefined)
                    if (match.job.state === 'succeeded')
                      setActiveScene(study.id, nextId, match.header)
                  }
                  select(nextId)
                  fail('')
                }}
              >
                {inventory.scenes.map(({ header: h, job: j }) => (
                  <option key={j.id} value={j.id}>
                    {shortLabels[h.region]} · {h.tile ?? 'Upload'} · {h.predictor}
                    {h.predictor !== 'baseline' && !h.decision_policy ? ' (initial)' : ''} ·{' '}
                    {h.acquired} · {j.id.slice(0, 6)}
                  </option>
                ))}
              </select>
              {ready && (
                <a
                  className="sceneImpact"
                  href={'#impact?scene=' + ready.scene_id}
                  onClick={() => setActiveScene(study.id, ready.scene_id, ready.header)}
                >
                  Review road impact <ChevronRight size={14} />
                </a>
              )}
              {job && (
                <p role={job.state === 'failed' ? 'alert' : 'status'}>
                  {job.message ?? job.state + ' · ' + job.progress + '%'}
                </p>
              )}
            </div>
          )}
        </form>
        <Preview
          study={study}
          report={ready}
          regions={regions}
          places={places}
          selectedRegion={region}
          onSelectRegion={(r) => {
            if (!busy && !pending) switchRegion(r)
          }}
        />
      </section>
      {ready && impact?.scene_id === ready.scene_id && (
        <RadarMeasurements report={ready} impact={impact} places={places} />
      )}
      {ready && inventory && (
        <CompareDetectors
          key={ready.scene_id}
          studyId={study.id}
          report={ready}
          inventory={inventory}
          select={select}
        />
      )}
    </div>
  )
}
