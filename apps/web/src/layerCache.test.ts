import { afterEach, expect, it, vi } from 'vitest'
import { fetchJsonWithRetry } from './layerCache'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('retries transient Failed to fetch and 503 errors before succeeding', async () => {
  let calls = 0
  vi.stubGlobal('fetch', async () => {
    calls += 1
    if (calls === 1) throw new TypeError('Failed to fetch')
    if (calls === 2) return new Response('<html>503</html>', { status: 503 })
    return Response.json({ ok: true })
  })
  const result = await fetchJsonWithRetry<{ ok: boolean }>('/api/v1/test', {}, { retries: 2 })
  expect(result.ok).toBe(true)
  expect(calls).toBe(3)
})

it('does not retry 404 responses or aborted requests', async () => {
  let calls = 0
  vi.stubGlobal('fetch', async () => {
    calls += 1
    return Response.json({ message: 'Not found.' }, { status: 404 })
  })
  await expect(fetchJsonWithRetry('/api/v1/missing', {}, { retries: 2 })).rejects.toThrow(
    'Not found.',
  )
  expect(calls).toBe(1)

  const ctrl = new AbortController()
  ctrl.abort()
  await expect(
    fetchJsonWithRetry('/api/v1/aborted', {}, { retries: 2, signal: ctrl.signal }),
  ).rejects.toThrow()
  expect(calls).toBe(1)
})
