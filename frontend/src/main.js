import { createApp, h, ref, nextTick } from 'vue'
import ui from '@nuxt/ui/vue-plugin'
import './theme.css'
import Navigation from './Navigation.vue'
import ThemeEditor from './ThemeEditor.vue'
import Workspace from './Workspace.vue'
import { installNavigation } from './navigation.js'

const sidebar = document.querySelector('#navigation')
const active = ref(sidebar?.dataset.active)
const page = ref(0)
let preferences

function mountPreferences() {
  const host = document.querySelector('#theme-editor')
  if (host) {
    preferences = createApp(ThemeEditor, { inline: true }).use(ui)
    preferences.mount(host)
  }
}

if (sidebar) {
  createApp({ render: () => h(Navigation, { active: active.value }) }).use(ui).mount(sidebar)
  createApp(Workspace, { tutorial: true }).use(ui).mount(document.createElement('div'))
}
createApp({ render: () => h(Workspace, { key: page.value }) }).use(ui).mount(document.createElement('div'))
mountPreferences()

if (sidebar) {
  installNavigation(async main => {
    preferences?.unmount()
    preferences = undefined
    document.querySelector('.shell > main').replaceWith(main)
    active.value = sidebar.dataset.active = main.dataset.view
    page.value++
    await nextTick()
    mountPreferences()
    document.dispatchEvent(new Event('ecourse:page'))
  })
}
