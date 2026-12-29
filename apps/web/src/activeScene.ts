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

let temporaryScene: { studyId: string; sceneId: string } | undefined

const keyFor = (studyId: string) => 'floodlens.scene.' + studyId + (eventYear ? '.' + eventYear : '')

export function getActiveScene(studyId: string): string {
  if (studyId.startsWith('custom-'))
    return temporaryScene?.studyId === studyId ? temporaryScene.sceneId : ''
  try {
    return localStorage.getItem(keyFor(studyId)) ?? ''
  } catch {
    return ''
  }
}

export function setActiveScene(studyId: string, sceneId: string): void {
  try {
    if (studyId.startsWith('custom-')) temporaryScene = { studyId, sceneId }
    else localStorage.setItem(keyFor(studyId), sceneId)
  } catch {
    // Ignore storage errors (private browsing / quota).
  }
  window.dispatchEvent(new CustomEvent('floodlens:scene', { detail: { studyId, sceneId } }))
}

export function resolveActiveScene<T extends { job: { id: string; state: string } }>(
  studyId: string,
  scenes: T[],
  explicit?: string | null,
): T | undefined {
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
  return completed[0]
}
