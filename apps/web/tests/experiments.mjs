import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = process.env.FLOODLENS_URL || 'http://127.0.0.1:8000'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 980 } })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', route =>
    new URL(route.request().url()).origin === new URL(url).origin ? route.continue() : route.abort())
  await page.goto(url + '/#experiments')
  const panel = page.locator('.experiments')
  await panel.locator('tbody tr').nth(6).waitFor()
  await panel.getByRole('button', { name: 'Mask 10%' }).click()
  await panel.getByRole('button', { name: 'U-Net 4 v2', exact: true }).click()
  await panel.locator('.expDetail').getByText(/U-Net 4 v2/).waitFor()
  if (process.env.FLOODLENS_SCREENSHOTS) {
    await page.screenshot({ path: process.env.FLOODLENS_SCREENSHOTS + '/stress.png' })
  }
  await panel.getByLabel('Radar view').selectOption('0')
  await panel.getByRole('button', { name: 'Shift 1 pixel' }).click()
  assert.equal(await panel.locator('tbody tr').first().locator('td').nth(5).innerText(), 'N/A')
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await panel.getByRole('button', { name: 'Replay routing' }).first().click()
  await panel.getByText(/Reference confirmed/).first().waitFor()
  const [file] = await Promise.all([
    page.waitForEvent('download'),
    panel.getByRole('link', { name: 'Report JSON' }).click(),
  ])
  assert.equal(await file.failure(), null)
  assert.deepEqual(errors, [])
  console.log('Stress report, detector controls, mobile width, routing replay and JSON download passed')
} finally {
  await browser.close()
}
