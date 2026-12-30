import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from './App'

afterEach(() => {
  cleanup()
  window.location.hash = ''
  vi.unstubAllGlobals()
})

it('renders the landing page directly on the root route without flashing Study Map', () => {
  vi.stubGlobal('fetch', () => new Promise<Response>(() => {}))
  render(<App />)
  expect(screen.getByText(/Get Started/)).toBeDefined()
  expect(screen.queryByText(/Loading studies/)).toBeNull()
})

it('shows loading, retries an unavailable study list, and explains an empty list', async () => {
  window.location.hash = '#overview'
  let available = false
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.endsWith('health')) return Response.json({ status: 'ok' })
    if (!available) throw new Error('offline')
    return Response.json([])
  })
  render(<App />)
  expect(screen.getByText(/Loading studies/)).toBeDefined()
  await screen.findByRole('alert')
  available = true
  fireEvent.click(screen.getByText('Retry'))
  expect(await screen.findByText(/No studies available/)).toBeDefined()
})
