import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'

const url = process.env.FLOODLENS_URL || 'http://127.0.0.1:8000'
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
  headless: true,
})
try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 950 } })
  const failures = []
  page.on('pageerror', (e) => failures.push(e.message))
  await page.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === new URL(url).origin) return route.continue()
    failures.push(route.request().url())
    return route.abort()
  })
  const shot = async (name) => {
    if (process.env.FLOODLENS_SCREENSHOTS)
      await page.screenshot({
        path: process.env.FLOODLENS_SCREENSHOTS + '/' + name + '.png',
        fullPage: true,
      })
  }
  await page.goto(url)
  await page.getByRole('link', { name: 'Radar' }).click()
  const source = page.getByLabel('Radar source')
  await source.selectOption('India_285297')
  const submit = page.getByRole('button', { name: 'Validate and run' })
  await submit.click()
  await page.getByRole('link', { name: 'Review road impact' }).waitFor()
  await page.locator('.waterPreview').waitFor()
  await page.waitForFunction(() => document.querySelector('.waterPreview')?.naturalWidth === 900)
  await shot('radar')
  assert.equal(await page.getByText('Validation report').count(), 0)
  if (await source.locator('option[value="Nagaon_20220618"]').count()) {
    await source.selectOption('Nagaon_20220618')
    assert.equal(await page.getByLabel('Acquisition date').inputValue(), '2022-06-18')
    await submit.click()
    await page.getByRole('link', { name: 'Review road impact' }).waitFor()
    await page.waitForFunction(() => document.querySelector('.waterPreview')?.naturalWidth === 900)
    await shot('radar-expanded')
  }
  await source.selectOption('')
  const input = page.locator('input[type=file]')
  await input.setInputFiles({
    name: 'invalid.tif',
    mimeType: 'image/tiff',
    buffer: Buffer.from('invalid'),
  })
  await submit.click()
  await page
    .getByRole('alert')
    .filter({ hasText: /georeferenced GeoTIFF/ })
    .waitFor()
  await input.setInputFiles(
    fileURLToPath(new URL('../../../data/raw/India_627783_S1Weak.tif', import.meta.url)),
  )
  await submit.click()
  await page.locator('.waterPreview').waitFor()
  assert.equal(await page.getByText(/Water IoU/).count(), 0)
  await page.reload()
  await page.locator('.waterPreview').waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForFunction(() => document.querySelector('.radarMap')?.clientWidth < 500)
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await shot('radar-mobile')
  await page.getByRole('link', { name: 'Study map' }).click()
  await page.locator('path.route-current').waitFor()
  assert.deepEqual(failures, [])
  console.log(
    'Radar sample, preview, invalid file, unlabelled upload, reload, mobile, and unchanged route passed.',
  )
} finally {
  await browser.close()
}
