import { afterEach, expect, it } from 'vitest'
import { getActiveScene, resolveActiveScene, setActiveScene } from './activeScene'

afterEach(() => {
  localStorage.clear()
})

it('persists and resolves the active radar scene per study', () => {
  const scenes = [
    { job: { id: 'newest', state: 'succeeded' } },
    { job: { id: 'q1-run', state: 'succeeded' } },
    { job: { id: 'pending', state: 'running' } },
  ]
  expect(resolveActiveScene('nagaon-v1', scenes)?.job.id).toBe('newest')

  let notified = ''
  const listener = (e: Event) => {
    notified = (e as CustomEvent<{ sceneId: string }>).detail.sceneId
  }
  window.addEventListener('floodlens:scene', listener)
  setActiveScene('nagaon-v1', 'q1-run')
  window.removeEventListener('floodlens:scene', listener)

  expect(getActiveScene('nagaon-v1')).toBe('q1-run')
  expect(notified).toBe('q1-run')
  expect(resolveActiveScene('nagaon-v1', scenes)?.job.id).toBe('q1-run')
  expect(resolveActiveScene('nagaon-v1', scenes, 'newest')?.job.id).toBe('newest')
  expect(resolveActiveScene('nagaon-v1', scenes, 'missing')?.job.id).toBe('q1-run')

  // Ignores scenes that have not succeeded yet.
  setActiveScene('nagaon-v1', 'pending')
  expect(resolveActiveScene('nagaon-v1', scenes)?.job.id).toBe('newest')
})

it('keeps a custom scene in memory only for its own session', () => {
  setActiveScene('custom-first', 'run-1')
  expect(getActiveScene('custom-first')).toBe('run-1')
  expect(getActiveScene('custom-next')).toBe('')
  expect(localStorage.length).toBe(0)
})

it('keeps the selected region when a saved scene ID disappears after restart', () => {
  const scenes = [
    { job: { id: 'full-1', state: 'succeeded' }, header: { region: 'full', predictor: 'assam-unet-4-v1', acquired: '2016-08-12', tile: 'Nagaon_20160812' } },
    { job: { id: 'nw-base', state: 'succeeded' }, header: { region: 'nw', predictor: 'baseline', acquired: '2016-08-12', tile: 'Nagaon_20160812' } },
    { job: { id: 'nw-unet', state: 'succeeded' }, header: { region: 'nw', predictor: 'assam-unet-4-v1', acquired: '2016-08-12', tile: 'Nagaon_20160812' } },
  ]
  setActiveScene('nagaon-v1', 'expired-old-nw-id', {
    region: 'nw',
    predictor: 'assam-unet-4-v1',
    acquired: '2016-08-12',
    tile: 'Nagaon_20160812',
  })
  expect(resolveActiveScene('nagaon-v1', scenes)?.job.id).toBe('nw-unet')

  // Even if the exact predictor isn't seeded, preserve the selected quadrant instead of reverting to full.
  setActiveScene('nagaon-v1', 'expired-nested-nw-id', {
    region: 'nw',
    predictor: 'assam-nested-v3',
    acquired: '2016-08-12',
    tile: 'Nagaon_20160812',
  })
  expect(resolveActiveScene('nagaon-v1', scenes)?.header?.region).toBe('nw')
})
