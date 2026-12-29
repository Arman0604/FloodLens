import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from './App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows loading, retries an unavailable study list, and explains an empty list', async () => {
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
