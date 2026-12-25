<script setup>
import { reactive, ref, onUnmounted } from 'vue'
import { primary, neutral, fonts } from './palette.js'

defineProps({ inline: Boolean })
defineEmits(['close'])
const en = document.documentElement.lang === 'en'
const text = (zh, english) => en ? english : zh
const fontNames = { ...fonts, system: text('系統預設', 'System'), 'noto-sans-tc': text('思源黑體 · Noto Sans TC', 'Noto Sans TC'), 'noto-serif-tc': text('思源宋體 · Noto Serif TC', 'Noto Serif TC') }
const root = document.documentElement
const theme = window.ecourseTheme
const style = reactive({})
const status = ref('')
const groups = [
  ['primary', text('主色', 'Primary'), primary],
  ['neutral', text('背景與中性色', 'Background & neutral'), neutral]
]
const modes = { light: text('淺色','Light'), dark: text('深色','Dark'), system: text('系統','System') }
const radii = { none: '0', small: '4', medium: '7', large: '10', round: '14' }
const density = { compact: text('緊湊','Compact'), normal: text('標準','Default'), relaxed: text('寬鬆','Roomy') }
function read() {
  for (const key of [...Object.keys(theme.defaults), 'mode']) style[key] = root.dataset[key]
}
read()
const observer = new MutationObserver(read)
observer.observe(root, { attributes: true, attributeFilter: Object.keys(style).map(key => 'data-' + key) })
onUnmounted(() => observer.disconnect())
function update(changes) {
  const { mode, ...settings } = { ...style, ...changes }
  status.value = theme.save(settings, mode)
    ? text('已儲存在此瀏覽器', 'Saved in this browser')
    : text('已套用，但無法儲存', 'Applied but could not save')
}
</script>

<template>
  <section class="customizer">
    <header>
      <h2><UIcon name="i-lucide-palette" />{{ text('自訂主題','Customize theme') }}</h2>
      <UButton v-if="!inline" class="theme-close" icon="i-lucide-x" color="neutral" variant="ghost"
        :aria-label="text('關閉','Close')" @click="$emit('close')" />
    </header>
    <div class="sample" aria-hidden="true">
      <div><strong>eCourse</strong><span>{{ text('課程總覽','Course overview') }}</span></div>
      <UBadge variant="soft" size="lg"><UIcon name="i-lucide-book-open" />{{ text('課程','Courses') }}</UBadge>
    </div>
    <fieldset v-for="[key, title, names] in groups" :key="key">
      <legend>{{ title }} <span>{{ style[key] }}</span></legend>
      <div class="swatches" :class="{ backgrounds: key === 'neutral' }">
        <button v-for="name in names" :key="name" type="button" :data-swatch="name" :data-neutral="key === 'neutral' ? name : undefined"
          :aria-label="name" :title="name" :aria-pressed="style[key] === name" @click="update({[key]:name})">
          <template v-if="key === 'neutral'">
            <span class="tone" aria-hidden="true"><UIcon v-if="style[key] === name" name="i-lucide-check" /></span>
            {{ name }}
          </template>
          <UIcon v-else-if="style[key] === name" name="i-lucide-check" />
        </button>
      </div>
    </fieldset>
    <label>{{ text('字型','Font') }}
      <select :value="style.font" :data-specimen="style.font" @change="update({font:$event.target.value})">
        <option v-for="(label, id) in fontNames" :key="id" :value="id" :data-specimen="id">{{ label }}</option>
      </select>
    </label>
    <fieldset v-for="[key, title, options] in [
      ['radius', text('圓角 (px)','Radius (px)'),radii],
      ['density',text('版面間距','Spacing'),density],
      ...(!inline ? [['mode',text('顯示模式','Mode'),modes]] : [])
    ]" :key="key">
      <legend>{{ title }}</legend>
      <div class="segments">
        <UButton v-for="(label, value) in options" :key="value" :data-option="key+'-'+value"
          :aria-pressed="style[key] === value" :color="style[key] === value ? 'primary' : 'neutral'"
          :variant="style[key] === value ? 'soft' : 'ghost'" @click="update({[key]:value})">{{ label }}</UButton>
      </div>
    </fieldset>
    <footer>
      <small role="status">{{ status || text('即時預覽・自動儲存','Live preview · Autosave') }}</small>
      <UButton icon="i-lucide-rotate-ccw" color="neutral" variant="outline" data-reset-theme
        @click="update({...theme.defaults,mode:theme.defaultMode})">{{ text('重設','Reset') }}</UButton>
    </footer>
  </section>
