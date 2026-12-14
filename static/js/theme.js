(() => {
  const root = document.documentElement;
  // Platform only tunes control styling. Screen space and input drive layout.
  const agent = navigator.userAgent;
  if (/Android/i.test(agent)) root.dataset.platform = 'android';
  else if (/iPhone|iPad|iPod/i.test(agent) ||
           (/Macintosh/i.test(agent) && navigator.maxTouchPoints > 1)) root.dataset.platform = 'ios';
  else if (/Macintosh/i.test(agent)) root.dataset.platform = 'macos';
  else if (/Windows/i.test(agent)) root.dataset.platform = 'windows';

  const system = matchMedia('(prefers-color-scheme: dark)');
  const key = 'firesense-theme';
  let toggle;

  function apply(theme) {
    const dark = theme ? theme === 'dark' : system.matches;
    root.dataset.theme = dark ? 'dark' : 'light';
    if (!toggle) return;
    toggle.title = dark ? 'Switch to light mode' : 'Switch to dark mode';
    toggle.setAttribute('aria-label', toggle.title);
    toggle.innerHTML = '<i data-icon="' + (dark ? 'sun' : 'moon') + '"></i>';
    fillIcons(toggle);
    document.querySelector('meta[name=theme-color]').content = dark ? '#101827' : '#ffffff';
    window.dispatchEvent(new Event('themechange'));
  }

  function load() {
    try { apply(localStorage.getItem(key)); }
    catch { apply(null); }
  }
  load();
  document.addEventListener('DOMContentLoaded', () => {
    const actions = document.querySelector('.nav-actions');
    toggle = document.createElement('button');
    toggle.className = 'btn theme-toggle';
    toggle.id = 'theme-toggle';
    toggle.type = 'button';
    if (actions) actions.insertBefore(toggle, actions.lastElementChild);
    else document.querySelector('.brand').after(toggle);
    toggle.addEventListener('click', () => {
      const theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem(key, theme); } catch { /* Session-only theme. */ }
      apply(theme);
    });
    load();
  });
  system.addEventListener('change', load);
  window.addEventListener('storage', event => { if (event.key === key) load(); });
})();
