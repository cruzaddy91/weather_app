// Post-build CSP hardening for the static export. Next inlines its RSC payload as <script> tags, so a
// static header cannot allow them without 'unsafe-inline'. This hashes every inline script in each
// exported HTML file and injects a <meta> CSP listing exactly those hashes. Browsers enforce the meta
// policy AND the CloudFront header policy, so the effective script-src is 'self' plus these hashes.
import { createHash } from 'node:crypto'
import { readdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const OUT = fileURLToPath(new URL('../out/', import.meta.url))
// Inline script = a <script> tag without a src attribute. Next escapes "</script" inside payloads.
const INLINE = /<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g
const MARK = 'data-csp="inline-hashes"'

async function htmlFiles(dir) {
  const entries = await readdir(dir, { withFileTypes: true })
  const nested = await Promise.all(
    entries.map((e) => (e.isDirectory() ? htmlFiles(join(dir, e.name)) : e.name.endsWith('.html') ? [join(dir, e.name)] : [])),
  )
  return nested.flat()
}

let total = 0
for (const file of await htmlFiles(OUT)) {
  let html = await readFile(file, 'utf8')
  if (html.includes(MARK)) continue // already processed, keep the script idempotent
  const hashes = new Set()
  for (const [, body] of html.matchAll(INLINE)) {
    if (body) hashes.add(`'sha256-${createHash('sha256').update(body, 'utf8').digest('base64')}'`)
  }
  const policy = `script-src 'self' ${[...hashes].join(' ')}`.trim()
  // Insert as the first child of <head> so it governs every script that follows.
  html = html.replace('<head>', `<head><meta http-equiv="Content-Security-Policy" ${MARK} content="${policy}"/>`)
  await writeFile(file, html)
  total += hashes.size
}
console.log(`csp-hash: ${total} inline script hash(es) pinned`)
