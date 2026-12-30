import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import type { components } from './api'
import { Disruptions } from './Disruptions'

type Bundle = components['schemas']['Bundle']
type Parent = components['schemas']['Summary']

const parent: Parent = {
  id: 'open',
  label: 'No closures',
  closed: [],
  closed_units: [],
  parent_id: null,
  created_at: null,
  action: 'preset',
  unit: null,
  run_id: null,
  radius_m: null,
  scenario_digest: 'a'.repeat(64),
  graph_sha256: 'b'.repeat(64),
  study_version: 'nagaon-v1',
  policy_version: 'policy-v1',
  unknown_policy: 'include',
  seed: null,
  requested_units: [],
  region: null,
}

const bundle: Bundle = {
  created_at: '2026-12-30T03:00:00Z',
  version: 'nagaon-route-boundary-v3',
  warning: 'Decision support only.',
  study_version: 'nagaon-v1',
  study_digest: 'c'.repeat(64),
  run_id: 'scene-nw-1',
  detector: 'assam-unet-4-v1',
  evidence_sha256: 'd'.repeat(64),
  parameters: {
    parent_id: 'open',
    parent_digest: 'a'.repeat(64),
    graph_sha256: 'b'.repeat(64),
    radius_m: 500,
    seed: 42,
    limit: 6,
  },
  routing_policy: 'policy-v1',
  coverage_policy: 'cov-v1',
  pre_existing: ['pre-road'],
  baseline: {
    o1: { name: 'Daccapatty', distance_m: 1000, connected_to_anchor: true },
    o2: { name: 'Mission Market', distance_m: 1200, connected_to_anchor: true },
  },
  candidates: ['r1'],
  review_crossings: [],
  assets: { 'prepared/nagaon-v1/roads.graphml': 'b'.repeat(64), 'new_water.tif': 'e'.repeat(64) },
  scenarios: [
    {
      scenario_id: 'g-ephemeral-123',
      scenario_digest: 'f'.repeat(64),
      selected: ['r1'],
      added_segments: ['r1'],
      reachable: 2,
      lost: [],
      isolated: [],
      access: {
        o1: { name: 'Daccapatty', distance_m: 1250, connected_to_anchor: true },
        o2: { name: 'Mission Market', distance_m: 1000, connected_to_anchor: true },
      },
      reopenings: [{ unit: 'r1', gain: 0, origins: [] }],
    },
  ],
  explanation: null,
  checksum: '1'.repeat(64),
}

afterEach(() => {
  cleanup()
  location.hash = ''
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('renders generated access changes in memory without fetching ephemeral scenario IDs and saves from the preset parent', async () => {
  const calls: Array<{ url: string; body?: string }> = []
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push({ url: String(url), body: init?.body ? String(init.body) : undefined })
    if (String(url).includes('/generate?planner=true')) {
      return Response.json(bundle)
    }
    if (String(url).endsWith('/scenarios')) {
      return Response.json({ ...parent, id: 's-saved-1' }, { status: 201 })
    }
    throw new Error('Unexpected fetch: ' + url)
  })

  render(
    <Disruptions
      scene="scene-nw-1"
      parent={parent}
      names={{ o1: 'Daccapatty', o2: 'Mission Market' }}
      region="nw"
      regionLabel="North-West (Q1)"
      originRegions={{ o1: 'nw', o2: 'nw', o3: 'ne' }}
    />,
  )

  fireEvent.click(screen.getByText('Generate Disruption Scenarios'))
  fireEvent.click(screen.getByRole('button', { name: 'Generate and Save' }))

  const table = await screen.findByRole('table')
  expect(within(table).getByText('Daccapatty')).toBeDefined()
  expect(within(table).getByText('+250 m')).toBeDefined()
  expect(within(table).getByText('-200 m')).toBeDefined()
  expect(screen.queryByText(/\+-200 m/)).toBeNull()
  expect(screen.getByText('Changed routes from Daccapatty, Mission Market.')).toBeDefined()
  expect(calls.some((c) => c.url.includes('g-ephemeral-123'))).toBe(false)

  // Saving a copy must snapshot from the immutable preset parent, never from g-ephemeral-123.
  fireEvent.click(screen.getByRole('button', { name: 'Edit a new copy' }))
  await vi.waitFor(() =>
    expect(location.hash).toBe('#overview?scenario=s-saved-1&scene=scene-nw-1'),
  )
  const saveCall = calls.find((c) => c.url.endsWith('/scenarios'))!
  expect(JSON.parse(saveCall.body!)).toMatchObject({
    parent_id: 'open',
    parent_digest: parent.scenario_digest,
    action: 'snapshot',
    closed_units: ['pre-road', 'r1'],
  })

  // Open map must also save from the immutable preset parent and pass the changed origin.
  fireEvent.click(screen.getByRole('button', { name: 'Open map' }))
  await vi.waitFor(() =>
    expect(location.hash).toBe('#overview?scenario=s-saved-1&scene=scene-nw-1&origin=o1'),
  )
  expect(calls.filter((c) => c.url.includes('g-ephemeral-123'))).toHaveLength(0)
})

it('exports JSON client-side and validates invalid replay bundles cleanly', async () => {
  const createObjectURL = vi.fn(() => 'blob:mock-export')
  const revokeObjectURL = vi.fn()
  Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })
  Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true })
  const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

  vi.stubGlobal('fetch', async (url: string) => {
    if (String(url).includes('/generate?planner=true')) return Response.json(bundle)
    throw new Error('Unexpected fetch: ' + url)
  })

  render(
    <Disruptions
      scene="scene-nw-1"
      parent={parent}
      names={{ o1: 'Daccapatty', o2: 'Mission Market' }}
      region="nw"
      regionLabel="North-West (Q1)"
      originRegions={{ o1: 'nw', o2: 'nw' }}
    />,
  )

  fireEvent.click(screen.getByText('Generate Disruption Scenarios'))
  fireEvent.click(screen.getByRole('button', { name: 'Generate and Save' }))
  await screen.findByRole('table')

  fireEvent.click(screen.getByRole('button', { name: 'Export JSON' }))
  expect(createObjectURL).toHaveBeenCalledTimes(1)
  expect(clickSpy).toHaveBeenCalledTimes(1)

  const fileInput = screen.getByLabelText('Replay bundle') as HTMLInputElement
  const makeJsonFile = (content: string, name: string) =>
    Object.assign(new File([content], name, { type: 'application/json' }), {
      text: async () => content,
    })

  fireEvent.change(fileInput, {
    target: { files: [makeJsonFile('{not valid', 'broken.json')] },
  })
  expect((await screen.findByRole('alert')).textContent).toBe('The selected file is not valid JSON.')

  fireEvent.change(fileInput, {
    target: {
      files: [
        makeJsonFile(
          JSON.stringify({ ...bundle, study_version: 'canning-v1' }),
          'other-study.json',
        ),
      ],
    },
  })
  expect((await screen.findByRole('alert')).textContent).toBe(
    'Choose a disruption bundle for this study.',
  )

  fireEvent.change(fileInput, {
    target: {
      files: [
        makeJsonFile(
          JSON.stringify({ ...bundle, parameters: { ...bundle.parameters, parent_id: 'detour' } }),
          'wrong-parent.json',
        ),
      ],
    },
  })
  expect((await screen.findByRole('alert')).textContent).toBe(
    'Select the original starting scenario before replaying this bundle.',
  )
})