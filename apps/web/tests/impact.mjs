// Run only against a disposable study with Phase 5.1 data. Saves a test scenario.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = process.env.FLOODLENS_URL
assert.ok(url, 'Set FLOODLENS_URL to a disposable demo with local samples')
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
  headless: true,
})
try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 920 } })
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  await page.route('**/*', (route) =>
    new URL(route.request().url()).origin === new URL(url).origin
      ? route.continue()
      : route.abort(),
  )
  const scenes = url + '/api/v1/studies/nagaon-v1/scenes'
  async function sample(tile) {
    const inv = await (await page.request.get(scenes)).json()
    const old = inv.scenes.find((s) => s.header.tile === tile && s.job.state === 'succeeded')
    if (old) return old.job.id
    let job = await (
      await page.request.post(scenes, {
        multipart: { sample: tile, acquired: inv.sample_dates[tile] },
      })
    ).json()
    for (let i = 0; i < 90 && job.state !== 'succeeded'; i++) {
      assert.notEqual(job.state, 'failed')
      await page.waitForTimeout(500)
      job = await (await page.request.get(url + '/api/v1/jobs/' + job.id)).json()
    }
    assert.equal(job.state, 'succeeded')
    return job.id
  }
  async function shot(name) {
    if (process.env.FLOODLENS_SCREENSHOTS)
      await page.screenshot({
        path: process.env.FLOODLENS_SCREENSHOTS + '/' + name + '.png',
        fullPage: true,
      })
  }
  const partial = await sample('India_285297')
  const full = await sample('Nagaon_20220618')
  await page.goto(url + '/#impact?scene=' + partial)
  await page.getByText('Uncertain', { exact: true }).first().waitFor()
  assert.equal(await page.locator('td.uncertain').count(), 4)
  const apply = page.getByRole('button', { name: 'Apply as new scenario' })
  assert.ok(await apply.isDisabled())
  await page.getByLabel('Radar scene').selectOption(full)
  await page.getByText(/94 proposed/).waitFor()
  await page.locator('.impactMap canvas').waitFor()
  await shot('impact')
  const segment = page.getByLabel('Physical segment')
  await segment.selectOption({ index: 1 })
  await page.getByLabel('Leave this candidate open').check()
  await page.getByText(/93 proposed/).waitFor()
  await page.getByLabel('Show roads').selectOption('review')
  await segment.selectOption({ index: 1 })
  await page.getByLabel(/I reviewed this crossing/).check()
  await page.getByText(/94 proposed .*2 manual changes/).waitFor()
  await apply.click()
  await page.getByText('Simulation saved').waitFor()
  await page.getByRole('link', { name: 'Open saved map' }).click()
  await page
    .getByText(/94 closed · Saved/)
    .first()
    .waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(url + '/#impact?scene=' + full)
  await page.getByLabel('Minimum exposure').selectOption('40')
  await page.getByText('Hospital access preview').waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await shot('impact-mobile')
  assert.deepEqual(errors, [])
  console.log(
    'Partial access, overlay, crossing override, snapshot, study map and mobile comparison passed.',
  )
} finally {
  await browser.close()
}
