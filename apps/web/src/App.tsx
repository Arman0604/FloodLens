import { apiRoot, routing, studyRouting } from './studyRouting'
import { fetchJsonWithRetry } from './layerCache'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Calendar,
  CheckCircle2,
  Clock,
  Home,
  Layers,
  Map as MapIcon,
  MapPin,
  ArrowLeftRight,
  FlaskConical,
  Satellite,
  MapPinned,
  CircleHelp,
  X,
} from 'lucide-react'
import type { components } from './api'
import { CustomStudy } from './CustomStudy'
import { StudyMap } from './StudyMap'
import { Radar } from './Radar'
import { ImpactPage } from './Impact'
import { Experiments } from './Experiments'
import { eventYear } from './activeScene'
import './landing.css'
import './study-dashboard.css'

type Schema = components['schemas']
export type Study = Schema['Study']
async function studiesList(): Promise<Study[]> {
  return fetchJsonWithRetry<Study[]>(
    apiRoot + '/studies',
    {},
    { retries: 2, timeoutMs: routing.local ? 12000 : 45000 },
  )
}

function Dialog({
  title,
  close,
  children,
}: {
  title: string
  close: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog
      ref={ref}
      onClose={close}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <article>
        <div className="row">
          <h2>{title}</h2>
          <button aria-label="Close" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </article>
    </dialog>
  )
}

function Overview({ study }: { study: Study }) {
  return (
    <div className="studyOverview">
      <div className="studyBanner">
        <div className="eyebrow">Impact analysis · {eventYear || study.geography?.radar_date}</div>
        <h1>Road Network Impact &amp; Route Planning</h1>
        <p>Compare routes and see how radar observations and road closures affect access.</p>
      </div>
      {!study.hospitals.length && <p className="noHospital">No hospital found on the mapped road network. You can still compare routes between places.</p>}
      {study.geography && <StudyMap study={study} geo={study.geography} />}
    </div>
  )
}

const events = [
  {
    id: 'assam',
    name: 'Nagaon, Assam',
    date: '12 August 2016',
    sensor: 'Sentinel-1',
    status: 'Ready',
    ready: true,
    action: 'Open study',
    image: '/study-nagaon.webp',
  },
  {
    id: 'bengal',
    name: 'Canning, West Bengal',
    date: '25 & 31 May 2020 · Cyclone Amphan',
    sensor: 'Sentinel-1',
    status: 'Ready',
    ready: true,
    action: 'Open study',
    image: '/study-west-bengal.webp',
  },
]

function HeroLanding() {
  return (
    <div className="heroLanding">
      <div className="heroContent">
        <img
          className="heroLogo"
          src="/floodlens-logo.png"
          alt="FloodLens"
          width={248}
          height={222}
        />
        <h1>
          See the flood.
          <br />
          Plan the way forward.
        </h1>
        <a className="heroCta" href="#studies">
          Get Started <ArrowRight size={22} strokeWidth={2.4} aria-hidden="true" />
        </a>
      </div>
    </div>
  )
}

function Landing({ bengal }: { bengal: boolean }) {
  const { home, studyLink } = studyRouting(new URL(location.href), bengal)
  const port = Number(home.port)
  return (
    <div className="studyPage">
      <header className="studyHeader">
        <div className="studyHeaderInner">
          <a className="studyBrand" href="/">
            <img src="/floodlens-mark.png" width="34" height="34" alt="" />
            <span>FloodLens</span>
          </a>
          <a className="studyBack" href="/">
            <ArrowLeft size={16} aria-hidden="true" />
            <span>Back to home</span>
          </a>
        </div>
      </header>
      <main className="studyMain">
        <div className="studyTitle">
          <h1>Choose your study area</h1>
          <p>Open a historical flood study or upload radar imagery to explore a new area.</p>
        </div>
        <div className="studyGrid">
          <section className="studyPanel" aria-label="Historical studies">
            <div className="studyPanelHead studyPanelHeadNavy">
              <Layers size={20} strokeWidth={2.1} aria-hidden="true" />
              <h2>Historical studies</h2>
            </div>
            <div className="studyPanelBody">
              {events.map((event) => {
                const url = studyLink(event.id)
                return (
                  <article className="studyCard" key={event.id}>
                    <img className="studyCardImg" src={event.image} alt={event.name} />
                    <div className="studyCardInfo">
                      <h3>{event.name}</h3>
                      <div className="studyMeta">
                        <Calendar size={15} aria-hidden="true" />
                        <span>{event.date}</span>
                      </div>
                      {event.sensor && (
                        <div className="studyMeta">
                          <Layers size={15} aria-hidden="true" />
                          <span>{event.sensor}</span>
                        </div>
                      )}
                      <span
                        className={
                          'studyStatus ' + (event.ready ? 'studyStatusReady' : 'studyStatusPlanned')
                        }
                      >
                        {event.ready ? (
                          <CheckCircle2 size={14} aria-hidden="true" />
                        ) : (
                          <Clock size={14} aria-hidden="true" />
                        )}
                        {event.status}
                      </span>
                      <a
                        className={
                          'studyCardBtn ' + (event.ready ? 'studyCardBtnPrimary' : 'studyCardBtnOutline')
                        }
                        href={url}
                      >
                        <span>{event.action}</span>
                        {event.ready && <ArrowRight size={17} strokeWidth={2.2} aria-hidden="true" />}
                      </a>
                    </div>
                  </article>
                )
              })}
            </div>
          </section>

          <CustomStudy homePort={port} />
        </div>
      </main>
    </div>
  )
}

