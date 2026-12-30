import { routing } from './studyRouting'
import type { components } from './api'

type Inventory = components['schemas']['Inventory']
const selection = routing.event
export const eventYear = selection === 'assam' ? '2016' : selection === 'bengal' ? '2020' : ''

// Keep archived links usable outside the two event workspaces.
export function eventInventory(source: Inventory): Inventory {
  if (!eventYear) return source
  const match = (date: string) => date.startsWith(eventYear + '-')
  const scenes = source.scenes.filter(s => match(s.header.acquired))
  const date = eventYear === '2016' ? '2016-08-12' : '2020-05-25'
  const preferred = scenes.find(s => s.job.state === 'succeeded' && s.header.region === 'full' &&
    s.header.acquired === date && s.header.predictor === 'assam-unet-4-v1' &&
    !s.header.tile?.startsWith('India_'))
  return {
    ...source, acquired: date,
    samples: source.samples.filter(t => match(source.sample_dates[t])),
    scenes: preferred ? [preferred, ...scenes.filter(s => s !== preferred)] : scenes,
  }
}

type SceneMeta = {
  region?: string
  predictor?: string
  acquired?: string
  tile?: string | null
}

let temporaryScene: { studyId: string; sceneId: string; meta?: SceneMeta } | undefined

const keyFor = (studyId: string) => 'floodlens.scene.' + studyId + (eventYear ? '.' + eventYear : '')
const metaKeyFor = (studyId: string) => keyFor(studyId) + '.meta'

export function getActiveScene(studyId: string): string {
  if (studyId.startsWith('custom-'))
    return temporaryScene?.studyId === studyId ? temporaryScene.sceneId : ''
  try {
    return localStorage.getItem(keyFor(studyId)) ?? ''
  } catch {
    return ''
  }
}

export function getActiveSceneMeta(studyId: string): SceneMeta | undefined {
  if (studyId.startsWith('custom-'))
    return temporaryScene?.studyId === studyId ? temporaryScene.meta : undefined
  try {
    const raw = localStorage.getItem(metaKeyFor(studyId))
    return raw ? (JSON.parse(raw) as SceneMeta) : undefined
  } catch {
    return undefined
  }
}

export function setActiveScene(studyId: string, sceneId: string, meta?: SceneMeta): void {
  try {
    if (studyId.startsWith('custom-')) temporaryScene = { studyId, sceneId, meta }
    else {
      localStorage.setItem(keyFor(studyId), sceneId)
      if (meta) localStorage.setItem(metaKeyFor(studyId), JSON.stringify(meta))
    }
  } catch {
    // Ignore storage errors (private browsing / quota).
  }
  window.dispatchEvent(new CustomEvent('floodlens:scene', { detail: { studyId, sceneId } }))
}

export function resolveActiveScene<
  T extends {
    job: { id: string; state: string }
    header?: { region?: string; predictor?: string; acquired?: string; tile?: string | null }
  },
>(studyId: string, scenes: T[], explicit?: string | null): T | undefined {
  const completed = scenes.filter((s) => s.job.state === 'succeeded')
  if (explicit) {
    const matched = completed.find((s) => s.job.id === explicit)
    if (matched) return matched
  }
  const saved = getActiveScene(studyId)
  if (saved) {
    const matched = completed.find((s) => s.job.id === saved)
    if (matched) return matched
  }
  // If a previously saved dynamic scene ID disappeared after a container restart
  // or redeploy, keep the user's selected region instead of silently reverting to full.
  const meta = getActiveSceneMeta(studyId)
  if (meta?.region) {
    const byRegion = completed.filter((s) => s.header?.region === meta.region)
    if (byRegion.length) {
      return (
        byRegion.find(
          (s) =>
            (!meta.predictor || s.header?.predictor === meta.predictor) &&
            (!meta.acquired || s.header?.acquired === meta.acquired) &&
            (!meta.tile || s.header?.tile === meta.tile),
        ) ??
        byRegion.find((s) => !meta.acquired || s.header?.acquired === meta.acquired) ??
        byRegion[0]
      )
    }
  }
  return completed[0]
}
