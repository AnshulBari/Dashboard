// Build immutable display-size portraits offline; no transformation runs on a page view.
import { mkdir, readFile, readdir, stat, unlink, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import sharp from 'sharp'

const root = path.dirname(fileURLToPath(import.meta.url))
const sources = path.join(root, 'portrait-sources')
const manifest = JSON.parse(await readFile(path.join(sources, 'index.json'), 'utf8'))
const widths = [24, 40, 48, 80, 96, 112, 144, 160, 208, 224, 288, 416]
if (manifest.version !== 1 || !Array.isArray(manifest.assets)) throw new Error('Unsupported portrait manifest')
const output = path.join(root, 'public/assets/players/optimized/v1')
await mkdir(output, { recursive: true })
sharp.concurrency(1)
let next = 0
let generated = 0
let totalBytes = 0
const expected = new Set()
for (const stem of manifest.assets) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)+$/.test(stem)) throw new Error(`Invalid portrait asset: ${stem}`)
  for (const width of widths) expected.add(`${stem}-${width}.webp`)
}
// Prune individual generated files only. Source photos are never removed here.
for (const file of await readdir(output)) {
  if (/^[a-z0-9-]+-\d+\.webp$/.test(file) && !expected.has(file)) await unlink(path.join(output, file))
}
await Promise.all(Array.from({ length: 4 }, async () => {
  while (next < manifest.assets.length) {
    const stem = manifest.assets[next++]
    for (const width of widths) {
      const target = path.join(output, `${stem}-${width}.webp`)
      const existing = await stat(target).catch(error => {
        if (error.code === 'ENOENT') return null
        throw error
      })
      if (existing?.size) {
        totalBytes += existing.size
        continue
      }
      const image = await sharp(path.join(sources, `${stem}.webp`))
        .resize(width, width, { fit: 'cover', position: 'north' })
        .webp({ quality: 80, effort: 4 })
        .toFile(target)
      if (image.width !== width || image.height !== width) throw new Error(`Incorrect dimensions: ${target}`)
      totalBytes += image.size
      generated++
    }
  }
}))
console.log(`Portraits: ${manifest.assets.length} photos, ${expected.size} WebP variants, ${generated} generated, ${(totalBytes / 1024 / 1024).toFixed(1)} MB total.`)

const credits = JSON.parse(await readFile(path.join(sources, 'credits.json'), 'utf8'))
const escape = value => String(value || '').replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character])
const rows = credits.map(credit => `<tr><td>${escape(credit.names?.join(', '))}</td><td>${escape(credit.author)}</td><td><a href="${escape(credit.license_url || credit.source)}">${escape(credit.license)}</a></td><td><a href="${escape(credit.source)}">Original photo</a></td></tr>`).join('')
const page = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Photo credits · Crease</title><style>body{margin:0;background:#101b17;color:#e3ede7;font:16px/1.6 system-ui,sans-serif}main{max-width:1100px;margin:auto;padding:28px 20px}a{color:#8bd1ac}table{border-collapse:collapse;width:100%;font-size:14px}td,th{text-align:left;padding:12px;border-bottom:1px solid #34483e}.table{overflow:auto}th{color:#9fbea9}h1{font-size:30px}p{color:#bdcfc3}</style><main><a href="/">← Back to Crease</a><h1>Photo credits</h1><p>Player photos are sourced from ESPN, ICC, Cricbuzz and the credited Wikimedia Commons contributors. Photos have been cropped, resized and converted to WebP. The licenses below apply to the individual photos and their optimized versions.</p><div class="table"><table><thead><tr><th>Player</th><th>Photographer / attribution</th><th>License</th><th>Source</th></tr></thead><tbody>${rows}</tbody></table></div></main></html>`
await writeFile(path.join(root, 'public/photo-credits.html'), page)