</template>

<style scoped>
:global(dialog.theme-drawer) {
  position: fixed; margin: 0 0 0 auto; width: min(100%, 400px); height: 100dvh;
  max-height: 100dvh; max-width: 100%; padding: 0; border-radius: 0;
}
:global(dialog.theme-drawer::backdrop) { background: transparent; backdrop-filter: none }
:global(#theme-editor) { max-width: 800px; margin-bottom: 1.25rem; border: 1px solid var(--line); border-radius: var(--card-radius); overflow: hidden }
.customizer { background: var(--paper); display: grid; padding: 1.25rem; gap: 1rem; color: var(--ink) }
header,footer,.sample,h2 { display: flex; align-items: center; gap: .6rem; justify-content: space-between }
h2 { margin: 0; font-size: 1.05rem }
h2 svg { color: var(--ui-primary) }
.sample { padding: 1rem; border-radius: var(--card-radius); background: var(--canvas); border: 1px solid var(--line) }
.sample strong { display: block; font-size: 1.35rem; letter-spacing: -.04em }
.sample span,small,legend span { font-size: .8rem; color: var(--muted) }
legend, label { width: 100%; font-size: .86rem; font-weight: 600; margin: 0 }
legend { margin-bottom: .45rem }
legend span { float: right; text-transform: capitalize; font-weight: 450 }
.swatches { display: grid; grid-template-columns: repeat(9,minmax(0,1fr)); gap: .28rem; max-width: 24rem }
.swatches button {
  display: grid; place-items: center; background: var(--ui-primary); color: var(--on-accent); aspect-ratio: 1;
  padding: 0; border: 3px solid var(--paper); border-radius: 50%; width: 100%;
}
.swatches button:hover { filter: none }
.swatches button[aria-pressed=true],.swatches button:hover { outline: 2px solid var(--ui-primary); outline-offset: -1px }
.swatches svg { filter: drop-shadow(0 1px 2px #0009) }
.segments { display: flex; padding: .2rem; gap: .15rem; background: var(--canvas); border: 1px solid var(--line); border-radius: calc(var(--ui-radius) + 3px) }
.segments button { flex: 1; justify-content: center; padding-inline: .2rem }
/* Only the drawer inherits the solid button background. Hover uses a neutral surface. */
.theme-close:not(:hover),
dialog.theme-drawer .segments button[aria-pressed=false]:not(:hover) {
  color: var(--on-accent);
}
footer { padding-top: .85rem; border-top: 1px solid var(--line) }
.swatches.backgrounds { grid-template-columns: repeat(3,minmax(0,1fr)); gap: .45rem; max-width: 32rem }
.backgrounds button {
  display: flex; align-items: center; gap: .45rem; min-height: 40px; aspect-ratio: auto;
  border-radius: var(--ui-radius); border: 1px solid var(--line); padding: .4rem .5rem;
  text-transform: capitalize; font-size: .8rem; color: var(--ink); background: var(--paper)
}
.backgrounds button:is(:hover,[aria-pressed=true]) { outline-color: var(--ui-primary); outline-offset: -2px }
.tone {
  display: grid; place-items: center; width: 1.4rem; height: 1.4rem; flex: none;
  border: 1px solid #80808060; border-radius: 50%; background: var(--light-canvas)
}
.dark .tone { background: var(--dark-canvas) }
.tone svg { filter: none; color: var(--ink) }
@media (max-width: 370px) {
  .swatches.backgrounds { grid-template-columns: repeat(2,minmax(0,1fr)) }
}
</style>
