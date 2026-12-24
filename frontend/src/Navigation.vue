<script setup>
import { ref } from 'vue'
import ThemeEditor from './ThemeEditor.vue'
const editor = ref()
const appearance = document.documentElement.lang === 'en' ? 'Customize theme' : '自訂主題'

defineProps({ active: String })
const { destinations, name, label, tutorial, logout } = document.getElementById('navigation').dataset
const icons = {
  dashboard: 'i-lucide-layout-dashboard',
  todos: 'i-lucide-list-checks',
  courses: 'i-lucide-book-open',
  grades: 'i-lucide-chart-no-axes-column',
  settings: 'i-lucide-settings-2'
}
const links = JSON.parse(destinations).map(([key, href, title]) => ({
  key, href, title, icon: icons[key]
}))
</script>

<template>
  <a href="/" class="wordmark">
    <UIcon name="i-lucide-graduation-cap" class="emblem" aria-hidden="true" />
    eCourse
  </a>
  <nav class="destinations" :aria-label="label">
    <UButton
      v-for="link in links" :key="link.key" :href="link.href"
      :aria-current="link.key === active ? 'page' : undefined"
      :color="link.key === active ? 'primary' : 'neutral'"
      :variant="link.key === active ? 'soft' : 'ghost'"
      :icon="link.icon" size="lg" class="destination"
    >{{ link.title }}</UButton>
  </nav>
  <div class="profile">
    <UButton color="neutral" variant="ghost" class="guide" icon="i-lucide-palette"
      aria-haspopup="dialog" :aria-label="appearance" :title="appearance" @click="editor.showModal()">
      <span class="guide-label">{{ appearance }}</span>
    </UButton>
    <Teleport to="body">
      <dialog ref="editor" class="theme-drawer" :aria-label="appearance" @click.self="editor.close()">
        <ThemeEditor @close="editor.close()" />
      </dialog>
    </Teleport>
    <UButton color="neutral" variant="ghost" class="guide" icon="i-lucide-circle-help"
             data-action="replay-tutorial" :aria-label="tutorial" :title="tutorial">
      <span class="guide-label">{{ tutorial }}</span>
    </UButton>
    <div class="identity">
      <UAvatar :alt="name" size="sm" class="initials" />
      <span class="username" :title="name">{{ name }}</span>
      <UButton color="neutral" variant="ghost" icon="i-lucide-log-out" class="logout"
               data-action="logout" :aria-label="logout" :title="logout" />
    </div>
  </div>
</template>

<style scoped>
:global(.shell:has(#navigation[data-v-app])) {
  grid-template-columns: clamp(13rem, 18vw, 16rem) minmax(0, 1fr);
}
:global(.shell:has(#navigation[data-v-app]) + .mobile-nav) { display: none; }
:global(.shell > #navigation[data-v-app]) {
  padding: 1.5rem 1rem 1rem;
  background: var(--sidebar);
  border-color: var(--ui-border);
  height: 100dvh;
}
.wordmark {
  display: inline-flex;
  align-items: center;
  gap: .65rem;
  padding: .4rem .65rem;
  color: var(--ui-text-highlighted);
  font-weight: 750;
  font-size: 1.35rem;
  letter-spacing: -.045em;
  text-decoration: none;
}
.emblem { color: var(--ui-primary); width: 1.8rem; height: 1.8rem; }
.destinations { margin: 2rem 0; display: grid; gap: .35rem; }
.destination, .guide, .logout {
  display: flex;
  align-items: center;
  gap: .8rem;
  border: 0;
  border-radius: .65rem;
  padding: .7rem .85rem;
  font-size: .925rem;
  font-weight: 500;
  line-height: 1.5;
  color: var(--ui-text-muted);
  background: transparent;
  justify-content: start;
}
:is(.destination, .guide, .logout):hover {
  background: var(--ui-bg-elevated);
  color: var(--ui-text-highlighted);
}
.destination[aria-current="page"], .initials {
  color: var(--ui-primary);
  background: color-mix(in srgb, var(--ui-primary) 12%, transparent);
  font-weight: 650;
}
.profile { margin-top: auto; }
.guide { width: 100%; font-size: .85rem; }
.identity {
  display: flex;
  align-items: center;
  gap: .6rem;
  border-top: 1px solid var(--ui-border);
  margin-top: .85rem;
  padding: 1rem .35rem 0;
}
.username {
  flex: 1;
  color: var(--ui-text-highlighted);
  font-size: .875rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.logout { padding: .55rem; }
@media (max-width: 780px) {
  :global(.shell > #navigation[data-v-app]) {
    position: static;
    overflow: visible;
    display: flex;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    height: auto;
    padding: .4rem .75rem;
    border: 0;
    border-bottom: 1px solid var(--ui-border);
  }
  .wordmark { padding: 0 .25rem; font-size: 1.15rem; gap: .5rem; }
  .profile { margin: 0; display: flex; }
  .identity { padding: 0; margin: 0; border: none; }
  .initials, .username, .guide-label { display: none; }
  .guide, .logout { width: 44px; height: 44px; padding: 0; justify-content: center; }
  .destinations {
    position: fixed;
    z-index: 15;
    bottom: 0;
    inset-inline: 0;
    margin: 0;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: .15rem;
    background: var(--sidebar);
    border-top: 1px solid var(--ui-border);
    padding: .45rem .5rem calc(.45rem + env(safe-area-inset-bottom));
  }
  .destination {
    flex-direction: column;
    gap: .2rem;
    padding: .4rem 0;
    font-size: clamp(.65rem, 3.1vw, .78rem);
  }
}
</style>