export default function App() {
  const [studies, setStudies] = useState<Study[]>()
  const [id, setId] = useState(() => localStorage.getItem('floodlens.study') ?? '')
  const [failure, setFailure] = useState(false)
  const [retry, setRetry] = useState(0)
  const [guide, setGuide] = useState(false)
  const [page, setPage] = useState(location.hash)
  useEffect(() => {
    const navigate = () => setPage(location.hash)
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])
  useEffect(() => {
    let current = true
    setFailure(false)
    studiesList()
      .then((data) => {
        if (!current) return
        const eligible = data.filter((s) => !s.synthetic && (s.geography?.country === 'India' || s.id.startsWith('custom-')))
        if (routing.expected) {
          const match = eligible.find(s => s.id === routing.expected)
          if (!match) throw new Error('The API returned a different study.')
          setStudies([match])
          setId(match.id)
          return
        }
        setStudies(eligible)
        if (eligible[0]?.id.startsWith('custom-')) {
          setId(eligible[0].id)
          return
        }
        const saved = localStorage.getItem('floodlens.study')
        if (!eligible.some((s) => s.id === saved)) {
          const fallback = eligible.find((s) => s.id === 'nagaon-v1') ?? eligible[0]
          if (fallback) localStorage.setItem('floodlens.study', fallback.id)
          else localStorage.removeItem('floodlens.study')
          setId(fallback?.id ?? '')
        }
      })
      .catch(() => {
        if (current) setFailure(true)
      })
    return () => {
      current = false
    }
  }, [retry])
  const study =
    studies?.find((s) => s.id === id) ?? studies?.find((s) => s.id === 'nagaon-v1') ?? studies?.[0]
  const bengal = study?.id === 'canning-v1'
  const custom = study?.id.startsWith('custom-') ?? false
  useEffect(() => {
    if (!custom || !study) return
    const path = apiRoot + '/session/' + study.id
    const renew = () => { void fetch(path, { method: 'POST' }).catch(() => {}) }
    const leave = () => navigator.sendBeacon(path + '?leave=1')
    renew()
    const timer = window.setInterval(renew, 15000)
    window.addEventListener('pagehide', leave)
    window.addEventListener('pageshow', renew)
    return () => {
      clearInterval(timer)
      window.removeEventListener('pagehide', leave)
      window.removeEventListener('pageshow', renew)
    }
  }, [custom, study])
  if (!custom && !page && !routing.expected && !failure && (studies === undefined || study)) {
    return <HeroLanding />
  }
  if (
    !custom &&
    page === '#studies' &&
    !routing.expected &&
    !failure &&
    (studies === undefined || study)
  ) {
    return <Landing bengal={bengal} />
  }
  const { home } = studyRouting(new URL(location.href), bengal)
  const enabled = study?.id === 'nagaon-v1' || bengal || custom
  const radarPage = page === '#radar' && enabled
  const impactPage = page.split('?')[0] === '#impact' && enabled
  const experimentsPage = page === '#experiments' && enabled
  return (
    <>
      <header className="studyDashHeader">
        <div className="wrap bar">
          <a className="brand" href={home.href}>
            <img src="/floodlens-mark.png" width="34" height="34" alt="" />
            FloodLens
          </a>
          <nav>
            <a href={home.href}>
              <Home />
              Home
            </a>
            <a
              href="#overview"
              aria-current={!radarPage && !impactPage && !experimentsPage ? 'page' : undefined}
            >
              <MapIcon />
              Study Map
            </a>
            {enabled && (
              <a href="#radar" aria-current={radarPage ? 'page' : undefined}>
                <Satellite />
                Radar
              </a>
            )}
            {enabled && (
              <a href="#impact" aria-current={impactPage ? 'page' : undefined}>
                <MapPinned />
                Impact
              </a>
            )}
            {enabled && (
              <a href="#experiments" aria-current={experimentsPage ? 'page' : undefined}>
                <FlaskConical />
                Stress Tests
              </a>
            )}
          </nav>
          {studies && studies.length > 1 ? (
            <select
              className="studyChoice"
              aria-label="Study"
              value={study?.id}
              onChange={(e) => {
                localStorage.setItem('floodlens.study', e.target.value)
                setId(e.target.value)
              }}
            >
              {studies.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          ) : (
            study && (
              <span className="studyHeaderPill">
                <MapPin size={15} aria-hidden="true" />
                {study.name}
              </span>
            )
          )}
          <a className="switchEvent" href={home.href + "#studies"} aria-label="Switch study">
            <ArrowLeftRight size={16} />
            <span>Switch Study</span>
          </a>
          <button aria-label="Study guide" onClick={() => setGuide(true)}>
            <CircleHelp size={20} />
          </button>
        </div>
      </header>
      <main className="wrap">
        {failure ? (
          <section className="empty" role="alert">
            {routing.expected ? 'Could not load the selected study.' : 'Could not load studies.'}{' '}
            <button onClick={() => setRetry((n) => n + 1)}>Retry</button>
            {routing.expected && <a href={home.href + '#studies'}>Switch study</a>}
          </section>
        ) : !studies ? (
          <section className="empty">Loading studies…</section>
        ) : study && experimentsPage ? (
          <Experiments bengal={bengal} custom={custom ? study.name : undefined} hasHospital={!!study.hospitals.length} />
        ) : study && impactPage ? (
          <ImpactPage
            study={study}
            initial={new URLSearchParams(page.split('?')[1]).get('scene')}
          />
        ) : study && radarPage ? (
          <Radar key={study.id} study={study} />
        ) : study ? (
          <Overview key={study.id + page} study={study} />
        ) : (
          <section className="empty">No studies available. Start the demo to load a study.</section>
        )}
      </main>
      {guide && (
        <Dialog title="Study guide" close={() => setGuide(false)}>
          {custom ? <p>{study?.name} · {study?.geography?.radar_date}. The radar and pre-flood reference come from your upload. Road and hospital locations use OpenStreetMap from {study?.geography?.snapshot}. Hospital points are approximate. Local water accuracy is unverified.</p> : <>
          <p>
            Explore {study?.name ?? 'Nagaon, Assam'}, India using a saved OpenStreetMap extract.
            Select a road, building or place to see its source and identifier.
          </p>
          <p>
            Green shading shows trees, shrubs, grass, crops and vegetated wetlands. The vegetation
            layer is cropped and simplified from{' '}
            <a
              className="sourceLink"
              href="https://doi.org/10.5281/zenodo.7254221"
              target="_blank"
              rel="noreferrer"
            >
              ESA WorldCover 2021 v200, Zanaga et al.
            </a>{' '}
            (
            <a
              className="sourceLink"
              href="https://creativecommons.org/licenses/by/4.0/"
              target="_blank"
              rel="noreferrer"
            >
              CC BY 4.0
            </a>
            ).
          </p>
          <p>
            {bengal
              ? 'Canning Sub-Divisional Hospital uses the center of its mapped grounds. The 7 and 19 May radar scans provide the pre-cyclone reference for 25 and 31 May 2020. Models trained in Assam have no local accuracy estimate here.'
              : 'B.P. Civil Hospital uses a mapped location as an entrance proxy. The original partial tiles miss the hospital.'}
            {' '}Roads are from a later OpenStreetMap snapshot. Historical road conditions and entrances are unverified.
          </p>
          </>}
          <p>
            Choose any two places or swap their order. A link closure blocks a specific road in both
            directions. Select a road for a manual change or reset to reopen all roads.
          </p>
          <p>
            The shortest route compares road distance, including possible radar exposure. Trips prefer routes without self-crossings.
            At an underpass or flyover, a road can
            pass beneath another road without a connecting turn. All trips require a mapped bridge
            or tunnel across waterways. Flood-aware routes always avoid flagged links. Safest path requires
            radar coverage along the entire route and excludes all detected water. Only mapped
            bridges or tunnels may span waterways or prior water. Among eligible roads it prefers
            better reference coverage, then shorter distance. If no dry path qualifies, the map
            compares fully scanned routes by total length overlapping radar or prior water,
            then distance. Blue dots mark unaffected roads and red marks entire road segments
            with any overlap. This comparison respects closures.
            Historical radar cannot
            establish safe passage.
          </p>
        </Dialog>
      )}
    </>
  )
}
