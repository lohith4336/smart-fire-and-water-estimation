function byId(id) {
  return document.getElementById(id);
}

function fillIcons(root = document) {
  for (const icon of root.querySelectorAll('[data-icon]')) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const use = document.createElementNS(svg.namespaceURI, 'use');
    use.setAttribute('href', 'icons/ui.svg#' + icon.dataset.icon);
    svg.setAttribute('aria-hidden', 'true');
    svg.append(use);
    icon.replaceChildren(svg);
  }
}
fillIcons();

// Flask redirects .html requests to canonical routes. A static server
// cannot process credentials or submissions.
let previewMode = location.protocol === 'file:' || /(?:\.html|\/static\/)$/i.test(location.pathname);
function showPreviewBar() {
  if (document.querySelector('.preview-bar')) return;
  previewMode = true;
  const bar = document.createElement('div');
  bar.className = 'preview-bar';
  bar.textContent = 'Preview only. Run start_local.ps1 for sign-in and reports.';
  const link = document.createElement('a');
  link.href = 'http://127.0.0.1:5000/' + (location.pathname.split('/').pop() || '').replace(/(?:index)?\.html$/i, '');
  link.textContent = 'Open local app';
  bar.append(link);
  document.querySelector('.topbar').after(bar);
}
document.addEventListener('DOMContentLoaded', () => {
  // Go Live can also serve index.html at / and injects its reload script last.
  const liveServer = Array.from(document.scripts).some(script =>
    !script.src && script.textContent.includes('LiveServer'));
  if (previewMode || liveServer) showPreviewBar();
});

function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function showToast(message, type = 'info') {
  const toast = document.createElement('div');
  toast.className = `toast toast-${type}`;
  toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
  toast.textContent = message;
  byId('toast-container').append(toast);
  setTimeout(() => toast.remove(), 5500);
}

function csrfToken() {
  const cookie = document.cookie.split('; ').find(value => value.startsWith('csrf_access_token='));
  return cookie ? decodeURIComponent(cookie.slice('csrf_access_token='.length)) : '';
}

async function api(path, { method = 'GET', json, body } = {}) {
  if (previewMode) throw new Error('Open the local Flask app to use this feature.');
  const headers = { Accept: 'application/json' };
  if (json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(json);
  }
  if (method !== 'GET' && csrfToken()) headers['X-CSRF-TOKEN'] = csrfToken();
  let response;
  try {
    response = await fetch(path, { method, headers, body, signal: AbortSignal.timeout?.(90000) });
  } catch (error) {
    throw new Error(error.name === 'TimeoutError'
      ? 'The server took too long. Please try again.'
      : 'Cannot reach FireSense. Check your connection and try again.');
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    if (!data && response.status === 404 && ['localhost', '127.0.0.1'].includes(location.hostname)) showPreviewBar();
    const error = new Error(response.status === 429 ? 'Too many requests. Please try again later.' :
      data?.error || `The server request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function addTiles(map) {
  map.attributionControl.setPrefix(false);
  // Rotation and split-screen resizing can resize a card independently of the window.
  const observer = new ResizeObserver(() => map.invalidateSize({ debounceMoveend: true }));
  observer.observe(map.getContainer());
  map.on('unload', () => observer.disconnect());
  const notice = document.createElement('div');
  notice.className = 'map-notice';
  notice.textContent = 'Map tiles unavailable. Check your connection or use coordinates.';
  const layer = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
    referrerPolicy: 'strict-origin-when-cross-origin',
  });
  layer.on('tileerror', () => map.getContainer().append(notice));
  layer.on('tileload', () => notice.remove());
  return layer.addTo(map);
}

function bindActions(eventName, actions) {
  for (const [name, handler] of Object.entries(actions)) {
    for (const element of document.querySelectorAll(`[data-${eventName}="${name}"]`)) {
      element.addEventListener(eventName, handler);
    }
  }
}
