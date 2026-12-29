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
