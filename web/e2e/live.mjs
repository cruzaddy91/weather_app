// Live smoke: drive the deployed site in Chromium and WebKit, on a phone and a desktop. curl can
// only see that files and endpoints answer; this proves the built page actually loads a forecast
// and the scoreboard through CloudFront, under the real CSP. Fails on page errors, CSP violations,
// sideways scroll, or a page that never renders. Screenshots land in e2e/shots/live-*.png.
//
//   node e2e/live.mjs https://<distribution>.cloudfront.net
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, webkit } from 'playwright'

const url = process.argv[2]
if (!url) {
  console.error('usage: node e2e/live.mjs <site url>')
  process.exit(2)
}
const shots = fileURLToPath(new URL('./shots/', import.meta.url))
await mkdir(shots, { recursive: true })

const DEVICES = [
  ['phone', { viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true }],
  ['desktop', { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 }],
]

let failures = 0
for (const [engineName, engine] of [['chromium', chromium], ['webkit', webkit]]) {
  const browser = await engine.launch()
  for (const [device, opts] of DEVICES) {
    const ctx = await browser.newContext({ ...opts, colorScheme: 'dark' })
    const page = await ctx.newPage()
    await page.addInitScript(() => {
      window.__csp = []
      document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`))
    })
    const errors = []
    const api = []
    page.on('pageerror', (e) => errors.push(e.message))
    page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
    page.on('response', (r) => new URL(r.url()).pathname.startsWith('/v1/') && api.push(`${new URL(r.url()).pathname} ${r.status()}`))

    let rendered = false
    let scores = ''
    try {
      await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
      await page.getByTestId('ready').waitFor({ timeout: 20000 })
      rendered = /°/.test((await page.getByTestId('now-temp').textContent()) ?? '')
      scores = (await page.getByTestId('scores-status').textContent({ timeout: 10000 })) ?? ''
    } catch (e) {
      const shown = await page.getByTestId('error').textContent({ timeout: 500 }).catch(() => null)
      errors.push(shown ? `page says: ${shown}` : e.message.split('\n')[0])
    }
    let flat = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)
    await page.screenshot({ path: join(shots, `live-${engineName}-${device}.png`), fullPage: true })
    let story = false
    try {
      await page.goto(new URL('/before-after', url).href, { waitUntil: 'networkidle', timeout: 30000 })
      await page.getByTestId('before-after').waitFor({ timeout: 10000 })
      await page.evaluate(() => Promise.all([...document.querySelectorAll('.shots img')].map((i) => i.decode())))
      story = await page.evaluate(() => [...document.querySelectorAll('.shots img')].filter((i) => i.naturalWidth > 0).length === 2)
      flat = flat && (await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
      await page.screenshot({ path: join(shots, `live-${engineName}-${device}-before-after.png`), fullPage: true })
    } catch (e) {
      errors.push(`before-after: ${e.message.split('\n')[0]}`)
    }
    const csp = await page.evaluate(() => window.__csp)

    const bad = !rendered || !scores || !story || !flat || csp.length > 0 || errors.length > 0
    if (bad) failures++
    console.log(
      `${bad ? 'FAIL' : 'ok  '} ${engineName} ${device}: render ${rendered ? 'ok' : 'FAIL'}, scores "${scores.trim() || 'missing'}", ` +
        `before-after ${story ? 'ok' : 'FAIL'}, layout ${flat ? 'ok' : 'FAIL'}, api [${api.join(', ')}], csp ${csp.length}, errors ${errors.length ? errors.join(' | ') : 0}`,
    )
    await ctx.close()
  }
  await browser.close()
}
console.log(failures ? `LIVE SMOKE FAILED: ${failures} case(s)` : 'LIVE SMOKE PASSED: Chromium and WebKit, phone and desktop')
process.exit(failures ? 1 : 0)
