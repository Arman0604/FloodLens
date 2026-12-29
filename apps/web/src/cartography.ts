import { apiRoot } from './studyRouting'
import L from 'leaflet'
import { sections, type Crossing } from './routeLevels'
import type { Feature, Geometry } from 'geojson'
import type { components } from './api'
import { comparisonKey, routeGroups, type Comparison, type RouteDisplay } from './planner'

export type Geo = components['schemas']['Geography']
export const layerNames = {
  land: 'Land use',
  vegetation: 'Vegetation',
  water: 'Waterways',
  buildings: 'Buildings',
  coverage: 'Radar footprints',
  roads: 'Roads',
  bridges: 'Bridge segments',
  neighbourhoods: 'Neighbourhoods',
  hospitals: 'Hospitals',
  anchor: 'Main anchor',
  flood: 'Flood overlay',
}
export type Key = keyof typeof layerNames
type Props = {
  cover?: 'trees' | 'fields'
  name?: string
  category?: string
  highway?: string
  ref?: string
  length_m?: number
  bridge?: string
  way?: string
  start?: string
  end?: string
  one_way?: boolean
  layer?: string
  tunnel?: string
  access?: string
  boundary?: boolean
  eligible?: boolean
  node?: string | null
  nearest?: string
  nearest_lon_lat?: [number, number]
  offset_m?: number
}
type Item = Feature<Geometry, Props> & { id: string }
export type Entry = { feature: Item; key: Key }
export const order = Object.keys(layerNames) as Key[]
export const defaultLayers = order.filter((k) => k !== 'coverage' && k !== 'flood')
export const title = ({ feature: f, key }: Entry) =>
  f.properties.name ||
  f.properties.ref ||
  (key === 'bridges'
    ? 'Bridge segment'
    : f.properties.highway?.replaceAll('_', ' ') || f.properties.category || layerNames[key])

export async function loadVectors(id: string, signal: AbortSignal) {
  const sets = await Promise.all(
    order
      .filter((k) => k !== 'bridges')
      .map(async (key) => {
        if (key === 'vegetation') {
          if (id !== 'nagaon-v1' && id !== 'canning-v1') return []
          const response = await fetch('/' + id.split('-')[0] + '-vegetation.geojson', { signal })
          if (!response.ok) return []
          const layer: { features: Feature<Geometry, Props>[] } = await response.json()
          return layer.features.map(
            (f, i): Entry => ({
              feature: { ...f, id: 'vegetation-' + i },
              key,
            }),
          )
        }
        const res = await fetch(apiRoot + '/studies/' + encodeURIComponent(id) + '/layers/' + key, {
          signal,
        })
        if (!res.ok) throw new Error('Layer unavailable')
        const data: components['schemas']['Collection'] = await res.json()
        if (data.study !== id || data.type !== 'FeatureCollection') throw new Error('Wrong study')
        return (data.features as unknown as Item[]).map((feature): Entry => {
          const bridge = feature.properties.bridge
          return { feature, key: key === 'roads' && bridge && bridge !== 'no' ? 'bridges' : key }
        })
      }),
  )
  return sets.flat()
}

function appearance({ feature, key }: Entry): L.PathOptions {
  const p = feature.properties
  switch (key) {
    case 'vegetation':
      return {
        stroke: false,
        fillColor: p.cover === 'trees' ? '#d7edc0' : '#f4f1e7',
        fillOpacity: p.cover === 'trees' ? 0.78 : 0.35,
      }
    case 'land':
      return {
        color: '#b8d8c1',
        weight: 0,
        fillColor: ['park', 'grassland', 'wood', 'recreation_ground'].includes(
          p.category ?? '',
        )
          ? '#c3e6a6'
          : '#ede9e0',
        fillOpacity: 0.72,
      }
    case 'water':
      return {
        color: '#7ecfee',
        weight: 1,
        fillOpacity: 1,
      }
    case 'buildings':
      return { stroke: false, fillColor: '#d9d8d3', fillOpacity: 0.95 }
    case 'bridges':
      return { color: '#ff9100', weight: 5 }
    case 'coverage':
      return { color: '#7640d6', weight: 2, dashArray: '7 5', fillOpacity: 0.11 }
    case 'flood':
      return { color: '#487ef0', weight: 1, fillOpacity: 0.4 }
    default:
      return { color: '#fff', dashArray: p.tunnel && p.tunnel !== 'no' ? '4 4' : undefined }
  }
}

