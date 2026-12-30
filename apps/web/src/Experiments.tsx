import { apiRoot } from './studyRouting'
import {
  fetchJsonWithRetry,
  loadCachedSceneJson,
  peekCachedExperiments,
  peekCachedSceneJson,
  setCachedExperiments,
} from './layerCache'
import { useCallback, useEffect, useState } from 'react'
import {
  ChartNoAxesColumn,
  FlaskConical,
  Info,
  Layers,
  LayoutGrid,
  Play,
  Route,
  Share2,
  Trash2,
} from 'lucide-react'
import type { components } from './api'
import { useRoutingData } from './planner'
import './experiments.css'

type Schema = components['schemas']
type Report = Schema['ReportCard']
type Row = Schema['Row']
type Changes = { recurring: string[], fixed: string[], introduced: string[], newly_unknown: string[], unchanged_correct: number, noncomparable: number }
const url = apiRoot + '/experiments'
const variants = { clean: 'Original', mask: 'Mask 10%', coarse: 'Half resolution', shift: 'Shift 1 pixel' }
const names: Record<string, string> = {
  baseline: 'VV/VH baseline', 'assam-nested-v3': 'U-Net++ v3', 'assam-atrous-v3': 'Atrous v3',
  'assam-unet-4-v1': 'U-Net 4 v1', 'assam-unet-8-v1': 'U-Net 8 v1',
  'assam-unet-4-v2': 'U-Net 4 v2', 'assam-unet-8-v2': 'U-Net 8 v2',
}
const pct = (v: unknown) => typeof v === 'number' ? (100 * v).toFixed(2) + '%' : 'N/A'
const fmt = (v: unknown) => typeof v === 'number' ? v.toLocaleString('en-IN') : 'N/A'
const delta = (v: number | null) => v == null ? 'N/A' : (v > 0 ? '+' : '') + (v * 100).toFixed(2)
const ms = (v?: number | null) => v == null ? '—' : Math.round(v) + ' ms'

async function api<T>(path: string, signal?: AbortSignal, body?: object): Promise<T> {
  return fetchJsonWithRetry<T>(
    url + path,
    body ? { method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } } : {},
    { signal, retries: body ? 0 : 2, timeoutMs: body ? 280000 : 60000 },
  )
}

function ChangesLine({ label, data }: { label: string, data: Changes }) {
  return <p><b>{label}</b> · {data.fixed.length} fixed · {data.introduced.length} new errors · {data.recurring.length} recurring · {data.unchanged_correct} still correct · {data.noncomparable} outside comparison · {data.newly_unknown.length} newly unknown</p>
}

function Details({ row, access }: { row: Row; access: boolean }) {
  const { water, roads, pairs } = row
  const unknown = pairs.unknown_by_reference as Record<string, number>
  const roadUnknown = roads.unknown_by_reference as Record<string, number>
  const common = row.clean_common as { water: { iou: number | null }, roads: { f1: number | null } }
  return <div className="expDetail">
    <h3><ChartNoAxesColumn size={18} aria-hidden="true" />{names[row.model]} · {variants[row.variant as keyof typeof variants]}</h3>
    {row.variant !== 'clean' && <p>On the same comparable cells and roads, original water IoU was {pct(common.water.iou)} and original road F1 was {pct(common.roads.f1)}.</p>}
    <p><b>Water</b> · {fmt(water.tp)} true positives · {fmt(water.fp)} false positives · {fmt(water.fn)} missed water cells · {fmt(water.total)} comparable cells</p>
    <p><b>Roads</b> · {fmt(roads.tp)} true flags · {fmt(roads.fp)} false flags · {fmt(roads.fn)} missed flags · {fmt(roads.total)} jointly assessed · {fmt(roads.predicted_unknown)} unresolved</p>
    <p>Reference flags cover {fmt(roads.reference_positive)} roads. {fmt(roads.reference_negative)} were unflagged and {fmt(roads.reference_unknown)} unresolved. Unknown predictions in these groups were {fmt(roadUnknown.positive)}, {fmt(roadUnknown.negative)} and {fmt(roadUnknown.unknown)} respectively.</p>
    {access && <>
    <p><b>Hospital pairs</b> · {fmt(pairs.reference_positive)} reachable · {fmt(pairs.reference_negative)} disconnected · {fmt(pairs.reference_unknown)} unknown in reference. Predictions unknown in those groups were {unknown.positive}, {unknown.negative} and {unknown.unknown} respectively.</p>
    <p>False access {pct(pairs.false_rate)} ({fmt(pairs.fp)} / {Number(pairs.tn) + Number(pairs.fp)}) · Missed access {pct(pairs.missed_rate)} ({fmt(pairs.fn)} / {Number(pairs.tp) + Number(pairs.fn)}) · {(row.boundary_pairs as string[]).length} pairs with boundary routes</p>
    </>}
    <ChangesLine label="Roads vs original" data={row.roads_changes as Changes} />
    {access && <ChangesLine label="Access vs original" data={row.pairs_changes as Changes} />}
    <ChangesLine label="Roads vs baseline" data={row.roads_vs_baseline as Changes} />
    {access && <ChangesLine label="Access vs baseline" data={row.pairs_vs_baseline as Changes} />}
  </div>
}

