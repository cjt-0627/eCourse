<script setup>
import { onMounted } from 'vue'

// FastAPI supplies localized, escaped content. Keep its native forms and IDs
// so validation, keyboard shortcuts and the course board share the same DOM.
const { tutorial } = defineProps({ tutorial: Boolean })
const all = selector => Array.from(document.querySelectorAll(selector)).filter(el => Boolean(el.closest('#tutorial, #first-sync')) === tutorial)
const attributes = el => Object.fromEntries([...el.attributes].map(a => [a.name, a.value]))
const icons = {
  sync: 'i-lucide-refresh-cw', 'edit-event': 'i-lucide-pencil',
  'delete-event': 'i-lucide-trash-2',
  connect: 'i-lucide-link', 'open-delete-account': 'i-lucide-trash-2'
}
const stats = all('.stats article').map((el, i) => ({
  el, label: el.querySelector('span').textContent, number: el.querySelector('strong').textContent,
  icon: ['i-lucide-calendar-days', 'i-lucide-calendar-range', 'i-lucide-clock-alert', 'i-lucide-circle-help'][i],
  color: ['primary', 'info', 'error', 'warning'][i]
}))
const buttons = all(tutorial ? 'button[data-tour]' : 'main button, main a.button, .settings-tabs a, .course-tabs a')
  // The confirmation checkbox owns this button's disabled state. UButton would
  // keep its initial disabled prop and swallow clicks even after the DOM enables it.
  .filter(el => !el.matches('.icon, a[target="_blank"], #confirm-delete-account') && !el.closest('.source-content'))
  .map(el => {
    const tab = el.closest('.settings-tabs, .course-tabs')
    const plain = el.matches('.link, [data-choice]')
    const neutral = el.matches('.secondary') || plain || (tab && !el.matches('.active'))
    const props = attributes(el)
    delete props.disabled
    return {
      el, props, label: el.firstChild?.textContent.trim(), count: tab ? el.querySelector('span')?.textContent : null,
      description: el.querySelector('small')?.textContent,
      color: el.matches('.danger') ? 'error' : neutral ? 'neutral' : 'primary',
      variant: tab ? (neutral ? 'ghost' : 'soft') : plain ? 'ghost' : neutral ? 'outline' : 'solid',
      icon: el.hasAttribute('data-dialog') ? 'i-lucide-plus' : icons[el.dataset.action]
    }
  })
const inputs = all('#login-form input:not([type=hidden]), #credentials-form input, #todo-search, #event-form input').map(el => ({
  el, props: attributes(el),
  icon: el.type === 'password' ? 'i-lucide-lock-keyhole' : el.autocomplete === 'username' ? 'i-lucide-user-round' :
    el.id === 'todo-search' ? 'i-lucide-search' : undefined
}))
const badges = all('main .badge').filter(el => !el.children.length)
const panels = all('main.panel, main .panel, .login-card, .course-tile').reverse()
const replacements = new Map()
function capture(el, component) {
  if (component) replacements.set(el, component.$el)
}
onMounted(() => {
  // Preserve form IDs and data hooks before the page scripts attach their listeners.
  for (const [el, node] of replacements) {
    if (!panels.includes(el)) el.replaceWith(node)
  }
  for (const panel of panels) {
    const node = replacements.get(panel)
    node.querySelector('[data-slot=body]').replaceChildren(...panel.childNodes)
    panel.replaceWith(node)
  }
  replacements.clear()
  document.documentElement.classList.add('workspace-ready')
})
</script>

<template>
  <UButton v-for="(button, i) in buttons" :key="'b'+i" :ref="c => capture(button.el, c)"
    v-bind="button.props" :disabled="button.el.disabled"
    :color="button.color" :variant="button.variant" :icon="button.icon"
    :size="button.el.closest('header, .login-card') ? 'lg' : 'md'">
    <template v-if="button.description">
      <span>{{ button.label }}</span>
      <small>{{ button.description }}</small>
    </template>
    <template v-else>{{ button.label }}</template>
    <UBadge v-if="button.count" color="neutral" variant="subtle" size="sm">{{ button.count }}</UBadge>
  </UButton>
  <UInput v-for="(input, i) in inputs" :key="'i'+i" :ref="c => capture(input.el, c)"
    v-bind="input.props" :default-value="input.el.value" :icon="input.icon" class="w-full" size="lg" />
  <UBadge class="status-badge" v-for="(badge, i) in badges" :key="'tag'+i" :ref="c => capture(badge, c)"
    :color="badge.matches('.error') ? 'error' : 'primary'" variant="soft">{{ badge.textContent }}</UBadge>
  <UCard v-for="(stat, i) in stats" :key="'s'+i" :ref="c => capture(stat.el, c)" as="article">
    <div class="metric"><span>{{ stat.label }}</span><UBadge :color="stat.color" variant="soft" size="lg"><UIcon :name="stat.icon" class="size-5" /></UBadge></div>
    <strong>{{ stat.number }}</strong>
  </UCard>
  <UCard v-for="(panel, i) in panels" :key="'p'+i" :ref="c => capture(panel, c)"
    v-bind="attributes(panel)" :as="panel.localName" :ui="{ body: panel.matches('.course-tile') ? 'p-0 sm:p-0' : 'p-5 sm:p-6' }">
    <span />
  </UCard>
</template>