function streetClass(p: Props) {
  if (/^(primary|trunk|motorway|secondary)/.test(p.highway ?? '')) return 2
  return p.highway === 'tertiary' ? 1 : 0
}

function point(entry: Entry, at: L.LatLng) {
  const { key, feature: f } = entry
  const el = document.createElement('div')
  el.className = 'pin ' + key + (f.properties.eligible === false ? ' excluded' : '')
  const dot = document.createElement('i')
  dot.textContent = key === 'hospitals' ? '+' : ''
  el.append(dot)
  if (key !== 'anchor') {
    const text = document.createElement('span')
    text.textContent = title(entry)
    el.append(text)
  }
  return L.marker(at, {
    icon: L.divIcon({ html: el, className: 'pinRoot', iconSize: [24, 24] }),
    title: title(entry),
    alt: title(entry),
    zIndexOffset: key === 'hospitals' ? 1000 : 0,
  })
}

export function mount(
  element: HTMLDivElement,
  geo: Geo,
  items: Entry[],
  select: (v: Entry | undefined) => void,
  studyName?: string,
) {
  const [w, s, e, n] = geo.bounds
  const extent = L.latLngBounds([s, w], [n, e])
  const map = L.map(element, {
    preferCanvas: true,
    zoomSnap: 0.25,
    zoomDelta: 0.75,
    minZoom: 10,
    maxZoom: 19,
    attributionControl: false,
    zoomControl: false,
    maxBounds: extent.pad(0.7),
    maxBoundsViscosity: 1,
  })
  L.control.zoom({ position: 'topright' }).addTo(map)
  L.control.scale({ imperial: false, position: 'bottomright' }).addTo(map)
  L.control
    .attribution({ prefix: false })
    .addAttribution(
      '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>',
    )
    .addTo(map)
  // Central Nagaon is a small part of the study. Keep the city button independent
  // of outlying trip endpoints, which can be several kilometres from downtown.
  const canning = geo.crs === 'EPSG:32645'
  const namedCentre = studyName && items.find(item => item.key === 'neighbourhoods' && item.feature.properties.name?.toLowerCase() === studyName?.toLowerCase())
  const centreGeometry = namedCentre ? namedCentre.feature.geometry : undefined
  const centre = centreGeometry?.type === 'Point' ? L.latLng(centreGeometry.coordinates[1], centreGeometry.coordinates[0]) : canning ? L.latLng(22.315, 88.663) : L.latLng(26.3468, 92.6867)
  const downtown = centre.toBounds(2350)
  const city = () => {
    if (!extent.contains(centre)) return full()
    const frame = !studyName && !canning && element.clientWidth < 550
      ? L.latLngBounds([26.339, 92.679], [26.3546, 92.6944])
      : downtown
    map.fitBounds(frame, { maxZoom: 16, animate: false })
  }
  const full = () => map.fitBounds(extent, {
    paddingTopLeft: [12, 18],
    paddingBottomRight: element.clientWidth < 550 ? [48, 55] : [12, 22],
    animate: false,
  })
  if (studyName) full()
  else city()
  L.rectangle(extent, {
    fill: true,
    fillColor: '#f7f5ee',
    fillOpacity: 1,
    weight: 1.2,
    dashArray: '5 5',
    color: '#6b809f',
    interactive: false,
  }).addTo(map)
  const groups = new Map<Key, L.LayerGroup>()
  const markers = new Map<L.Marker, string>()
  const closurePins: L.Marker[] = []
  // Large radar scenarios retain the red lines without a badge on every segment.
  const maxClosureBadges = 12
  const focus = L.layerGroup().addTo(map)
  const clear = () => {
    focus.clearLayers()
    select(undefined)
  }
  function inspect(entry: Entry, zoom = false) {
    focus.clearLayers()
    const geometry = entry.feature.geometry
    const p = entry.feature.properties
    if (geometry.type === 'Point') {
      const at = L.latLng(geometry.coordinates[1], geometry.coordinates[0])
      L.circleMarker(at, { radius: 18, weight: 3, color: '#0759cb', interactive: false }).addTo(
        focus,
      )
      if (p.nearest_lon_lat) {
        const node = L.latLng(p.nearest_lon_lat[1], p.nearest_lon_lat[0])
        L.polyline([at, node], {
          dashArray: '3 4',
          color: '#334560',
          weight: 2,
          interactive: false,
        }).addTo(focus)
        L.circleMarker(node, {
          radius: 4,
          color: '#334560',
          weight: 2,
          fillColor: 'white',
          fillOpacity: 1,
          interactive: false,
        }).addTo(focus)
      }
      if (zoom) map.setView(at, 16, { animate: false })
    } else {
      const outline = L.geoJSON(entry.feature, {
        interactive: false,
        style: { color: '#0936ad', weight: 6, fillOpacity: 0.13 },
      }).addTo(focus)
      if (zoom)
        map.fitBounds(outline.getBounds(), { maxZoom: 17, padding: [32, 32], animate: false })
    }
    select(entry)
  }
  for (const key of order) groups.set(key, L.layerGroup())
  // Paint outlines before the white road interiors to keep junctions continuous.
  const roadFeatures = items.filter((i) => i.key === 'roads').map((i) => i.feature)
  const casingOptions = { interactive: false, smoothFactor: 0 }
  const casings = L.geoJSON(roadFeatures, casingOptions)
  groups.get('roads')!.addLayer(casings)
  const streets: [L.GeoJSON, number][] = []
  const bridges: L.GeoJSON[] = []
  const vegetation = items.filter((i) => i.key === 'vegetation')
  if (vegetation.length) {
    L.geoJSON(
      vegetation.map((i) => i.feature),
      {
        interactive: false,
        style: (f) => appearance({ key: 'vegetation', feature: f as Item }),
        attribution:
          '<a href="https://doi.org/10.5281/zenodo.7254221" target="_blank" rel="noreferrer">ESA WorldCover 2021</a>',
      },
    ).addTo(groups.get('vegetation')!)
  }
  // The Kolong line is a centreline. Only polygons describe mapped banks.
  const preciseLines = { smoothFactor: 0, bubblingMouseEvents: false }
  const rivers: L.GeoJSON[] = []
  let lastZoom = -1
  function styleNetwork() {
    const zoom = map.getZoom()
    if (zoom === lastZoom) return
    lastZoom = zoom
    // Thin local streets at regional scales so the dense centre stays legible.
    const t = Math.min(1, Math.max(0, (zoom - 12) / 3))
    const detail = Math.min(2, Math.max(0, zoom - 15))
    const widths = [0.65 + 1.5 * t, 1 + 2.1 * t, 1.65 + 2.65 * t]
      .map((width) => width + detail * 0.8)
    const overview = zoom < 13.75
    element.classList.toggle('regional', overview)
    const outline = overview
      ? ['#cad2d6', '#aab9c8', '#8fa5be']
      : ['#c9d1db', '#b9c6d5', '#a3b4ca']
    casings.setStyle((feature) => {
      const rank = streetClass(feature?.properties ?? {})
      return {
        color: outline[rank],
        weight: overview && rank === 0 ? 0.8 : widths[rank] + (0.65 + 0.3 * rank) * (1 + t * 0.8),
      }
    })
    for (const [road, rank] of streets) {
      road.setStyle({ weight: widths[rank], opacity: overview && rank === 0 ? 0 : 1 })
    }
    for (const bridge of bridges) bridge.setStyle({ weight: widths[2] + 0.8 })
    for (const river of rivers) river.setStyle({ weight: 2.3 + t * 5.2 + detail * 1.6 })
  }
  map.on('zoomend', styleNetwork)
  for (const entry of items) {
    if (entry.key === 'vegetation') continue
    const geometry = entry.feature.geometry
    const layer =
      geometry.type === 'Point'
        ? point(entry, L.latLng(geometry.coordinates[1], geometry.coordinates[0]))
        : L.geoJSON(entry.feature, {
            ...preciseLines,
            style: appearance(entry),
          })
    if (layer instanceof L.GeoJSON) {
      if (entry.key === 'water' && geometry.type.includes('Line') && (!studyName || entry.feature.properties.category === 'river')) rivers.push(layer)
      if (entry.key === 'roads') streets.push([layer, streetClass(entry.feature.properties)])
      if (entry.key === 'bridges') bridges.push(layer)
    }
    if (layer instanceof L.Marker) markers.set(layer, entry.feature.id)
    layer.on('click', (e) => {
      L.DomEvent.stopPropagation(e.originalEvent)
      inspect(entry)
    })
    groups.get(entry.key)!.addLayer(layer)
  }
  styleNetwork()
  function display(visible: Key[]) {
    for (const [key, layer] of groups) {
      if (visible.includes(key)) layer.addTo(map)
      else layer.remove()
    }
    // Restore paint order when a layer is switched on again.
    for (const [key, layer] of groups) {
      if (visible.includes(key))
        layer.eachLayer((path) => {
          if (path instanceof L.GeoJSON) path.bringToFront()
        })
    }
    element.classList.toggle('noBridges', !visible.includes('bridges'))
    labels()
  }
  const routePoints: L.LatLng[] = []
  function labels() {
    const view = map.getSize()
    const occupied: L.Bounds[] = [
      L.bounds([view.x - 55, 0], [view.x, 95]),
      L.bounds([view.x - 175, view.y - 44], [view.x, view.y]),
    ]
    const legend = element.querySelector<HTMLElement>('.routeLegend')
    if (legend && !legend.hidden)
      occupied.push(
        L.bounds([0, view.y - legend.offsetHeight - 14], [legend.offsetWidth + 14, view.y]),
      )
    for (const pin of closurePins) {
      const pos = map.latLngToContainerPoint(pin.getLatLng())
      occupied.push(L.bounds([pos.x + 8, pos.y - 41], [pos.x + 38, pos.y - 10]))
    }
    // Reserve all marker positions before laying out names. Label trip endpoints first.
    const pins = [...markers.keys()].filter((marker) => map.hasLayer(marker)).map((marker) => {
      const root = marker.getElement()
      const active = !!root?.matches('.routeStart,.routeEnd')
      const hospital = !!root?.querySelector('.hospitals')
      const pos = map.latLngToContainerPoint(marker.getLatLng())
      const radius = active || hospital ? 13 : 9
      occupied.push(L.bounds([pos.x - radius, pos.y - radius], [pos.x + radius, pos.y + radius]))
      return { pos, active, hospital, name: root?.querySelector('span') }
    })
    const track = routePoints.map((at) => map.latLngToContainerPoint(at))
    pins.sort((a, b) => Number(b.active) - Number(a.active) || Number(b.hospital) - Number(a.hospital))
    for (const { pos, active, hospital, name } of pins) {
      if (!name) continue
      name.hidden = true
      if (pos.x < 0 || pos.x > view.x || pos.y < 0 || pos.y > view.y) continue
      const half = (name.textContent?.length ?? 0) * 3.55 + 10
      const side = half + 17
      const above = pos.y < view.y / 2 ? -29 : 29
      const vertical = [[0, above], [0, -above]]
      const sides = [[-side, -4], [side, -4]]
      const offsets = active && !hospital ? [...sides, ...vertical] : [...vertical, ...sides]
      offsets.push([-side, above], [side, above], [-side, -above], [side, -above])
      const choices = offsets.map(([dx, dy]) => {
        const x = Math.max(half + 4, Math.min(view.x - half - 4, pos.x + dx))
        const y = pos.y + dy
        const bounds = L.bounds([x - half, y - 13], [x + half, y + 13])
        return { x, y, bounds }
      }).filter(({ y, bounds }) =>
        y >= 14 && y <= view.y - 14 && !occupied.some((b) => b.intersects(bounds)),
      )
      const choice = choices.find(({ bounds }) => !track.some((pt) => bounds.contains(pt)))
        ?? (active ? choices[0] : undefined)
      if (!choice) continue
      occupied.push(choice.bounds)
      name.hidden = false
      name.style.transform = `translate(-50%,-50%) translate(${choice.x - pos.x}px,${choice.y - pos.y}px)`
    }
  }
  map.on('moveend zoomend', labels)
  map.on('click', clear)
  const observer = new ResizeObserver(() => {
    map.invalidateSize()
    labels()
  })
  observer.observe(element)
  const paths = L.featureGroup().addTo(map)
  const context = L.DomUtil.create('div', 'routeLegend', element)
  context.hidden = true
  const pane = map.createPane('comparison')
  pane.style.zIndex = '450'
  pane.style.pointerEvents = 'none'
  const renderer = L.svg({ pane: 'comparison' })
  const roads = new Map(
    items.filter((i) => i.key === 'roads' || i.key === 'bridges').map((i) => [i.feature.id, i]),
  )
  const closures = L.featureGroup().addTo(map)
  const red = '#df233b'
  function drawClosures(ids: string[]) {
    closures.clearLayers()
    closurePins.length = 0
    for (const id of ids) {
      const road = roads.get(id)
      if (!road || road.feature.geometry.type !== 'LineString') continue
      const coords = road.feature.geometry.coordinates.map(([lon, lat]) => L.latLng(lat, lon))
      const line = { pane: 'comparison', renderer, interactive: false }
      L.polyline(coords, { ...line, color: 'white', weight: 11 }).addTo(closures)
      const segment = L.polyline(coords, {
        ...line,
        color: red,
        weight: 7,
        className: 'closed-road',
      }).addTo(closures)
      // A short segment can be entirely behind a place icon. Anchor the pointer
      // at the actual midpoint and put the button above and beside that icon.
      if (ids.length <= maxClosureBadges) {
        const pin = L.marker(segment.getCenter(), {
          icon: L.divIcon({
            className: 'closurePin',
            iconSize: [26, 26],
            iconAnchor: [-10, 38],
            html: '<span aria-hidden="true">×</span>',
          }),
          zIndexOffset: 3000,
          title: 'Closed road · ' + title(road),
          bubblingMouseEvents: false,
        })
          .on('click', () => inspect(road, true))
          .addTo(closures)
        pin.getElement()?.setAttribute('aria-label', 'Inspect closed road ' + id)
        closurePins.push(pin)
      }
    }
    labels()
  }
  function fitClosures() {
    const bounds = closures.getBounds()
    if (bounds.isValid())
      map.fitBounds(bounds, {
        maxZoom: 18,
        paddingTopLeft: [55, 70],
        paddingBottomRight: [70, 115],
        animate: false,
      })
  }
  const arrows = L.layerGroup().addTo(map)
  const base = { interactive: false, renderer, pane: 'comparison', smoothFactor: 0 }
  let direction: { line: L.LatLng[]; color: string } | undefined
  function drawDirection() {
    arrows.clearLayers()
    if (!direction || map.getZoom() < 15) return
    const { line, color } = direction
    const size = map.getSize()
    const chevrons: L.LatLng[][] = []
    let next = 60
    let from = map.latLngToContainerPoint(line[0])
    for (const point of line.slice(1)) {
      const to = map.latLngToContainerPoint(point)
      const length = from.distanceTo(to)
      if (!length) continue
      const unit = to.subtract(from).divideBy(length)
      const side = L.point(-unit.y, unit.x).multiplyBy(4)
      for (; next < length; next += 96) {
        const at = from.add(unit.multiplyBy(next))
        if (at.x < 0 || at.x > size.x || at.y < 0 || at.y > size.y) continue
        const back = at.subtract(unit.multiplyBy(3))
        chevrons.push([back.add(side), at.add(unit.multiplyBy(3)), back.subtract(side)]
          .map((p) => map.containerPointToLatLng(p)))
      }
      next -= length
      from = to
    }
    if (chevrons.length) {
      L.polyline(chevrons, { ...base, color, weight: 5 }).addTo(arrows)
      L.polyline(chevrons, { ...base, color: '#fff', weight: 2.2, className: 'route-arrows' }).addTo(arrows)
    }
    closures.bringToFront()
  }
  map.on('moveend', drawDirection)
  function focusCrossing(crossing: Crossing) {
    const bounds = L.latLngBounds(crossing.extent.map(([x, y]) => L.latLng(y, x)))
    map.fitBounds(bounds, {
      paddingTopLeft: [34, 48], paddingBottomRight: [42, 112], maxZoom: 19, animate: false,
    })
    element.scrollIntoView({ block: 'nearest' })
  }
  let framedTrip = ''
  function routes(
    result: Comparison | undefined,
    closed: string[],
    mode: RouteDisplay,
    highlight: number,
    showPaths = true,
    fit = false,
  ) {
    paths.clearLayers()
    routePoints.length = 0
    context.hidden = true
    for (const [marker, id] of markers) {
      const root = marker.getElement()
      root?.classList.toggle('routeStart', showPaths && id === result?.origin)
      root?.classList.toggle('routeEnd', showPaths && id === result?.hospital)
    }
    context.replaceChildren()
    function legend(label: string, color: string, dash?: string) {
      const row = document.createElement('div')
      const line = document.createElement('i')
      line.style.borderTop = dash === '0.1 14' ? '5px dotted ' + color
        : '3px ' + (dash ? 'dashed' : 'solid') + ' ' + color
      if (label === 'Crossing review') row.className = 'bridgeKey'
      row.append(line, label)
      context.append(row)
    }
    direction = undefined
    if (showPaths && result) {
      const comparison = comparisonKey(result)
      const dotted = { color: '#005aff', weight: 6, dash: '0.1 14' }
      const warning = '#cc1649'
      const styles = {
        current: { label: 'Shortest route', color: '#6334ee', weight: 7, dash: undefined },
        flood_aware: { label: 'Flood-aware route', color: '#00866d', weight: 4, dash: '9 9' },
        backup: { label: 'Independent backup', color: '#bd5217', weight: 5, dash: '3 7' },
        detour: { label: 'Safest path', ...dotted },
        least_exposed: { label: 'Lowest exposure', ...dotted },
      }
      const groups = routeGroups(result, mode)
      const lines = groups.flatMap((group) => {
        const key = group.includes('current') ? 'current' : group.includes(comparison) ? comparison : group[0]
        const route = result[key]
        if (!route.geometry) return []
        const style = styles[key]
        const shortNames = { current: 'Shortest', flood_aware: 'Flood-aware', detour: 'Safest', least_exposed: 'Lowest exposure', backup: 'Backup' }
        const name = group.length > 1 ? group.map((k) => shortNames[k]).join(' + ') : style.label
        legend(name, style.color, style.dash)
        if (key === 'least_exposed') legend('Water overlap on road', warning)
        const line = route.geometry.coordinates.map(([x, y]) => L.latLng(y, x))
        routePoints.push(...line)
        if (key !== 'least_exposed') direction ??= { line, color: style.color }
        return sections(route, roads, key === 'least_exposed').map(({ level, points, wet }) => ({
          key, style, level, wet, xy: points.map(([x, y]) => L.latLng(y, x)),
        }))
      })
      const radar = result.version.evidence_source === 'radar'
      if (result.current.geometry && (!radar || (comparison === 'detour' && result.detour.status === 'NO_DRY_ROUTE'))) {
        const note = document.createElement('div')
        note.className = 'noSafest'
        note.textContent = radar ? 'Safest unavailable · water or coverage' : 'Safest requires radar'
        context.append(note)
      }
      // Finish each deck before painting the next one. At a grade-separated
      // crossing the upper road's casing interrupts the lower route.
      const levels = [...new Set(lines.map((part) => part.level))].sort((a, b) => a - b)
      for (const level of levels) {
        const deck = lines.filter((part) => part.level === level)
        for (const { xy, key } of deck) {
          L.polyline(xy, {
            ...base, color: '#fff', weight: key === 'current' || mode === 'detour' ? 11 : 8, className: 'route-edge',
          }).addTo(paths)
        }
        if (level > 0) {
          for (const { xy } of deck)
            L.polyline(xy, { ...base, color: '#ff9100', weight: 11, className: 'route-bridge' }).addTo(paths)
        }
        for (const { xy, key, style, wet } of deck) {
          if (key === comparison) {
            // Round caps make actual dots at each zoom. Keep a thin white ring
            // over the purple route and interrupt the dots on water-affected roads.
            const dot = {
              ...base, lineCap: 'round' as const, dashArray: wet ? undefined : dotted.dash,
            }
            L.polyline(xy, { ...dot, color: '#fff', weight: 9, className: 'safest-casing' }).addTo(paths)
            L.polyline(xy, {
              ...dot, color: wet ? warning : dotted.color, weight: dotted.weight,
              className: wet ? 'route-water-overlap' : 'route-' + key,
            }).addTo(paths)
            continue
          }
          const stroke = {
            ...base, dashArray: level < 0 ? '4 6' : style.dash,
          }
          L.polyline(xy, {
            ...stroke, color: style.color, weight: style.weight,
            className: 'route-' + key + (level < 0 ? ' route-tunnel' : ''),
          }).addTo(paths)
        }
      }
    }
    function highlightRoad(id: string, color: string, name: string, weight = 7) {
      const f = roads.get(id)?.feature
      if (f)
        L.geoJSON(f, {
          interactive: false,
          style: { ...base, color, weight, className: name },
        }).addTo(paths)
    }
    const routeBounds = paths.getBounds()
    const shared = result?.shared[highlight]
    if (showPaths && shared)
      new Set([...shared.segments, ...shared.crossing_segments]).forEach((id) =>
        highlightRoad(id, '#c77a00', 'shared-road'),
      )
    closures.bringToFront()
    legend('Crossing review', '#ff9100')
    if (closed.length) legend('Closed road', red)
    if (showPaths && shared) legend('Shared roads', '#c77a00')
    context.hidden = !context.childElementCount
    if (showPaths && result) {
      const trip = [result.origin, result.hospital, result.version.scenario_digest,
        result.version.run_id, result.current.status, result.current.segment_ids.join(','),
        routeBounds.isValid() ? routeBounds.toBBoxString() : ''].join('/')
      if (fit || framedTrip !== trip) {
        framedTrip = trip
        for (const [marker, id] of markers) {
          if (id === result.origin || id === result.hospital) routeBounds.extend(marker.getLatLng())
        }
        if (!fit && closed.length && closed.length <= maxClosureBadges)
          routeBounds.extend(closures.getBounds())
        if (!routeBounds.isValid() || (!fit && downtown.contains(routeBounds))) city()
        else {
          const small = element.clientWidth < 550
          map.fitBounds(routeBounds, {
            paddingTopLeft: small ? [30, 42] : [72, 50],
            paddingBottomRight: small ? [30, 95] : [72, 90],
            maxZoom: fit ? 17 : 15.5,
            animate: false,
          })
        }
      }
    }
    drawDirection()
    labels()
  }
  return {
    focusCrossing,
    drawClosures,
    fitClosures,
    routes,
    city,
    full,
    display,
    inspect,
    clear,
    destroy: () => {
      observer.disconnect()
      map.remove()
    },
  }
}
