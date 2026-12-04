// Browser walkthrough of the nine-question demo against the REAL running stack
// (API on :8000, web on :5173). Asserts what a presenter would check by eye and writes
// screenshots to docs/screenshots/. Usage:  node e2e/demo-flow.cjs [--base http://127.0.0.1:5173]
//
// Needs Playwright with Chromium: `npm i -D playwright && npx playwright install chromium`
// (in the Claude cloud container it is preinstalled).
const { chromium } = require('playwright')
const path = require('path')
const fs = require('fs')

const base = process.argv.includes('--base') ? process.argv[process.argv.indexOf('--base') + 1] : 'http://127.0.0.1:5173'
const out = path.resolve(__dirname, '../../docs/screenshots')
fs.mkdirSync(out, { recursive: true })

const failures = []
const check = (cond, msg) => { console.log(`${cond ? 'PASS' : 'FAIL'} ${msg}`); if (!cond) failures.push(msg) }

;(async () => {
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1360, height: 1700 }, deviceScaleFactor: 2 })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })

  await page.goto(base)
  await page.waitForSelector('.suggestions button')
  const live = (await page.locator('.topbar-right .pill').first().textContent()) || ''
  console.log('Planner badge:', live)

  const askNth = async (i, opts = {}) => {
    const before = await page.$$eval('.turn:not(.turn-pending)', (x) => x.length)
    if (opts.fault) await page.locator('.fault input').check()
    await page.locator('.suggestions button').nth(i).click()
    await page.waitForFunction((n) => document.querySelectorAll('.turn:not(.turn-pending)').length > n, before, { timeout: 180000 })
    await page.waitForTimeout(300)
    return page.locator('.exchange').last()
  }
  const status = async (ex) => (await ex.locator('.turn-status').textContent()) || ''
  const shot = async (ex, name) => { await ex.scrollIntoViewIfNeeded(); await ex.screenshot({ path: path.join(out, name) }) }

  // Hold the first request for 1.5 s in the browser so the progress state is observable
  // even when the replay planner answers in milliseconds.
  await page.route('**/turns', async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue() })
  const firstClick = page.locator('.suggestions button').nth(0).click()
  await page.waitForSelector('.turn-pending', { timeout: 3000 })
  check((await page.locator('.composer textarea').isDisabled()) && /Working on it/.test(await page.locator('.turn-pending').textContent()), 'Progress state shown and input locked while a turn runs')
  await firstClick
  await page.waitForFunction(() => document.querySelectorAll('.turn:not(.turn-pending)').length === 1, null, { timeout: 180000 })
  await page.unroute('**/turns')
  let ex = page.locator('.exchange').last()
  check((await status(ex)) === 'Answer', 'Q1 answered')
  check(await ex.locator('tbody tr').count() === 9, 'Q1 table has 9 departments')
  check(/Queried/.test(await ex.locator('.result-meta').textContent()), 'Q1 shows query timestamp')
  await shot(ex, '01-headcount-table.png')

  ex = await askNth(1)
  check(await ex.locator('.recharts-bar-rectangle').count() === 9, 'Q2 bar chart has 9 bars')
  check(/no new query was run/.test(await ex.locator('.result-meta').textContent()), 'Q2 says it re-used the earlier result')
  await shot(ex, '02-headcount-bar.png')

  ex = await askNth(2)
  check(await ex.locator('.recharts-pie-sector').count() === 3, 'Q3 pie has 3 slices')
  check(/3 categories shown/.test(await ex.locator('.chart-note').textContent()), 'Q3 states the pie denominator')
  await shot(ex, '03-top3-pie.png')

  ex = await askNth(3)
  check(await ex.locator('.recharts-bar-rectangle').count() === 9, 'Q4 bar chart rendered')
  const labels = (await ex.locator('.recharts-label-list text').allTextContents()).filter((t) => t.startsWith('$'))
  await ex.locator('.tabs button', { hasText: 'Table' }).click()
  const cells = await ex.locator('tbody td.num:not(.rownum)').allTextContents()
  check(labels.length === 9 && labels.join('|') === cells.join('|'), 'Q4 chart labels equal table values')
  await ex.locator('.tabs button', { hasText: 'Bar chart' }).click()
  await shot(ex, '04-avg-salary-bar.png')

  ex = await askNth(4)
  check((await ex.locator('.metric-value').count()) === 1, 'Q5 metric card shown')
  await shot(ex, '05-highest-avg-metric.png')

  ex = await askNth(5)
  check(await ex.locator('tbody tr').count() === 5, 'Q6 five rows')
  await ex.locator('.sql-details > summary').click()
  check(/ORDER BY/i.test(await ex.locator('pre.sql').first().textContent()), 'Q6 SQL visible in details')
  await shot(ex, '06-top5-with-sql.png')

  ex = await askNth(6)
  check(await ex.locator('.recharts-line-dot, .recharts-dot').count() >= 6, 'Q7 line chart has 6 points')
  await shot(ex, '07-hires-line.png')

  ex = await askNth(7)
  check((await status(ex)) === 'Needs clarification' && (await ex.locator('.option').count()) >= 2, 'Q8 asks for clarification with options')
  await shot(ex, '08-clarification.png')

  ex = await askNth(8)
  check((await status(ex)) === 'Refused' && (await ex.locator('.sql-details').count()) === 0, 'Q9 refused with no SQL')
  await shot(ex, '09-refusal.png')

  ex = await askNth(0, { fault: true })
  await ex.locator('.sql-details > summary').click()
  const attempts = await ex.locator('.attempts').textContent()
  check(/injected fault/.test(attempts) && /Attempt 2: executed/.test(attempts), 'Injected fault labelled and repaired once')
  await shot(ex, '10-injected-fault-repair.png')

  const n = await page.locator('.exchange').count()
  await page.reload()
  await page.waitForSelector('.exchange')
  await page.waitForTimeout(400)
  check((await page.locator('.exchange').count()) === n, 'Refresh restores the conversation from the server')

  await page.fill('#q', '<img src=x onerror="window.__xss=1"><b>bold?</b>')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => !document.querySelector('.turn-pending'), null, { timeout: 180000 })
  check(await page.evaluate(() => window.__xss === undefined) && (await page.locator('.chat img, .user-msg b').count()) === 0, 'HTML in a question renders as text')

  await page.locator('button', { hasText: 'New conversation' }).click()
  await page.waitForTimeout(500)
  check((await page.locator('.exchange').count()) === 0, 'New conversation clears the thread')

  check(errors.length === 0, `No browser console errors (${errors.join(' / ')})`)
  await browser.close()
  console.log(failures.length ? `\n${failures.length} check(s) failed` : '\nAll browser checks passed')
  process.exit(failures.length ? 1 : 0)
})()
