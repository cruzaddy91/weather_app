// E2E gate: serve the mock static export and drive it in Chromium and WebKit, on a phone and a
// desktop, in dark and light. Fails on page errors, CSP violations (the build-time meta CSP from
// scripts/csp-hash.mjs), sideways page scroll, a panel wider than the screen, or any broken
// behavior: first render, chart hover and keyboard readout, unit switch that survives a reload,
// search with the URL updated, rain bars, the not-found message, the table view, and the before and after
// page reached from the footer link (its numbers, both screenshots, no sideways scroll).
// Screenshots land in e2e/shots/ for review.
import { createServer } from 'node:http'
import { mkdir, readFile } from 'node:fs/promises'
import { extname, join, normalize } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, webkit } from 'playwright'

// Expected values come from the same recording the mock build serves, never hard-coded.
const MOCK = JSON.parse(await readFile(fileURLToPath(new URL('../src/lib/mock.json', import.meta.url)), 'utf8'))
const NOW_F = `${MOCK.current.temp_f}°`
const NOW_C = `${MOCK.current.temp_c}°`
const HOUR0_F = `${MOCK.hourly[0].temp_f}°`
const SCORES = JSON.parse(await readFile(fileURLToPath(new URL('../src/lib/mock-scores.json', import.meta.url)), 'utf8'))
const NWS_ALL_F = `${SCORES.by_source.nws.mae_f.toFixed(1)}°`
const BA = JSON.parse(await readFile(fileURLToPath(new URL('../src/lib/before-after.json', import.meta.url)), 'utf8'))
const FIRST_X = `${Math.round(BA.view.before.cold.ms / Math.max(BA.view.after.cold.ms, 1)).toLocaleString('en-US')}x`

