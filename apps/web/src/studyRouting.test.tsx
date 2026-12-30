// @vitest-environment-options {"url":"https://floodlens-beryl.vercel.app/?event=bengal#overview"}
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import App from './App'
import { apiRoot, routing, sceneArtifact, studyRouting } from './studyRouting'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.unstubAllGlobals()
})

it('switches study and artifact URLs together on a single hosted origin', () => {
  expect(routing.expected).toBe('canning-v1')
  expect(apiRoot).toBe('/api/bengal/v1')
  expect(sceneArtifact('scan', 'preview.png')).toBe('/api/bengal/v1/scenes/scan/artifacts/preview.png')
  const assam = studyRouting(new URL(routing.studyLink('assam')))
  expect(assam.api).toBe('/api/v1')
  expect(assam.expected).toBe('nagaon-v1')
  expect(assam.studyLink('bengal')).toBe(location.href)
  expect(studyRouting(new URL('https://demo.example:8443/?event=bengal')).api).toBe(apiRoot)
})

it('retains adjacent local demo ports and a custom session return port', () => {
  const base = studyRouting(new URL('http://localhost:8010/#studies'))
  const peer = studyRouting(new URL(base.studyLink('bengal')))
  expect(base.studyLink('bengal')).toBe('http://localhost:8011/?event=bengal#overview')
  expect(peer.api).toBe('/api/v1')
  expect(peer.studyLink('assam')).toBe('http://localhost:8010/?event=assam#overview')
  expect(studyRouting(new URL('http://127.0.0.1:51515/?home=8010')).home.port).toBe('8010')
})

it('routes hosted custom studies through the single-origin custom API prefix', () => {
  const custom = studyRouting(new URL('https://floodlens-beryl.vercel.app/?event=custom-0123456789abcdef01234567#overview'))
  expect(custom.expected).toBe('custom-0123456789abcdef01234567')
  expect(custom.api).toBe('/api/custom/custom-0123456789abcdef01234567/v1')
  expect(custom.studyLink('assam')).toBe('https://floodlens-beryl.vercel.app/?event=assam#overview')
  expect(custom.home.href).toBe('https://floodlens-beryl.vercel.app/')
})

it('rejects a mismatched response instead of reviving a cached Assam study', async () => {
  localStorage.setItem('floodlens.study', 'nagaon-v1')
  const fetch = vi.fn(async () => Response.json([
    { id: 'nagaon-v1', name: 'Nagaon, Assam', geography: { country: 'India' } },
  ]))
  vi.stubGlobal('fetch', fetch)
  render(<App />)
  expect(await screen.findByText('Could not load the selected study.')).toBeDefined()
  expect(fetch).toHaveBeenCalledWith('/api/bengal/v1/studies', expect.anything())
  expect(screen.queryByText('Nagaon, Assam')).toBeNull()
})
