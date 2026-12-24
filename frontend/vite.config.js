import themeAssets from './theme-assets.js'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import ui from '@nuxt/ui/vite'

export default defineConfig({
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  plugins: [
    vue(),
    themeAssets(),
    ui({
      router: false, colorMode: false, dts: false,
      ui: { colors: { primary: 'emerald', neutral: 'slate' } },
      icon: { mode: 'svg', clientBundle: { scan: true } }
    })
  ],
  build: {
    outDir: '../src/ecourse/web/static/ui',
    emptyOutDir: true,
    lib: { entry: 'src/main.js', name: 'ECourse', formats: ['iife'], fileName: () => 'app.js', cssFileName: 'app' },
    rollupOptions: { output: { inlineDynamicImports: true } }
  }
})
