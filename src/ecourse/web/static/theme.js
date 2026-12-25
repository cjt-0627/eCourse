(() => {
  const key = 'ecourse.appearance';
  const styleKey = 'ecourse.style'
  const root = document.documentElement
  const defaults = {primary: 'cyan', neutral: 'slate', font: 'system', radius: 'medium', density: 'normal'}
  function loadStyle(value) {
    let saved
    try { saved = JSON.parse(value) } catch {}
    for (const [key, fallback] of Object.entries(defaults)) {
      root.dataset[key] = typeof saved?.[key] === 'string' ? saved[key] : fallback
    }
  }
  let savedStyle
  try { savedStyle = localStorage.getItem(styleKey) } catch {}
  loadStyle(savedStyle)
  const allowed = ['system', 'light', 'dark'];
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const defaultMode = 'light';
  let preference = defaultMode;
  try { const saved = localStorage.getItem(key); if (allowed.includes(saved)) preference = saved; } catch {}
  function apply() {
    root.dataset.mode = preference;
    document.documentElement.dataset.theme = preference === 'system' ? (system.matches ? 'dark' : 'light') : preference;
    document.documentElement.classList.toggle('dark', document.documentElement.dataset.theme === 'dark');
    document.querySelectorAll('[name="appearance"]').forEach(input => { input.checked = input.value === preference; });
  }
  apply();
  system.addEventListener('change', apply);
  window.addEventListener('storage', event => {
    if (event.key === styleKey || event.key === null) loadStyle(event.newValue);
    if (event.key === key || event.key === null) { preference = allowed.includes(event.newValue) ? event.newValue : defaultMode; apply(); }
  });
  window.ecourseTheme = {
    defaults, defaultMode,
    save(style, mode) {
      if (!allowed.includes(mode)) return false
      const value = JSON.stringify(style)
      loadStyle(value)
      preference = mode
      apply()
      try {
        localStorage.setItem(styleKey, value)
        localStorage.setItem(key, mode)
        return true
      } catch { return false }
    }
  }
  function bindAppearance() {
    apply();
    document.querySelectorAll('[name="appearance"]').forEach(input => input.addEventListener('change', () => {
      if (!allowed.includes(input.value)) return;
      preference = input.value;
      apply();
      const status = document.getElementById('appearance-status');
      const english = document.documentElement.lang === 'en';
      try { localStorage.setItem(key, preference); if (status) status.textContent = english ? 'Saved' : '已儲存'; }
      catch { if (status) status.textContent = english ? 'Applied, but could not be saved.' : '已套用，但無法儲存。'; }
    }));
  }
  document.addEventListener('DOMContentLoaded', bindAppearance)
  document.addEventListener('ecourse:page', bindAppearance)
})();
