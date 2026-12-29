import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
const browser = await chromium.launch({channel:'chrome',headless:true})
try {
 const page = await browser.newPage({viewport:{width:1440,height:960}})
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.setDefaultTimeout(40000)
 await page.goto(process.env.FLOODLENS_URL || 'http://localhost:8000/')
 await page.locator('.heroCta').click()
 for(const [name,year] of [['Canning','2020'],['Nagaon','2016']]){
  await page.locator('.studyCard').filter({hasText:name}).locator('a').click()
  await page.locator('.routeSummaryCard').waitFor()
  assert.match(await page.locator('.studyHeaderPill').innerText(),new RegExp(name))
  assert.equal(await page.locator('.pin').count(),12)
  assert.match(await page.locator('.baseline').textContent(),new RegExp(year))
  const scenario=page.locator('.planner select').nth(2)
  await scenario.selectOption('approach')
  await page.locator('.closed-road').first().waitFor()
  await page.locator('.summaryMetricList').getByText(/Disconnected/).waitFor()
  assert.ok(!(await page.locator('.summaryMetricList').innerText()).includes('0 m'))
  await scenario.selectOption('open')
  await page.locator('path.route-current').first().waitFor()
  await page.locator('nav a[href="#radar"]').click()
  await page.locator('table tbody tr').nth(6).waitFor()
  const chosen=page.locator('table tr[aria-current="true"]')
  console.log(name,await chosen.innerText())
  await chosen.getByText(/View impact/i).click()
  await page.locator('.impactMap.leaflet-container').waitFor()
  const counts=[]
  for (const pct of [40,20]){
   const change=page.waitForResponse(r=>r.url().includes('impact?exposure_pct='+pct))
   await page.locator('select').filter({has:page.locator('option[value="40"]')}).first().selectOption(String(pct))
   const data=await (await change).json()
   counts.push(data.flagged_segments)
  }
  console.log('exposure threshold',counts)
  assert.ok(counts[1]>=counts[0])
  await page.locator('nav a[href="#experiments"]').click()
  await page.locator('.expScroll tbody tr').nth(6).waitFor()
  await page.locator('.expTabs button').last().click()
  assert.match(await page.locator('.expCardTitle').first().innerText(),new RegExp(year))
  await page.locator('.switchEvent').click()
 }
 assert.deepEqual(errors,[])
} finally {await browser.close()}