function Results({ data, bengal }: { data: Report, bengal: boolean }) {
  const custom = data.views[0]?.tile.startsWith('Custom_')
  const agreement =
    bengal ||
    Boolean(custom) ||
    String((data as { policy?: { version?: string } }).policy?.version ?? '').includes('agreement')
  const [view, switchView] = useState(data.views.length - 1)
  const [kind, change] = useState('clean')
  const [model, pick] = useState('baseline')
  const current = data.views[view]
  const rows = current.results.filter(r => r.variant === kind)
  const selected = rows.find(r => r.model === model) ?? rows[0]
  const regression = data.regression as { mask_identical: boolean, access_identical: boolean, roads_identical: boolean }[] | undefined
  return <>
    <section className="expCard">
      <div className="expBar">
        <div className="expCardTitle">
          <h2><Layers size={19} aria-hidden="true" />Detector Comparison</h2>
          <p>{current.event} · {data.views.length} {custom ? 'whole-area scan' : agreement ? 'whole-area scans' : 'views of one labelled area'} · Seed {data.seed}</p>
        </div>
      </div>
      <div className="expBar expControlsBar">
        <select aria-label="Radar view" value={view} onChange={e => switchView(Number(e.target.value))}>
          {data.views.map((v, i) => <option key={v.tile} value={i}>{v.tile} · {String(v.profile)}</option>)}
        </select>
        <div className="expTabs">{Object.entries(variants).map(([k, label]) =>
          <button key={k} aria-pressed={kind === k} onClick={() => change(k)}>{label}</button>)}</div>
      </div>
      <div className="expStats">
        <div className="expStatCard">
          <span className="expStatIcon"><LayoutGrid size={19} aria-hidden="true" /></span>
          <div><span>{agreement ? 'Reference cells' : 'Labelled cells'}</span><b>{fmt(selected.cells)}</b></div>
        </div>
        <div className="expStatCard expStatExcluded">
          <span className="expStatIcon"><Trash2 size={19} aria-hidden="true" /></span>
          <div><span>Excluded cells</span><b>{fmt(selected.excluded)} · {pct(selected.excluded_share)}</b></div>
        </div>
        <div className="expStatCard">
          <span className="expStatIcon"><Route size={19} aria-hidden="true" /></span>
          <div><span>Roads compared</span><b>{fmt(selected.roads.total)} / {fmt(data.roads)}</b></div>
        </div>
        {data.hospitals > 0 && <div className="expStatCard">
          <span className="expStatIcon"><Share2 size={19} aria-hidden="true" /></span>
          <div><span>Pairs scored</span><b>{fmt(selected.pairs.total)} / {data.pairs}</b></div>
        </div>}
      </div>
      <p className="expInfoLine">
        <Info size={15} aria-hidden="true" />
        <span>{data.hospitals ? `The road network includes ${data.origins} origins and ${data.hospitals} hospital${data.hospitals === 1 ? '' : 's'}.` : 'Only water and road comparisons are shown.'}</span>
      </p>
      <div className="expScroll"><table>
        <thead><tr><th>Detector</th><th>Water IoU</th><th>Δ points</th><th>Precision</th><th>Recall</th><th>Road F1</th><th>Δ points</th><th>Inference</th><th>Pipeline</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.model} className={selected === r ? 'chosen' : ''}>
          <td><button onClick={() => pick(r.model)} aria-pressed={selected === r}>{names[r.model]}</button></td>
          <td><b>{pct(r.water.iou)}</b><span className="expMeterTrack"><span className="expMeter" style={{ width: pct(r.water.iou) }} /></span></td>
          <td>{delta(r.delta.water_iou)}</td><td>{pct(r.water.precision)}</td><td>{pct(r.water.recall)}</td>
          <td>{pct(r.roads.f1)}</td><td>{delta(r.delta.roads_f1)}</td>
          <td>{ms(r.inference_ms)}</td><td>{ms(r.pipeline_ms)}</td>
        </tr>)}</tbody>
      </table></div>
      <p className="expInfoLine">
        <Info size={15} aria-hidden="true" />
        <span>Select a detector for counts. Changes are percentage points against the original on shared coverage. N/A means there is no valid denominator. {data.timing}</span>
      </p>
      <Details row={selected} access={data.pairs > 0} />
      {regression && <p><b>Image replay</b> · {regression.filter(r => r.mask_identical && r.access_identical && r.roads_identical).length} of {regression.length} results matched the saved masks, road scores and access outcomes.</p>}
    </section>
  </>
}

