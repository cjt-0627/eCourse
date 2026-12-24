// Only navigate application pages. Downloads, external links and modified clicks stay native.
function destination(event) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  const link = event.target.closest('a[href]')
  if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self')) return
  const url = new URL(link.href)
  if (url.origin !== location.origin || url.hash) return
  if (/^\/(?:todos|courses(?:\/[^/]+(?:\/[^/]+)?)?|grades|settings\/(?:connections|appearance)|status|(?:items|manual-events|announcements)\/[^/]+)?$/.test(url.pathname)) return url
}

export function installNavigation(mount) {
  const build = document.querySelector('script[src$="/ui/app.js"]').getAttribute('src').slice(0, -'/ui/app.js'.length)
  const root = document.documentElement
  const scroll = new Map()
  let entry = 0
  let nextEntry = 0
  let pending
  let pressed
  history.scrollRestoration = 'manual'
  history.replaceState({ entry }, '', location.href)

  function request(url) {
    const controller = new AbortController()
    const response = fetch(url, {
      headers: { 'X-eCourse-View': 'main' },
      signal: controller.signal, mode: 'same-origin', cache: 'no-store'
    }).catch(() => null)
    return { url, controller, response }
  }

  // Start during the press, without preloading pages the user merely hovers over.
  document.addEventListener('pointerdown', event => {
    pressed?.controller.abort()
    pressed = undefined
    const url = destination(event)
    if (!url || url.href === location.href || !event.target.closest('nav, .settings-tabs')) return
    const start = pressed = request(url)
    setTimeout(() => {
      if (pressed === start) {
        start.controller.abort()
        pressed = undefined
      }
    }, 700)
  })

  async function visit(url, restore) {
    pending?.controller.abort()
    const current = pending = pressed?.url.href === url.href ? pressed : request(url)
    pressed = undefined
    const indicator = setTimeout(() => { root.dataset.loading = 'true' }, 150)
    try {
      const response = await current.response
      if (pending !== current) return
      if (!response?.ok || !response.headers.get('content-type')?.includes('text/html')) throw new Error('Full navigation required')
      const html = await response.text()
      if (pending !== current) return
      const main = new DOMParser().parseFromString(html, 'text/html').querySelector('main[data-view]')
      // Rebuild the shell if the account, language, or deployed assets changed.
      if (!main || main.dataset.build !== build || main.dataset.locale !== document.documentElement.lang ||
          main.dataset.csrf !== document.body.dataset.csrf || main.querySelector('script')) {
        throw new Error('Shell changed')
      }
      const target = new URL(response.url)
      scroll.set(entry, window.scrollY)
      if (restore == null) {
        entry = ++nextEntry
        history.pushState({ entry }, '', target)
      } else {
        entry = restore
        history.replaceState({ entry }, '', target)
      }
      document.title = main.dataset.title
      main.removeAttribute('data-csrf')
      await mount(main)
      main.focus({ preventScroll: true })
      if (restore != null || !target.searchParams.has('item') && !target.searchParams.has('manual')) {
        window.scrollTo({ top: scroll.get(entry) || 0, behavior: 'instant' })
      }
    } catch {
      if (pending !== current) return
      if (restore != null || location.href === url.href) location.replace(url)
      else location.assign(url)
    } finally {
      clearTimeout(indicator)
      if (pending === current) {
        pending = undefined
        delete root.dataset.loading
      }
    }
  }

  document.addEventListener('click', event => {
    const url = destination(event)
    if (!url) return
    event.preventDefault()
    if (url.href === location.href && !pending) return
    visit(url)
  })
  window.addEventListener('popstate', event => {
    if (event.state?.entry != null) visit(new URL(location.href), event.state.entry)
  })
}
