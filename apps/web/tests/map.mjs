import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'

const url = process.env.FLOODLENS_URL || 'http://127.0.0.1:8000'
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
  headless: true,
})
try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 955 } })
  page.setDefaultTimeout(15000)
  const external = [],
    errors = []
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.error(e.message)
  })
  await page.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === new URL(url).origin) return route.continue()
    external.push(route.request().url())
    return route.abort()
  })
  await page.addInitScript(() => localStorage.setItem('floodlens.study', 'toy-v1'))
  const studiesResponse = page.waitForResponse(url + '/api/v1/studies')
  await page.goto(url)
  const studies = await (await studiesResponse).json()
  assert.ok(studies.every((s) => !s.synthetic && s.geography?.country === 'India'))
  await page.getByRole('heading', { name: 'Nagaon, Assam', exact: true }).waitFor()
  assert.equal(await page.evaluate(() => localStorage.getItem('floodlens.study')), 'nagaon-v1')
  assert.equal(await page.locator('option[value="toy-v1"]').count(), 0)
  const coverage = await (
    await page.request.get(url + '/api/v1/studies/nagaon-v1/layers/coverage')
  ).json()
  assert.deepEqual(coverage.features.map((f) => f.id).sort(), [
    'India_285297',
    'India_3227107',
    'India_5575237',
    'India_627783',
  ])
  const sw = (name) => page.getByRole('switch', { name, exact: true })
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.locator('.pin.hospitals').waitFor()
  await page.evaluate(() => document.fonts.ready)
  async function shot(name) {
    if (process.env.FLOODLENS_SCREENSHOTS) {
      await page.screenshot({
        path: process.env.FLOODLENS_SCREENSHOTS + '/' + name + '.png',
        fullPage: true,
      })
    }
  }
  const scenario = page.getByRole('combobox', { name: 'Scenario' })
  const current = page.locator('path.route-current')
  await current.waitFor()
  const source = page.getByRole('combobox', { name: 'Source', exact: true })
  const destination = page.getByRole('combobox', { name: 'Destination', exact: true })
  assert.equal(await source.locator('option').count(), 5)
  assert.equal(await destination.locator('option').count(), 5)
  assert.equal(await scenario.locator('option').count(), 6)
  assert.equal(await page.locator('.pin').count(), 5)
  await page.locator('.scoreRow').nth(4).waitFor()
  assert.equal(await page.locator('.scoreRow').count(), 5)
  assert.equal(await page.getByText(/Saved history|Jobs|API online|Synthetic evidence/).count(), 0)
  await shot('routes')
  await button('Swap source and destination').click()
  assert.equal(await source.inputValue(), 'n7153255125')
  await source.selectOption({ label: 'Mission Market' })
  await page.locator('.current').getByText('853.8 m').waitFor()
  await button('Swap source and destination').click()
  await page.locator('.current').getByText('857.7 m').waitFor()
  await destination.selectOption({ label: 'B.P. Civil Hospital' })
  await page.locator('.current').getByText('796.8 m').waitFor()
  if (process.env.FLOODLENS_EDIT_TESTS === '1') {
    await page.locator('.locateRoad').first().click()
    await button('Close road segment').click()
    await page.locator('.current').getByText('Disconnected by simulated closures').waitFor()
    await page.locator('.benefit b').waitFor()
    assert.equal(await page.locator('.benefit b').innerText(), '4')
    await button('Undo').click()
    await current.waitFor()
    assert.equal(await scenario.inputValue(), 'open')
  }
  await page.route('**/scenarios/detour/routes?*', (route) => route.fulfill({ status: 503 }), {
    times: 1,
  })
  await scenario.selectOption('detour')
  await page.getByRole('alert').filter({ hasText: 'Could not load route data.' }).waitFor()
  assert.equal(await current.count(), 0)
  // Closures must stay visible even while route computation is unavailable.
  const closure = page.locator('.closurePin')
  await closure.waitFor()
  await button('Retry').click()
  await page.getByText('+41.3 m vs baseline', { exact: true }).waitFor()
  await page.locator('path.closed-road').waitFor()
  await scenario.selectOption('open')
  await current.waitFor()
  assert.equal(await closure.count(), 0)
  assert.equal(await page.locator('path.closed-road').count(), 0)
  if (await page.locator('path.route-flood_aware').count()) {
    await page.getByLabel('Check independent backup').check()
    await page.getByText('No independent backup for this route.').waitFor()
    await page.getByLabel(/Avoid nearby flooding/).check()
    await page
      .getByText(/in band/)
      .first()
      .waitFor()
    await page.locator('path.route-detour').waitFor()
    await page.getByText('Shared roads and crossings').click()
    await button('Highlight shared roads').first().click()
    await page.locator('path.shared-road').first().waitFor()
    await button('Hide shared roads').click()
  }
  await scenario.selectOption('approach')
  await page.locator('.current').getByText('Disconnected by simulated closures').waitFor()
  assert.equal(await page.locator('path[class*="route-"]').count(), 0)
  await page.getByText(/4 lost last hospital/).waitFor()
  await closure.waitFor()
  await button('Locate closed road').click()
  await closure.click()
  await button('Reopen road segment').waitFor()
  await button('Back to routes').click()
  await button('City centre').click()
  await page.setViewportSize({ width: 390, height: 844 })
  await shot('routing-mobile')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await page.setViewportSize({ width: 1360, height: 955 })
  await button('Map layers').click()
  await button('City centre').click()
  await shot('nagaon')
  const greenKey = page.locator('.vegetationKey')
  await greenKey.waitFor()
  await sw('Vegetation').click()
  await greenKey.waitFor({ state: 'hidden' })
  await sw('Vegetation').click()
  await greenKey.waitFor()
  assert.equal(await page.locator('.pin.neighbourhoods').count(), 4)
  await sw('Hospitals').click()
  await page.locator('.pin.hospitals').waitFor({ state: 'detached' })
  await sw('Hospitals').click()
  await page.locator('.pin.hospitals').click()
  await page.getByText('6.06 m', { exact: true }).waitFor()
  await button('All layers').click()
  for (const name of ['Roads', 'Buildings', 'Bridge segments', 'Radar footprints']) {
    const input = sw(name)
    const state = await input.isChecked()
    await input.click()
    assert.equal(await input.isChecked(), !state)
  }
  await sw('Roads').click()
  await sw('Bridge segments').click()
  await shot('coverage')
  assert.ok(await sw('Flood overlay').isDisabled())
  await button('Reset').click()
  const search = page.getByRole('searchbox')
  await search.fill('Lover Bridge')
  await search.press('Enter')
  await page.getByText('315748650', { exact: true }).waitFor()
  await button('All layers').click()
  const map = page.locator('.mapView')
  const bounds = await map.boundingBox()
  await map.click({
    position: { x: Math.round(bounds.width / 2), y: Math.round(bounds.height / 2) },
  })
  await page.getByText('315748650', { exact: true }).waitFor()
  await button('All layers').click()
  await search.fill('Uriagaon')
  assert.equal(await page.locator('.results').getByText('Uriagaon', { exact: true }).count(), 0)
  await search.fill('')
  await button('City centre').click()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForFunction(() => document.querySelector('.mapView canvas')?.clientWidth < 550)
  await shot('nagaon-mobile')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  assert.deepEqual(errors, [])
  assert.deepEqual(external, [])
  console.log(
    'Offline routing, failure recovery, shared roads, disconnection, layers, mobile layout and India study recovery passed',
  )
} finally {
  await browser.close()
}