export function Experiments({ bengal, custom, hasHospital }: { bengal: boolean; custom?: string; hasHospital: boolean }) {
  const [index, update] = useState<Schema['Reports'] | undefined>(() =>
    peekCachedExperiments<Schema['Reports']>(),
  )
  const [sending, send] = useState(false)
  const [error, fail] = useState('')
  const id = index?.ids[0] || ''
  const reportState = useRoutingData(
    id,
    useCallback((signal: AbortSignal) => loadCachedSceneJson<Report>('experiments/' + id, signal), [id]),
  )
  const reportValue =
    reportState.value ?? (id ? peekCachedSceneJson<Report>('experiments/' + id) : undefined)
  const report = { ...reportState, value: reportValue }
  const job = index?.current
  const active = job?.state === 'running' || job?.state === 'queued'
  useEffect(() => {
    const ctrl = new AbortController()
    let timer = 0
    const refresh = async () => {
      try {
        const list = await api<Schema['Reports']>('', ctrl.signal)
        if (!ctrl.signal.aborted) {
          setCachedExperiments(list)
          update(list)
          if (list.current && ['running','queued'].includes(list.current.state)) timer = window.setTimeout(refresh, 3000)
        }
      } catch (err) { if (!ctrl.signal.aborted) fail(String(err)) }
    }
    if (!sending) void refresh()
    return () => { ctrl.abort(); clearTimeout(timer) }
  }, [sending])

  async function launch() {
    send(true)
    fail('')
    try {
      await api<Schema['Job']>('', undefined, { seed: 42 })
    } catch (err) { fail(String(err)) } finally { send(false) }
  }
  return <div className="experiments">
    <div className="expBanner">
      <div className="eyebrow">{custom ?? (bengal ? 'Canning, West Bengal / India' : 'Nagaon, Assam / India')}</div>
      <h1>Stress Tests</h1>
      <p>{hasHospital ? 'Run multiple flood and road-closure scenarios to test the robustness of hospital access and route safety.' : 'No hospital found on the mapped road network. Compare water detection and road exposure under changing radar conditions.'}</p>
    </div>
    <div className="expRunActionRow">
      <button className="primary expRunBtn" disabled={active || sending || !index} onClick={() => void launch()}>
        <Play size={16} /> Run comparison
      </button>
    </div>
    {(active || sending) && (
      <p role="status" className="expStatusLine">
        <FlaskConical size={16} />{' '}
        {active
          ? `${job.state} · ${job.progress}% · CPU comparison may take several minutes. You can leave this page.`
          : 'Running comparison across all 7 detectors on CPU… this may take 1–3 minutes. Keep this tab open.'}
      </p>
    )}
    {(error || report.error || job?.state === 'failed') && <p role="alert">{error || report.error || job?.message}</p>}
    {id && report.value ? (
      <Results bengal={bengal} key={id} data={report.value} />
    ) : !sending && !active ? (
      <p>
        {index && !id && custom
          ? 'No comparison has been run yet for this study. Click Run comparison above to evaluate all 7 detectors on CPU.'
          : index && !id
            ? 'Prepare both baseline scenes in Radar and all six local models, then run the comparison.'
            : 'Loading comparison…'}
      </p>
    ) : null}
  </div>
}
