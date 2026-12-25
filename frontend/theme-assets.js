import { dirname, join } from 'node:path'
import { readFileSync, readdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import colors from 'tailwindcss/colors'
import { primary, neutral, fonts } from './src/palette.js'

const require = createRequire(import.meta.url)

// Emit local fonts and static theme overrides without injecting new inline styles.
export default function themeAssets() {
  return {
    name: 'ecourse-theme-assets',
    enforce: 'post',
    generateBundle(_, bundle) {
      // The preview and worker load on demand, without sending materials to a CDN.
      const embedDir = dirname(require.resolve('@embedpdf/snippet'))
      for (const file of readdirSync(embedDir)) {
        if (file.endsWith('.js') || file === 'pdfium.wasm') {
          this.emitFile({ type: 'asset', fileName: 'embedpdf/' + file, source: readFileSync(join(embedDir, file)) })
        }
      }
      const pdfDir = dirname(require.resolve('pdfjs-dist/package.json'))
      const emitPdf = (fileName, source = fileName) => this.emitFile({
        type: 'asset', fileName: 'pdf/' + fileName, source: readFileSync(join(pdfDir, source))
      })
      emitPdf('LICENSE')
      for (const file of ['pdf.min.mjs', 'pdf.worker.min.mjs']) emitPdf(file, 'legacy/build/' + file)
      for (const dir of ['cmaps', 'standard_fonts', 'wasm']) {
        for (const file of readdirSync(join(pdfDir, dir))) {
          if (dir !== 'wasm' || file.includes('nowasm') || file.startsWith('LICENSE')) emitPdf(dir + '/' + file)
        }
      }
      const css = bundle['app.css']
      const rules = []
      for (const [role, names] of Object.entries({ primary, neutral })) {
        for (const name of names) {
          const shades = Object.entries(colors[name]).map(([step, color]) => `--ui-color-${role}-${step}:${color}`)
          rules.push(`:root[data-${role}="${name}"]{${shades.join(';')}}`)
          if (role === 'primary') {
            rules.push(`[data-swatch="${name}"]{--ui-color-primary-700:${colors[name][700]};--ui-color-primary-400:${colors[name][400]}}`)
          }
        }
      }
      for (const [id, family] of Object.entries(fonts)) {
        if (id === 'system') continue
        const pkg = `@fontsource-variable/${id}`
        const emit = (fileName, path) => this.emitFile({
          type: 'asset', fileName, source: readFileSync(require.resolve(pkg + '/' + path))
        })
        emit(id + '-LICENSE.txt', 'LICENSE')
        if (id.endsWith('-tc')) {
          // Preserve the unicode ranges so each browser requests only the glyphs in use.
          const faces = readFileSync(require.resolve(pkg + '/index.css'), 'utf8')
          rules.push(faces.replaceAll(family + ' Variable', family))
          for (const [, file] of faces.matchAll(/url\(\.\/(files\/[^)]+)\)/g)) emit(file, file)
        } else {
          emit(id + '.woff2', `files/${id}-latin-wght-normal.woff2`)
          rules.push(`@font-face{font-family:"${family}";src:url("./${id}.woff2") format("woff2");font-weight:100 900;font-display:swap}`)
        }
        const fallback = id === 'lora' ? '"Songti TC","PMingLiU",serif' : id === 'jetbrains-mono' ? 'monospace' : 'system-ui,sans-serif'
        rules.push(`:root[data-font="${id}"],[data-specimen="${id}"]{font-family:"${family}",${fallback}}`)
      }
      css.source += rules.join('\n')
    }
  }
}
