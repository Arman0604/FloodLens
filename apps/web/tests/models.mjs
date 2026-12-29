import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

// Read only. Open an existing comparison rather than creating extra demo jobs.
const url = process.env.FLOODLENS_URL || 'http://127.0.0.1:8000'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 930 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  const path = url + '/api/v1/studies/nagaon-v1/scenes'
  const inventory = await (await page.request.get(path)).json()
  const scene = inventory.scenes.find(
    (s) =>
      s.header.tile === 'India_285297' && s.header.decision_policy && s.job.state === 'succeeded',
  )
  assert.ok(scene, 'Prepare baseline and both learned runs on India_285297 first')
  await page.goto(url + '/#radar')
  const detector = page.getByLabel('Water detector')
  assert.equal(await detector.inputValue(), 'baseline')
  await detector.selectOption('assam-unet-8-v1')
  await page.getByLabel('Scene history').selectOption(scene.job.id)
  const compare = page.locator('.compareModels')
  await compare.getByRole('button', { name: 'assam-unet-8-v1' }).click()
  await compare.locator('tr[aria-current=true]').getByText('assam-unet-8-v1').waitFor()
  assert.equal(await page.getByText('Validation report').count(), 0)
  await compare.locator('tbody tr').nth(2).waitFor()
  for (const { id } of inventory.detectors) {
    if (
      id !== 'baseline' &&
      inventory.scenes.some(
        (s) =>
          s.header.tile === 'India_285297' &&
          s.header.predictor === id &&
          s.job.state === 'succeeded',
      )
    ) {
      await compare.getByRole('button', { name: id, exact: true }).waitFor()
    }
  }
  await page.setViewportSize({ width: 390, height: 844 })
  await compare.getByRole('button', { name: 'assam-unet-4-v1' }).click()
  await compare.locator('tr[aria-current=true]').getByText('assam-unet-4-v1').waitFor()
  await compare.waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await page.getByRole('link', { name: 'Review road impact' }).click()
  await page.getByText('Hospital access preview').waitFor()
  await page
    .locator('.impactControls')
    .getByText(/assam-unet-4-v1/)
    .waitFor()
  await page.route(path, (route) => {
    inventory.detectors[1].available = false
    inventory.detectors[1].problem = 'Missing checkpoint for browser test'
    return route.fulfill({ json: inventory })
  })
  await page.getByRole('link', { name: 'Radar', exact: true }).click()
  await page.getByText('Missing checkpoint for browser test').waitFor()
  assert.ok(await detector.locator('option[value="assam-unet-8-v1"]').isDisabled())
  assert.equal(await detector.inputValue(), 'baseline')
  assert.deepEqual(errors, [])
  console.log(
    'Detector selection, side-by-side results, mobile, Impact and missing weights passed.',
  )
} finally {
  await browser.close()
}
