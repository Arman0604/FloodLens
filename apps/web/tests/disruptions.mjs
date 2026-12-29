import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

// This creates snapshots. Only run against a disposable demo with a prepared Nagaon scene.
const url = process.env.FLOODLENS_TEST_URL
assert.ok(url, 'Point FLOODLENS_TEST_URL at a disposable instance')
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 930 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(url + '/#impact')
  const panel = page.locator('details.disruptions')
  await panel.locator(':scope > summary').click()
  await panel.getByLabel('Maximum scenarios').fill('4')
  await panel.getByRole('button', { name: 'Generate and save' }).click()
  const table = panel.locator('.disruptionCompare tbody')
  await table.waitFor()
  const first = await table.innerText()
  await panel.locator('.disruptionList button').nth(1).click()
  await table.waitFor()
  assert.notEqual(await table.innerText(), first)
  assert.equal(await panel.locator('.disruptionList button').count(), 4)
  assert.equal(await panel.locator('.disruptionDetails tbody tr').count(), 4)
  assert.ok((await panel.locator('[aria-pressed=true] code').count()) > 0)
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    panel.getByRole('link', { name: 'Export JSON' }).click(),
  ])
  const file = await download.path()
  await page.reload()
  if (!(await panel.evaluate((el) => el.open))) await panel.locator(':scope > summary').click()
  const response = page.waitForResponse((r) =>
    new URL(r.url()).pathname.endsWith('/disruptions/replay'),
  )
  await panel.locator('input[type=file]').setInputFiles(file)
  assert.equal((await response).status(), 200)
  await table.waitFor()
  assert.equal(await panel.getByLabel('Maximum scenarios').inputValue(), '4')
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await panel.getByRole('button', { name: 'Edit a new copy' }).click()
  await page.waitForURL(/#overview\?scenario=s-/)
  const child = new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('scenario')
  const record = await (await page.request.get(url + '/api/v1/scenarios/' + child)).json()
  assert.equal(record.action, 'save')
  assert.match(record.parent_id, /^g-/)
  assert.deepEqual(errors, [])
  console.log('Generation, comparison, offline JSON replay, mobile and manual copy passed.')
} finally {
  await browser.close()
}