const root = fileURLToPath(new URL('../out/', import.meta.url))
const shots = fileURLToPath(new URL('./shots/', import.meta.url))
const TYPES = { '.webp': 'image/webp', '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2', '.json': 'application/json', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.txt': 'text/plain' }

const server = createServer(async (req, res) => {
  let p = normalize(decodeURIComponent(new URL(req.url, 'http://x').pathname))
  if (p.endsWith('/')) p += 'index.html'
  else if (!extname(p)) p += '.html' // same rewrite as the CloudFront CleanUrls function
  try {
    const body = await readFile(join(root, p))
    res.writeHead(200, { 'content-type': TYPES[extname(p)] ?? 'application/octet-stream' })
    res.end(body)
  } catch {
    res.writeHead(404).end('not found')
  }
})
await new Promise((r) => server.listen(0, '127.0.0.1', r))
const base = `http://127.0.0.1:${server.address().port}/`
await mkdir(shots, { recursive: true })

const DEVICES = [
  ['phone', { viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true }],
  ['desktop', { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 }],
]
const SCHEMES = ['dark', 'light']

let failures = 0
for (const [engineName, engine] of [['chromium', chromium], ['webkit', webkit]]) {
  const browser = await engine.launch()
  for (const [device, opts] of DEVICES) {
    for (const scheme of SCHEMES) {
      const ctx = await browser.newContext({ ...opts, colorScheme: scheme })
      const page = await ctx.newPage()
      await page.addInitScript(() => {
        window.__csp = []
        document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`))
      })
      const errors = []
      page.on('pageerror', (e) => errors.push(e.message))
      page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
      const checks = {}
      const step = async (name, fn) => {
        try {
          checks[name] = (await fn()) === true
        } catch (e) {
          checks[name] = false
          errors.push(`${name}: ${e.message.split('\n')[0]}`)
        }
      }

      await page.goto(base, { waitUntil: 'networkidle' })
      await step('render', async () => {
        await page.getByTestId('ready').waitFor({ timeout: 10000 })
        const t = await page.getByTestId('now-temp').textContent()
        const cards = await page.locator('.hour-card').count()
        const line = await page.getByTestId('temp-line').getAttribute('d')
        const model = await page.getByTestId('model-line').getAttribute('d')
        const legend = await page.locator('.legend').textContent()
        return t === NOW_F && cards === 12 && (line?.length ?? 0) > 100 && (model?.length ?? 0) > 50 && legend.includes(MOCK.model.station)
      })
      await step('layout', () =>
        page.evaluate(() => {
          const vw = window.innerWidth
          const de = document.documentElement
          const wide = [...document.querySelectorAll('.panel, .topbar')].filter((el) => {
            const r = el.getBoundingClientRect()
            return r.left < -1 || r.right > vw + 1
          })
          return de.scrollWidth <= vw && wide.length === 0
        }),
      )
      await step('scores', async () => {
        const panel = page.getByTestId('scores')
        await panel.waitFor({ timeout: 5000 })
        const status = await page.getByTestId('scores-status').textContent()
        const total = await page.getByTestId('scores-total').textContent()
        const rows = await panel.locator('tbody tr').count()
        return /Collecting: \d+ paired hours/.test(status) && total.includes(NWS_ALL_F) && rows === Object.keys(SCORES.by_source.nws.by_lead).length + 1
      })
      await page.screenshot({ path: join(shots, `${engineName}-${device}-${scheme}.png`), fullPage: true })

      await step('hover', async () => {
        // A phone taps the chart; a desktop hovers it.
        const hit = page.locator('.chart-wrap svg .hit').first()
        if (opts.hasTouch) {
          const box = await hit.boundingBox()
          await hit.tap({ position: { x: box.width * 0.5, y: box.height * 0.5 } })
        } else {
          await hit.hover({ position: { x: 300, y: 100 } })
        }
        await page.waitForTimeout(300) // longer than a touch pointerleave, so a vanishing tip fails
        const tip = await page.getByTestId('chart-tip').textContent({ timeout: 3000 })
        if (opts.hasTouch) await page.locator('.chart-wrap svg').first().locator('.hit').screenshot({ path: join(shots, `${engineName}-phone-${scheme}-tap.png`) }).catch(() => {})
        await page.mouse.move(0, 0)
        return /°/.test(tip) && /precipitation/.test(tip)
      })
      await step('keyboard', async () => {
        await page.locator('.chart-wrap').focus()
        await page.keyboard.press('Escape') // clear any readout the tap left, so ArrowRight starts at hour 0
        await page.keyboard.press('ArrowRight')
        const tip = await page.getByTestId('chart-tip').textContent({ timeout: 3000 })
        await page.keyboard.press('Escape')
        return tip.includes(HOUR0_F)
      })
      await step('units', async () => {
        await page.getByTestId('unit-C').click()
        const c = await page.getByTestId('now-temp').textContent()
        await page.reload({ waitUntil: 'networkidle' })
        await page.getByTestId('ready').waitFor()
        const kept = await page.getByTestId('now-temp').textContent()
        await page.getByTestId('unit-F').click()
        return c === NOW_C && kept === NOW_C
      })
      await step('rain', async () => {
        await page.getByTestId('search-input').fill('wet test')
        await page.getByTestId('search-btn').click()
        await page.waitForFunction(() => document.querySelectorAll('[data-testid="rain-bar"]').length > 0, null, { timeout: 5000 })
        return new URL(page.url()).searchParams.get('q') === 'wet test'
      })
      if (device === 'desktop' && scheme === 'dark') {
        await page.locator('.chart-wrap').scrollIntoViewIfNeeded()
        const svg = page.locator('.chart-wrap svg').nth(1)
        const box = await svg.boundingBox()
        await page.mouse.move(box.x + box.width * 0.42, box.y + 40)
        await page.getByTestId('hourly-chart').screenshot({ path: join(shots, `${engineName}-chart-rain-hover.png`) })
        await page.mouse.move(0, 0)
      }
      await step('not-found', async () => {
        await page.getByTestId('search-input').fill('nowhere')
        await page.getByTestId('search-btn').click()
        const msg = await page.getByTestId('error').textContent({ timeout: 3000 })
        const kept = await page.getByTestId('ready').isVisible() // the last good forecast stays up
        return /No US forecast found for "nowhere"/.test(msg) && kept
      })
      await step('table', async () => {
        await page.locator('.table-panel summary').click()
        const rows = await page.locator('.table-panel tbody tr').count()
        const inside = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)
        const modelCol = await page.locator('.table-panel thead th', { hasText: 'Our model' }).count()
        return rows === 48 && inside && modelCol === 1
      })
      await step('before-after', async () => {
        await page.getByTestId('before-after-link').click()
        await page.getByTestId('before-after').waitFor({ timeout: 5000 })
        const tile = await page.getByTestId('tile-first').textContent()
        await page.waitForFunction(() => [...document.images].every((i) => i.complete), null, { timeout: 5000 })
        const ok = await page.evaluate(() => {
          const imgs = [...document.querySelectorAll('.shots img')]
          for (const i of imgs) i.loading = 'eager'
          const flat = document.documentElement.scrollWidth <= window.innerWidth
          const wide = [...document.querySelectorAll('.panel')].some((el) => el.getBoundingClientRect().right > window.innerWidth + 1)
          return flat && !wide && imgs.length === 2
        })
        await page.evaluate(() => Promise.all([...document.querySelectorAll('.shots img')].map((i) => i.decode())))
        const loaded = await page.evaluate(() => [...document.querySelectorAll('.shots img')].every((i) => i.naturalWidth === 1440))
        await page.screenshot({ path: join(shots, `${engineName}-${device}-${scheme}-before-after.png`), fullPage: true })
        return tile === FIRST_X && ok && loaded && new URL(page.url()).pathname === '/before-after'
      })
      const csp = await page.evaluate(() => window.__csp)
      const bad = Object.values(checks).some((v) => !v) || errors.length > 0 || csp.length > 0
      if (bad) failures++
      const list = Object.entries(checks).map(([k, v]) => `${k} ${v ? 'ok' : 'FAIL'}`).join(', ')
      console.log(`${bad ? 'FAIL' : 'ok  '} ${engineName} ${device} ${scheme}: ${list}, csp ${csp.length}, errors ${errors.length ? errors.join(' | ') : 0}`)
      await ctx.close()
    }
  }
  await browser.close()
}
server.close()
console.log(failures ? `E2E FAILED: ${failures} case(s)` : 'E2E PASSED: Chromium and WebKit, phone and desktop, dark and light')
process.exit(failures ? 1 : 0)
