/**
 * TICT Knowledge Database - Frontend application script.
 *
 * Responsibilities:
 * - Maintain lightweight client-side UI state (active page, caches, filters/pagination).
 * - Provide rendering helpers for badges, dialogs, and paginated listings.
 * - Communicate with the backend REST API.
 * - Render dashboard, sources, scraping history, review center, and knowledge views.
 */

const state = {
  page: 'dashboard',
  sources: [],
  proposals: [],
  visible: {},
  searches: { sources: '', runs: '', review_source: '', review_content: '', knowledge: '' },
  knowledgeCategories: [],
  knowledgeFilter: { category: '', branch: '', collection: '' },
  knowledgeLoadToken: 0,
};
const allowedCollections = ['categories', 'branches', 'courses', 'coursesSections', 'sources'];
const hiddenApiKeyMask = '•'.repeat(64);
const knowledgeCollectionLabels = { categories: 'Categories', branches: 'Branches', courses: 'Courses', coursesSections: 'Sections', sources: 'Sources' };
const categoryPalette = ['cat-teal', 'cat-indigo', 'cat-amber', 'cat-rose', 'cat-cyan', 'cat-emerald', 'cat-violet', 'cat-orange'];

/** Return a stable palette class for a category identifier. */
function categoryClass(categoryId) {
  if (!categoryId) return 'cat-none';
  let hash = 0;
  const key = String(categoryId);
  for (let i = 0; i < key.length; i++) hash = ((hash << 5) - hash) + key.charCodeAt(i);
  return categoryPalette[Math.abs(hash) % categoryPalette.length];
}

/** Render a colored badge for a category identifier. */
function categoryBadge(categoryId) {
  const label = categoryId ? String(categoryId) : '—';
  return `<span class="badge category-badge ${categoryClass(categoryId)}">${escapeHtml(label)}</span>`;
}

/** Reset client-side pagination window for a listing key. */
function resetVisible(key) { state.visible[key] = 10; }


const collectionStyles = {
  categories: { cls: 'col-categories', label: 'Categories' },
  branches: { cls: 'col-branches', label: 'Branches' },
  courses: { cls: 'col-courses', label: 'Courses' },
  coursesSections: { cls: 'col-coursessections', label: 'Sections' },
  sources: { cls: 'col-sources', label: 'Sources' },
};

/** Render a colored badge for a target collection. */
function collectionBadge(collection) {
  const key = String(collection || '');
  const meta = collectionStyles[key] || { cls: 'col-default', label: key || '—' };
  return `<span class="badge collection-badge ${meta.cls}">${escapeHtml(meta.label || key)}</span>`;
}

/* -------------------------------------------------------------------------- */
/* Icons and UI primitives                                                    */
/* -------------------------------------------------------------------------- */

const iconShapes = {
  dashboard: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/>',
  sources: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/>',
  history: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  review: '<path d="M9 5h10v16H5V5h2"/><path d="M9 3h6v4H9zM8 13l2 2 4-4"/>',
  knowledge: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7"/>',
  refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.5 9a7 7 0 0 1 11.6-2L20 12M4 12l2.9 5a7 7 0 0 0 11.6-2"/>',
  category: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 1 4 17.5z"/><path d="M4 17.5A2.5 2.5 0 0 1 6.5 15H20M8 7h8M8 10h6"/>',
  branch: '<circle cx="6" cy="5" r="2"/><circle cx="18" cy="7" r="2"/><circle cx="8" cy="19" r="2"/><path d="M8 5h4a4 4 0 0 1 4 4v2M8 17v-4a4 4 0 0 1 4-4h4"/>',
  course: '<path d="m3 8 9-5 9 5-9 5zM6 10v6c3 3 9 3 12 0v-6M21 8v7"/>',
  sections: '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3 6h.01M3 12h.01M3 18h.01"/>',
  enabled: '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5L16 9"/>',
  disable: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  pending: '<path d="M12 8v4l2.5 2"/><circle cx="12" cy="12" r="9"/>',
  new: '<path d="M12 5v14M5 12h14"/>',
  updated: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.5 9a7 7 0 0 1 11.6-2L20 12M4 12l2.9 5a7 7 0 0 0 11.6-2"/>',
  conflict: '<path d="M12 3 2.8 20h18.4z"/><path d="M12 9v4M12 17h.01"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/>',
  view: '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6z"/><circle cx="12" cy="12" r="2.5"/>',
  eyeOff: '<path d="m3 3 18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M9.9 5.2A10.8 10.8 0 0 1 12 5c6.5 0 10 7 10 7a15.7 15.7 0 0 1-3 3.8M6.2 6.2C3.5 8 2 12 2 12s3.5 7 10 7a10 10 0 0 0 4-.8"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v4h1"/>',
  text: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>',
  play: '<path d="m8 5 11 7-11 7z"/>',
  edit: '<path d="m14 5 5 5M4 20l4.5-1 10-10a2.1 2.1 0 0 0-3-3l-10 10z"/>',
  toggle: '<path d="M8 5H6a3 3 0 0 0-3 3v8a3 3 0 0 0 3 3h2M16 5h2a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3h-2"/><circle cx="9" cy="12" r="3"/><circle cx="15" cy="12" r="3"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M5 7l1 14h12l1-14M9 7V4h6v3"/>',
  lock: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3M12 14v3"/>',
  search: '<circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 4.5 4.5"/>',
  key: '<circle cx="8" cy="15" r="3"/><path d="m10.1 12.9 8.4-8.4 2 2-2 2 1.5 1.5-2.2 2.2-1.5-1.5-4.2 4.2"/>',
  download: '<path d="M12 3v12m0 0 4-4m-4 4-4-4"/><path d="M5 17v3h14v-3"/>',
};

function icon(name, size = 20) {
  const shape = iconShapes[name] || iconShapes.knowledge;
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${shape}</svg>`;
}

document.querySelectorAll('.nav-icon[data-icon]').forEach((element) => {
  element.innerHTML = icon(element.dataset.icon);
});
document.querySelectorAll('[data-icon="refresh"]').forEach((element) => {
  element.innerHTML = icon('refresh', 17);
});

/* -------------------------------------------------------------------------- */
/* Error/formatting helpers                                                   */
/* -------------------------------------------------------------------------- */

function formatError(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => {
      const field = Array.isArray(item.loc) ? item.loc.filter((part) => part !== 'body').join('.') : null;
      return field ? `${field}: ${item.msg || JSON.stringify(item)}` : (item.msg || JSON.stringify(item));
    }).join(' · ');
  }
  if (detail && typeof detail === 'object') return detail.msg || JSON.stringify(detail);
  return 'Request failed';
}

/* -------------------------------------------------------------------------- */
/* API client                                                                 */
/* -------------------------------------------------------------------------- */

const SESSION_KEY_STORAGE = 'tict_api_key';
const SESSION_TTL_MS = 60 * 60 * 1000; // 1 hour
let sessionApiKey = '';
const loginOverlay = document.getElementById('login-overlay');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');
const appShell = document.querySelector('.app-shell');

function saveSessionKey(key) {
  try {
    sessionStorage.setItem(SESSION_KEY_STORAGE, JSON.stringify({ key, expiresAt: Date.now() + SESSION_TTL_MS }));
  } catch { /* storage unavailable */ }
}

function loadSessionKey() {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY_STORAGE);
    if (!raw) return '';
    const parsed = JSON.parse(raw);
    if (!parsed || !parsed.key || typeof parsed.expiresAt !== 'number' || Date.now() >= parsed.expiresAt) {
      sessionStorage.removeItem(SESSION_KEY_STORAGE);
      return '';
    }
    return parsed.key;
  } catch {
    try { sessionStorage.removeItem(SESSION_KEY_STORAGE); } catch { /* ignore */ }
    return '';
  }
}

function clearSessionKey() {
  try { sessionStorage.removeItem(SESSION_KEY_STORAGE); } catch { /* ignore */ }
  sessionApiKey = '';
}

function lockApp() {
  clearSessionKey();
  appShell.style.display = 'none';
  if (loginOverlay) loginOverlay.classList.remove('hidden');
}

function unlockApp() {
  appShell.style.display = '';
  if (loginOverlay) loginOverlay.classList.add('hidden');
}

/** Validate a supplied API key by calling a protected endpoint. */
async function validateApiKey(key) {
  try {
    const response = await fetch('/api/dashboard/stats', {
      headers: { Authorization: `Bearer ${key}` },
    });
    if (response.status === 401) return false;
    if (!response.ok) return false;
    await response.json();
    return true;
  } catch {
    return false;
  }
}

const api = {
  async request(url, options = {}) {
    const headers = { 'Content-Type': 'application/json', ...options.headers };
    if (!sessionApiKey) {
      lockApp();
      throw new Error('An API key is required to load this data.');
    }
    headers.Authorization = `Bearer ${sessionApiKey}`;
    let response = await fetch(url, { ...options, headers });
    if (response.status === 401) {
      clearSessionKey();
      lockApp();
      const apiKey = window.prompt('The API key was rejected. Enter a valid key:') || '';
      if (!apiKey) throw new Error('A valid API key is required to load this data.');
      const valid = await validateApiKey(apiKey);
      if (!valid) {
        clearSessionKey();
        lockApp();
        throw new Error('The API key was rejected or revoked. Retry the request and enter a valid key.');
      }
      sessionApiKey = apiKey;
      saveSessionKey(apiKey);
      unlockApp();
      headers.Authorization = `Bearer ${apiKey}`;
      response = await fetch(url, { ...options, headers });
      if (response.status === 401) {
        clearSessionKey();
        lockApp();
        throw new Error('The API key was rejected or revoked. Retry the request and enter a valid key.');
      }
    }
    if (response.status === 401) {
      clearSessionKey();
      lockApp();
      throw new Error('The API key was rejected or revoked. Retry the request and enter a valid key.');
    }
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(formatError(body.detail));
    return body;
  },
  get(url) { return this.request(url); },
  post(url, payload = {}) {
    return this.request(url, { method: 'POST', body: JSON.stringify(payload) });
  },
  put(url, payload) {
    return this.request(url, { method: 'PUT', body: JSON.stringify(payload) });
  },
  patch(url, payload = {}) {
    return this.request(url, { method: 'PATCH', body: JSON.stringify(payload) });
  },
  delete(url) { return this.request(url, { method: 'DELETE' }); },
};

/* -------------------------------------------------------------------------- */
/* Page routing and rendering                                                 */
/* -------------------------------------------------------------------------- */

const pageMap = Object.fromEntries(
  ['dashboard', 'sources', 'history', 'review', 'knowledge', 'api-keys']
    .map((key) => [key, document.getElementById(`${key}-page`)]),
);

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function formatDate(value) {
  if (!value) return 'Not available';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? escapeHtml(value) : date.toLocaleString();
}

/** Format a future ISO timestamp as a relative countdown ("in 6 days 12h"). */
function formatCountdown(isoValue) {
  if (!isoValue) return 'Not scheduled';
  const target = new Date(isoValue).getTime();
  if (Number.isNaN(target)) return 'Not scheduled';
  const diffMs = target - Date.now();
  if (diffMs <= 0) return 'Overdue';
  const seconds = Math.floor(diffMs / 1000);
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  if (days > 0) return `in ${days} day${days === 1 ? '' : 's'} ${hours % 24}h`;
  if (hours > 0) return `in ${hours} hour${hours === 1 ? '' : 's'} ${minutes % 60}m`;
  if (minutes > 0) return `in ${minutes} minute${minutes === 1 ? '' : 's'}`;
  return `in ${seconds} second${seconds === 1 ? '' : 's'}`;
}

function badge(value) {
  const safe = escapeHtml(value || 'unknown');
  return `<span class="badge ${safe.toLowerCase()}">${safe}</span>`;
}

function comparisonPanel(heading, record, comparisonRecord) {
  const keys = new Set([
    ...Object.keys(comparisonRecord || {}),
    ...Object.keys(record || {}),
  ]);
  const fields = [...keys]
    .filter((key) => key !== 'id' && key !== 'target_collection')
    .map((key) => {
      const current = record?.[key];
      const compared = comparisonRecord?.[key];
      const changed = JSON.stringify(current) !== JSON.stringify(compared);
      const value = current === undefined ? '—' : JSON.stringify(current);
      return `<div class="comparison-field ${changed ? 'diff-highlight' : ''}">
        <strong>${escapeHtml(key)}</strong><span>${escapeHtml(value)}</span>
      </div>`;
    }).join('');
  return `<div class="compare-box"><h4>${heading}</h4>${fields || '<p>—</p>'}</div>`;
}

function notify(message, type = 'success') {
  const toast = document.createElement('div');
  toast.textContent = message;
  Object.assign(toast.style, {
    position: 'fixed', right: '20px', bottom: '20px', padding: '12px 16px',
    borderRadius: '10px', color: '#fff', zIndex: '20',
    background: type === 'error' ? '#ef4444' : '#10b981',
  });
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 3000);
}

/** Ensure a listing has a valid visible count within [step, total]. */
function ensureVisible(key, total, step = 10) {
  if (!state.visible[key] || state.visible[key] < step) state.visible[key] = step;
  if (state.visible[key] > total) state.visible[key] = total || step;
  return state.visible[key];
}

/** Render a 'Load more' control when additional items are available. */
function loadMoreControl(key, shown, total, label = 'items') {
  if (shown >= total) return '';
  const next = Math.min(10, total - shown);
  return `<div class="load-more-wrap"><button class="secondary-btn load-more-btn" data-load-more="${key}">Load more (${next} more, ${shown} of ${total} ${label})</button></div>`;
}

/** Bind click handlers for load-more controls within a container. */
function bindLoadMore(container, rerender) {
  container.querySelectorAll('[data-load-more]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.dataset.loadMore;
      state.visible[key] = (state.visible[key] || 10) + 10;
      rerender();
    });
  });
}

function showPage(name, loadData = true) {
  state.page = name;
  state.pageDataLoaded = loadData;
  document.querySelectorAll('.nav-item').forEach((button) => {
    button.classList.toggle('active', button.dataset.page === name);
  });
  document.querySelectorAll('.page').forEach((page) => page.classList.remove('active'));
  pageMap[name].classList.add('active');
  document.getElementById('page-title').textContent = {
    dashboard: 'Dashboard', sources: 'Sources', history: 'Scraping History',
    review: 'Review Center', knowledge: 'Knowledge Database', 'api-keys': 'API Keys',
  }[name];
  if (loadData) {
    renderPage(name);
  } else {
    const labels = { dashboard: 'dashboard', sources: 'sources', history: 'scraping history', review: 'review center', knowledge: 'knowledge database', 'api-keys': 'API keys' };
    pageMap[name].innerHTML = `<div class="panel"><p>${escapeHtml(labels[name] || 'page')} data has not been requested yet.</p><button class="primary-btn" type="button" data-load-page="${escapeHtml(name)}">Load ${escapeHtml(labels[name] || 'page')} data</button></div>`;
  }
}

/**
 * Capture the focused element's id + value before a re-render destroys it,
 * then restore focus to the recreated element after the new DOM is in place.
 * Without this, typing in a search box is interrupted on every keystroke
 * because the async render wipes the input node before the fetch resolves.
 */
function preserveFocus(renders) {
  const active = document.activeElement;
  const saved = (active && active.id)
    ? { id: active.id, value: active.value, start: active.selectionStart, end: active.selectionEnd }
    : null;
  renders();
  if (!saved) return;
  const restore = () => {
    const el = document.getElementById(saved.id);
    if (el && el.value !== undefined) {
      el.value = saved.value;
      if (el.setSelectionRange) el.setSelectionRange(saved.start, saved.end);
      el.focus();
    }
  };
  // Restore on next frame so the new element exists.
  requestAnimationFrame(restore);
}

function renderPage(name) {
  if (name === 'sources') {
    // Render the page shell without requesting protected data on page open.
    state.schedulerEnabled = state.schedulerEnabled ?? true;
    renderSources();
    return;
  }
  if (name === 'dashboard') renderDashboard();
  if (name === 'history') renderHistory();
  if (name === 'review') renderReview();
  if (name === 'knowledge') renderKnowledge();
  if (name === 'api-keys') renderApiKeys();
}

/* -------------------------------------------------------------------------- */
/* Page renderers                                                             */
/* -------------------------------------------------------------------------- */

async function renderApiKeys(newlyCreatedKey = '', searchQuery = '') {
  const container = pageMap['api-keys'];
  container.innerHTML = '<div class="panel">Loading API keys…</div>';
  try {
    const data = await api.get('/api/api-keys');
    const keys = data.api_keys || [];
    const filteredKeys = keys;
    container.innerHTML = `
      <section class="panel api-keys-intro">
        <div class="panel-heading"><div><h3>Manage API keys</h3><p>Create keys for integrations and revoke keys that should no longer have access. Secret values are only shown once.</p></div><span class="source-count">${keys.filter((key) => key.active && !key.expired).length} enabled</span></div>
      </section>
      <section class="panel api-key-create-panel">
        <div class="api-key-create-heading"><span class="api-key-step">${icon('key', 18)}</span><div><h3>Create a new key</h3><p>Give the key a name to remember what uses it. You can copy it once after it is created.</p></div></div>
        <form id="api-key-create-form" class="api-key-create-form">
          <label class="login-field"><span>Key name</span><input name="name" maxlength="100" placeholder="e.g. Website integration" value="${escapeHtml(searchQuery.startsWith('new:') ? searchQuery.slice(4) : '')}" required /></label>
          <button class="primary-btn" type="submit">${icon('lock', 16)} Generate secure key</button>
        </form>
        <div id="new-api-key" class="new-api-key-result" ${newlyCreatedKey ? '' : 'hidden'}>${newlyCreatedKey ? `<strong>New key created. Reveal it to verify, then copy and store it safely.</strong><div class="api-key-copy-row"><input class="api-key-secret-input" id="created-api-key-value" type="password" value="${hiddenApiKeyMask}" readonly data-visible="false" aria-label="Hidden newly created API key" /><button class="api-key-icon-btn" type="button" id="reveal-created-api-key" aria-label="Show API key" title="Show API key">${icon('view', 17)}</button><button class="secondary-btn" type="button" id="copy-api-key">Copy key</button></div>` : ''}</div>
      </section>
      <section class="panel api-key-list-panel">
        <div class="panel-heading"><div><h3>Existing keys</h3></div></div>
        <label class="api-key-search"><span class="sr-only">Search API keys</span><span class="api-key-search-icon">${icon('search', 18)}</span><input id="api-key-search" type="search" placeholder="Search by name, key ID, or status…" value="${escapeHtml(searchQuery.startsWith('new:') ? '' : searchQuery)}" autocomplete="off" /></label>
        ${filteredKeys.length ? `<div class="table-wrap"><table><thead><tr><th>Name</th><th>API key</th><th>Status</th><th>Created</th><th>Expires</th><th>Actions</th></tr></thead><tbody>${filteredKeys.map((key) => {
          const status = key.expired ? 'Expired' : key.active ? 'Enabled' : 'Disabled';
          const enabled = key.active && !key.expired;
          const name = `${escapeHtml(key.name)}${key.legacy ? ' <small>(legacy key)</small>' : ''}`;
          const searchText = `${key.name} ${key.id} ${key.legacy ? 'legacy' : ''} ${status}`.toLocaleLowerCase();
          const secretCell = key.revealable
            ? `<div class="api-key-secret-cell"><input class="api-key-secret-input" type="password" value="${hiddenApiKeyMask}" readonly data-key-value="${escapeHtml(key.id)}" data-visible="false" aria-label="Hidden API key" /><button class="api-key-icon-btn" type="button" data-reveal-key="${escapeHtml(key.id)}" aria-label="Show API key" title="Show API key">${icon('view', 17)}</button><button class="api-key-icon-btn" type="button" data-copy-key="${escapeHtml(key.id)}" aria-label="Copy API key" title="Copy API key">${icon('copy', 17)}</button></div>`
            : `<span class="muted" title="This key was created before encrypted recovery was enabled.">${key.active ? 'Unavailable (create a replacement key)' : 'Unavailable (legacy key)'}</span>`;
          return `<tr data-api-key-row data-search="${escapeHtml(searchText)}"><td><strong>${name}</strong></td><td>${secretCell}</td><td><span class="source-status ${enabled ? 'is-enabled' : 'is-disabled'}"><span></span>${status}</span></td><td>${formatDate(key.created_at)}</td><td>${key.expires_at ? formatDate(key.expires_at) : 'Never'}</td><td>
            ${!key.expired
              ? `<div class="source-actions"><button class="action-btn toggle-action ${enabled ? 'is-on' : 'is-off'}" type="button" data-toggle-key="${escapeHtml(key.id)}" title="${enabled ? 'Disable this API key' : 'Enable this API key'}" aria-label="${enabled ? 'Disable key' : 'Enable key'}">${icon(enabled ? 'disable' : 'enabled', 16)}</button> <button class="action-btn delete-action" type="button" data-delete-key="${escapeHtml(key.id)}" title="Delete this API key" aria-label="Delete key">${icon('trash', 16)}</button></div>`
              : '—'}
          </td></tr>`;
        }).join('')}</tbody></table></div><p class="api-key-empty" id="api-key-no-results" hidden>No API keys match your search. Try a different name, ID, or status.</p>` : '<p class="api-key-empty">No API keys yet. Create your first key above.</p>'}
        <p class="api-key-result-count" id="api-key-result-count">Showing ${filteredKeys.length} of ${keys.length} keys</p>
      </section>`;

    const searchInput = container.querySelector('#api-key-search');
    searchInput.addEventListener('input', () => {
      const query = searchInput.value.trim().toLocaleLowerCase();
      const rows = [...container.querySelectorAll('[data-api-key-row]')];
      let visibleCount = 0;
      rows.forEach((row) => {
        const matches = row.dataset.search.includes(query);
        row.hidden = !matches;
        if (matches) visibleCount += 1;
      });
      const resultCount = container.querySelector('#api-key-result-count');
      const noResults = container.querySelector('#api-key-no-results');
      if (resultCount) resultCount.textContent = `Showing ${visibleCount} of ${keys.length} keys`;
      if (noResults) noResults.hidden = visibleCount > 0;
    });

    if (newlyCreatedKey) {
      const createdValue = container.querySelector('#created-api-key-value');
      const createdReveal = container.querySelector('#reveal-created-api-key');
      createdReveal.addEventListener('click', () => {
        const visible = createdValue.dataset.visible !== 'true';
        createdValue.value = visible ? newlyCreatedKey : hiddenApiKeyMask;
        createdValue.type = visible ? 'text' : 'password';
        createdValue.dataset.visible = String(visible);
        createdReveal.innerHTML = icon(visible ? 'eyeOff' : 'view', 17);
        createdReveal.setAttribute('aria-label', visible ? 'Hide API key' : 'Show API key');
        createdReveal.title = visible ? 'Hide API key' : 'Show API key';
      });
      container.querySelector('#copy-api-key').addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(newlyCreatedKey);
          notify('API key copied to clipboard. Store it somewhere safe; it cannot be recovered later if lost.');
        } catch {
          notify('Clipboard access unavailable. Reveal the key and copy it manually.', 'error');
        }
      });
    }

    const form = container.querySelector('#api-key-create-form');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const submit = form.querySelector('button[type="submit"]');
      submit.disabled = true;
      try {
        const name = form.elements.name.value.trim();
        if (!name) {
          form.elements.name.focus();
          notify('Enter a name for this key first.', 'error');
          submit.disabled = false;
          return;
        }
        const result = await api.post('/api/api-keys', { name });
        await renderApiKeys(result.api_key, 'new:');
        notify('Secure API key created. Copy and save it now.');
      } catch (error) {
        notify(error.message, 'error');
        submit.disabled = false;
      }
    });

    container.querySelectorAll('[data-reveal-key]').forEach((button) => {
      button.addEventListener('click', async () => {
        const keyId = button.dataset.revealKey;
        const keyValue = container.querySelector(`[data-key-value="${CSS.escape(keyId)}"]`);
        if (!keyValue) return;
        if (keyValue.dataset.visible === 'true') {
          keyValue.value = hiddenApiKeyMask;
          keyValue.type = 'password';
          keyValue.dataset.visible = 'false';
          button.innerHTML = icon('view', 17);
          button.setAttribute('aria-label', 'Show API key');
          button.title = 'Show API key';
          return;
        }
        button.disabled = true;
        try {
          const result = await api.post(`/api/api-keys/${encodeURIComponent(keyId)}/reveal`);
          keyValue.value = result.api_key;
          keyValue.type = 'text';
          keyValue.dataset.visible = 'true';
          button.innerHTML = icon('eyeOff', 17);
          button.setAttribute('aria-label', 'Hide API key');
          button.title = 'Hide API key';
        } catch (error) {
          notify(error.message, 'error');
        } finally {
          button.disabled = false;
        }
      });
    });

    container.querySelectorAll('[data-copy-key]').forEach((button) => {
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          const result = await api.post(`/api/api-keys/${encodeURIComponent(button.dataset.copyKey)}/reveal`);
          await navigator.clipboard.writeText(result.api_key);
          notify('API key copied to clipboard.');
        } catch (error) {
          notify(error.message || 'Could not copy the API key. Check clipboard permissions.', 'error');
        } finally {
          button.disabled = false;
        }
      });
    });

    container.querySelectorAll('[data-toggle-key]').forEach((button) => {
      button.addEventListener('click', async () => {
        const keyId = button.dataset.toggleKey;
        const key = keys.find((item) => item.id === keyId);
        if (!key) return;
        const enable = !key.active;
        button.disabled = true;
        try {
          await api.patch(`/api/api-keys/${encodeURIComponent(keyId)}/toggle`, { enabled: enable });
          notify(`API key ${enable ? 'enabled' : 'disabled'}.`);
          renderApiKeys('', searchQuery);
        } catch (error) {
          notify(error.message, 'error');
          button.disabled = false;
        }
      });
    });

    container.querySelectorAll('[data-delete-key]').forEach((button) => {
      button.addEventListener('click', async () => {
        const keyId = button.dataset.deleteKey;
        const key = keys.find((item) => item.id === keyId);
        if (!key || !window.confirm(`Delete the API key “${key.name}” permanently? This cannot be undone.`)) return;
        button.disabled = true;
        try {
          await api.delete(`/api/api-keys/${encodeURIComponent(keyId)}`);
          notify('API key deleted.');
          renderApiKeys('', searchQuery);
        } catch (error) {
          notify(error.message, 'error');
          button.disabled = false;
        }
      });
    });
  } catch (error) {
    container.innerHTML = `<div class="panel"><h3>Could not load API keys</h3><p>${escapeHtml(error.message)}</p></div>`;
  }
}

async function renderDashboard() {
  const container = pageMap.dashboard;
  const refreshToken = (state.dashboardRefreshToken || 0) + 1;
  state.dashboardRefreshToken = refreshToken;
  if (container.dataset.dashboardRendered !== 'true') container.innerHTML = '<div class="panel">Loading dashboard…</div>';
  try {
    const [stats, logData] = await Promise.all([
      api.get('/api/dashboard/stats'),
      api.get('/api/logs?limit=100'),
    ]);
    if (state.dashboardRefreshToken !== refreshToken || state.page !== 'dashboard') return;
    const counts = stats.collections;
    const logs = logData.logs || [];
    const totalKnowledge = Object.values(counts).reduce((total, count) => total + count, 0) + (stats.sources || 0);
    const vtStatus = stats.virustotal || { configured: false, message: 'VirusTotal configuration status unavailable.' };
    container.innerHTML = `
      <section class="dashboard-intro">
        <div><span class="eyebrow">TICT OVERVIEW</span><h3>Welcome back</h3><p>Review your knowledge, sources, and proposed changes at a glance.</p></div>
        <div class="intro-mark">${icon('knowledge', 25)}</div>
      </section>
      <div class="overview-grid">
        <article class="stat-card">
          <div class="stat-card-top"><span class="stat-icon">${icon('knowledge')}</span><span class="label">Knowledge items</span></div>
          <div class="value">${totalKnowledge}</div>
          <div class="stat-caption">${counts.categories} categories · ${counts.branches} branches · ${counts.courses} courses · ${counts.coursesSections} sections · ${stats.sources || 0} sources</div>
        </article>
        <article class="stat-card">
          <div class="stat-card-top"><span class="stat-icon is-green">${icon('sources')}</span><span class="label">Active sources</span></div>
          <div class="value">${stats.active_sources}<span class="value-suffix"> / ${stats.total_sources}</span></div>
          <div class="stat-caption">${stats.pending_source_proposals} source requests awaiting approval</div>
        </article>
        <article class="stat-card">
          <div class="stat-card-top"><span class="stat-icon is-orange">${icon('pending')}</span><span class="label">Pending review</span></div>
          <div class="value">${stats.pending_proposals}</div>
          <div class="stat-caption">${stats.new_proposals} new · ${stats.updated_proposals} updated · ${stats.conflicts} conflicts</div>
        </article>
      </div>
      <section class="panel security-status-panel ${vtStatus.configured ? 'is-configured' : 'is-unconfigured'}">
        <div class="security-status-indicator">${vtStatus.configured ? 'CONNECTED' : 'NOT CONFIGURED'}</div>
        <div><span class="eyebrow">SOURCE SECURITY</span><h3>VirusTotal</h3><p>${escapeHtml(vtStatus.message)}</p></div>
      </section>
      <section class="panel compact-overview">
        <div class="compact-overview-heading"><span class="summary-icon">${icon('category')}</span><div><h3>Knowledge by type</h3><p>Approved items in the TICT database</p></div></div>
        <div class="type-counts">
          <div><span>Categories</span><strong>${counts.categories}</strong></div>
          <div><span>Branches</span><strong>${counts.branches}</strong></div>
          <div><span>Courses</span><strong>${counts.courses}</strong></div>
          <div><span>Course sections</span><strong>${counts.coursesSections}</strong></div>
          <div><span>Sources</span><strong>${stats.sources || 0}</strong></div>
        </div>
      </section>
      <div class="dashboard-bottom">
        <article class="panel summary-panel"><span class="summary-icon">${icon('history')}</span>
          <div><h3>Scraping history</h3><p>${stats.total_scraping_runs} runs completed</p></div>
        </article>
        <article class="panel summary-panel"><span class="summary-icon">${icon('pending')}</span>
          <div><h3>Latest scrape</h3><p>${stats.last_scraping_execution ? formatDate(stats.last_scraping_execution.started_at) : 'No runs yet'}</p></div>
        </article>
      </div>
      <section class="panel dashboard-logs-panel">
        <div class="panel-heading"><div><h3>Application logs</h3><p>Recent API requests and errors · newest 100 entries</p></div><span class="source-count">${logs.length} entries</span></div>
        <pre class="dashboard-log-list">${logs.length ? logs.map((entry) => escapeHtml(entry.line)).join('\n') : 'No logs recorded yet.'}</pre>
      </section>`;
    container.dataset.dashboardRendered = 'true';
  } catch (error) {
    if (state.dashboardRefreshToken === refreshToken) container.innerHTML = `<div class="panel">${escapeHtml(error.message)}</div>`;
  }
}

/* -------------------------------------------------------------------------- */
/* Forms, content extraction, and dialogs                                     */
/* -------------------------------------------------------------------------- */

function readSourceForm(form) {
  const data = new FormData(form);
  const source = {
    name: data.get('name'),
    url: data.get('url'),
    enabled: true,
  };
  return source;
}

function editableSource(source, overrides = {}) {
  const values = {
    name: source.name,
    url: source.url,
    enabled: source.enabled,
  };
  return { ...values, ...overrides };
}

function extractTextFromHtml(html) {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  // Remove script, style, and other non-content tags
  doc.querySelectorAll('script, style, noscript, iframe, nav, header, footer, aside, form').forEach(el => el.remove());
  return doc.body?.innerText?.trim() || doc.documentElement?.innerText?.trim() || '';
}

function getFullTextFromScrape(data) {
  const scraped = data.scraped || data.scraped_payload || data.proposal?.payload || {};
  const run = data.run || {};
  if (scraped._full_text && String(scraped._full_text).trim()) return String(scraped._full_text).trim();
  const runScraped = run?.scraped_payload || {};
  if (runScraped._full_text && String(runScraped._full_text).trim()) return String(runScraped._full_text).trim();
  const raw = runScraped._raw_html || runScraped.raw_html || scraped._raw_html;
  if (raw) {
    const text = extractTextFromHtml(raw);
    if (text) return text;
  }
  const parts = ['body', 'summary', 'description']
    .map((k) => scraped[k] || runScraped[k])
    .filter((v) => v && String(v).trim());
  return parts.join('\n\n');
}

function openContentDialog(title, meta, bodyHtml) {
  document.getElementById('scraped-content-title').textContent = title;
  document.getElementById('scraped-content-meta').textContent = meta || '';
  document.getElementById('scraped-content-body').innerHTML = bodyHtml;
  const dialog = document.getElementById('scraped-content-dialog');
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else notify('This browser does not support the content dialog.', 'error');
}

function showSourceInfo(data) {
  const scraped = data.scraped || data.scraped_payload || data.proposal?.payload;
  const run = data.run;
  const sourceName = data.source_name || 'Source';
  const sourceUrl = data.source_url || '';
  if (!scraped) {
    notify('No scraped content is available.', 'error');
    return;
  }
  const title = scraped.title || scraped.name || 'Source info';
  const meta = `${sourceName} · ${sourceUrl} · ${formatDate(run?.completed_at || run?.started_at)}`;
  const fields = [
    ['Title', scraped.title || scraped.name || '—'],
    ['Source', sourceName],
    ['URL', sourceUrl],
    ['Scraped at', formatDate(run?.completed_at || run?.started_at)],
    ['Status', run?.status || '—'],
    ['Items found', run?.items_found ?? '—'],
    ['Items processed', run?.items_processed ?? '—'],
  ];
  const infoGrid = fields.map(([k, v]) => `<div class="comparison-field"><strong>${escapeHtml(k)}</strong><span>${escapeHtml(v)}</span></div>`).join('');
  const otherFields = Object.fromEntries(
    Object.entries(scraped).filter(([key]) => !['summary', 'body', 'description', '_raw_html', '_full_text'].includes(key)),
  );
  const summaryPreview = scraped.summary ? `<section class="scraped-field"><h3>Summary (preview)</h3><div class="scraped-text">${escapeHtml(String(scraped.summary).slice(0, 800))}${String(scraped.summary).length > 800 ? '…' : ''}</div></section>` : '';
  const bodyHtml = `<section class="scraped-field"><h3>Scrape details</h3>${infoGrid}</section>${summaryPreview}<details class="scraped-metadata"><summary>Extracted fields (JSON)</summary><pre>${escapeHtml(JSON.stringify(otherFields, null, 2))}</pre></details>`;
  openContentDialog(title, meta, bodyHtml);
}

function showFullText(data) {
  const scraped = data.scraped || data.scraped_payload || data.proposal?.payload;
  const run = data.run;
  const sourceName = data.source_name || 'Source';
  const sourceUrl = data.source_url || '';
  if (!scraped) {
    notify('No scraped content is available.', 'error');
    return;
  }
  const title = scraped.title || scraped.name || 'Full text';
  const meta = `${sourceName} · ${sourceUrl} · ${formatDate(run?.completed_at || run?.started_at)}`;
  const fullText = getFullTextFromScrape(data);
  if (!fullText) {
    notify('No text content is available for this source.', 'error');
    return;
  }
  const bodyHtml = `<section class="scraped-field"><h3>Full text content</h3><div class="scraped-text" style="white-space: pre-wrap; font-family: inherit;">${escapeHtml(fullText)}</div></section>`;
  openContentDialog(title, meta, bodyHtml);
}

function showScrapedContent(data) {
  // Backwards-compatible default used by history/review flows
  showSourceInfo(data);
}

function showVersionHistory(recordTitle, versions) {
  if (!versions || !versions.length) {
    openContentDialog('Version history', recordTitle, '<div class="empty-state">No version history is available for this record.</div>');
    return;
  }
  const bodyHtml = versions.map((version) => {
    const snapshot = version.snapshot || {};
    const entries = Object.entries(snapshot).filter(([k]) => k !== 'id' && k !== '_id');
    const fields = entries.map(([k, v]) => {
      const value = typeof v === 'object' ? JSON.stringify(v, null, 2) : String(v ?? '');
      return `<div class="comparison-field"><strong>${escapeHtml(k)}</strong><span>${escapeHtml(value || '—')}</span></div>`;
    }).join('');
    return `<section class="scraped-field version-card">
      <div class="panel-heading"><div><h3>Version ${escapeHtml(version.version_number ?? '?')}</h3><p class="muted">Approved ${formatDate(version.approved_at)}</p></div></div>
      ${fields || '<p class="muted">No snapshot fields available.</p>'}
    </section>`;
  }).join('');
  openContentDialog('Version history', `${recordTitle} · ${versions.length} version${versions.length === 1 ? '' : 's'}`, `<div class="version-history">${bodyHtml}</div>`);
}

document.getElementById('close-content-dialog').addEventListener('click', () => {
  document.getElementById('scraped-content-dialog').close();
});

async function renderSources() {
  const container = pageMap.sources;
  container.innerHTML = '<div class="panel">Loading sources…</div>';
  try {
    const sources = (await api.get('/api/sources')).map((source) => ({
      ...source,
      enabled: source.enabled ?? source.active ?? true,
    }));
    state.sources = sources;
    const query = (state.searches.sources || '').trim().toLowerCase();
    const filtered = query ? sources.filter((s) => [s.name, s.url, s.enabled ? 'enabled' : 'disabled', s.last_scraped_at].filter(Boolean).some((v) => String(v).toLowerCase().includes(query))) : sources;
    const shown = ensureVisible('sources', filtered.length, 10);
    const rows = filtered.slice(0, shown).map((source) => `
      <tr>
        <td><div class="source-name-cell"><span class="source-avatar">${icon('globe', 19)}</span><div><strong>${escapeHtml(source.name)}</strong></div></div></td>
        <td><a class="source-url" href="${escapeHtml(source.url)}" target="_blank" rel="noreferrer" title="${escapeHtml(source.url)}">${escapeHtml(source.url)}</a></td>
        <td><span class="source-status ${source.enabled ? 'is-enabled' : 'is-disabled'}"><span></span>${source.enabled ? 'Enabled' : 'Disabled'}</span></td>
        <td>${formatDate(source.last_scraped_at)}</td>
        <td>${!source.enabled
          ? '<span class="next-scrape is-paused">Paused while disabled</span>'
          : source.next_scheduled_at
            ? `<div class="next-scrape-card"><span class="next-scrape-indicator" aria-hidden="true"></span><div><strong class="next-scrape" data-next-at="${escapeHtml(source.next_scheduled_at)}">${escapeHtml(formatCountdown(source.next_scheduled_at))}</strong><small title="${escapeHtml(formatDate(source.next_scheduled_at))}">Next automatic scrape</small></div></div>`
            : '<span class="muted">Not scheduled</span>'}</td>
 
        <td><div class="source-actions">
          <button class="action-btn info-action" data-source-action="info" data-id="${escapeHtml(source.id)}" title="Info" aria-label="Info">${icon('info', 16)}</button>
          <button class="action-btn text-action" data-source-action="fulltext" data-id="${escapeHtml(source.id)}" title="Full text" aria-label="Full text">${icon('text', 16)}</button>
          <button class="action-btn scrape-action" data-source-action="scrape" data-id="${escapeHtml(source.id)}" ${!source.enabled ? 'disabled' : ''} title="Scrape" aria-label="Scrape">${icon('play', 16)}</button>
          <button class="action-btn edit-action" data-source-action="edit" data-id="${escapeHtml(source.id)}" title="Edit" aria-label="Edit">${icon('edit', 16)}</button>
          <button class="action-btn toggle-action ${source.enabled ? 'is-on' : 'is-off'}" data-source-action="toggle" data-id="${escapeHtml(source.id)}" title="${source.enabled ? 'Disable this source' : 'Enable this source'}" aria-label="${source.enabled ? 'Disable source' : 'Enable source'}">${icon(source.enabled ? 'disable' : 'enabled', 16)}</button>
          <button class="action-btn delete-action" data-source-action="delete" data-id="${escapeHtml(source.id)}" title="Delete" aria-label="Delete">${icon('trash', 16)}</button>
        </div></td>
      </tr>`).join('');
    container.innerHTML = `
      <div class="panel sources-panel"><div class="panel-heading"><div><h3>Configured Sources</h3><p>Manage approved websites and view the latest extracted content.</p></div><div class="source-heading-actions"><span class="source-count">${filtered.length}${filtered.length !== sources.length ? ` / ${sources.length}` : ''} sources</span><button id="show-source-form" class="primary-btn">${icon('new', 16)} Add source</button></div></div>
        <div class="listing-toolbar">
        <label class="listing-search">Search sources<input id="sources-search" type="search" placeholder="Search by name, URL, status..." value="${escapeHtml(state.searches.sources || '')}" /></label>
        <div class="scheduler-switch-wrap">
          <span class="scheduler-label" id="scheduler-countdown-label">Auto-scrape every 7 days</span>
          <label class="switch"><input type="checkbox" id="scheduler-enabled" ${state.schedulerEnabled ? 'checked' : ''} /><span class="slider"></span></label>
        </div>
      </div>
        <div class="table-wrap">
        <table><thead><tr><th>Source</th><th>Website</th><th>Status</th><th>Last scraped</th><th>Next scrape</th><th>Actions</th></tr></thead>
        <tbody>${rows || `<tr><td colspan="6"><div class="empty-state">${sources.length ? 'No sources match this search.' : 'No approved sources yet.'}</div></td></tr>`}</tbody></table>
      </div>${loadMoreControl('sources', shown, filtered.length, 'sources')}</div>
      <div id="source-form-panel" class="panel" hidden>
        <div class="panel-heading"><div><h3>Add Source</h3><p>Just give it a name and a URL. The scraper automatically extracts all content and creates review proposals.</p></div><button id="hide-source-form" class="secondary-btn" type="button">Cancel</button></div>
        <form id="source-form" class="source-form">
          <div class="grid two-columns">
            <label>Name<input name="name" required /></label>
            <label>URL<input name="url" type="url" required /></label>
          </div>
          <div class="button-row">
            <button type="submit" class="primary-btn">Submit for approval</button>
          </div>
        </form>
      </div>
      `;

    const searchInput = container.querySelector('#sources-search');
    if (searchInput) {
      searchInput.addEventListener('input', () => { state.searches.sources = searchInput.value; resetVisible('sources'); preserveFocus(renderSources); });
      searchInput.focus();
      searchInput.setSelectionRange(searchInput.value.length, searchInput.value.length);
    }
    const schedulerToggle = container.querySelector('#scheduler-enabled');
    if (schedulerToggle) {
      schedulerToggle.addEventListener('change', async () => {
        state.schedulerEnabled = schedulerToggle.checked;
        try {
          await api.post('/api/scheduler/toggle', { enabled: state.schedulerEnabled });
          notify(state.schedulerEnabled ? 'Auto-scrape enabled.' : 'Auto-scrape disabled.');
        } catch (error) { notify(error.message, 'error'); }
      });
    }
    // Live countdown: show the exact time remaining until the next scrape.
    const countdownLabel = container.querySelector('#scheduler-countdown-label');
    if (countdownLabel) {
      const nextAt = sources
        .filter((source) => source.enabled)
        .map((source) => source.next_scheduled_at)
        .filter(Boolean)
        .sort()
        .shift();
      const updateCountdown = () => {
        container.querySelectorAll('.next-scrape[data-next-at]').forEach((element) => {
          element.textContent = formatCountdown(element.dataset.nextAt);
        });
        if (!state.schedulerEnabled) { countdownLabel.textContent = 'Auto-scrape paused'; return; }
        if (!nextAt) { countdownLabel.textContent = 'Auto-scrape every 7 days'; return; }
        countdownLabel.textContent = `Next auto-scrape ${formatCountdown(nextAt)}`;
      };
      updateCountdown();
      const countdownTimer = setInterval(updateCountdown, 60_000);
      // Clear the interval when the page is left so we don't leak timers.
      const observer = new MutationObserver(() => {
        if (!container.querySelector('#scheduler-countdown-label')) {
          clearInterval(countdownTimer);
          observer.disconnect();
        }
      });
      observer.observe(container, { childList: true, subtree: true });
    }
    const formPanel = container.querySelector('#source-form-panel');
    const form = container.querySelector('#source-form');
    container.querySelector('#show-source-form').addEventListener('click', () => {
      formPanel.hidden = false;
      formPanel.scrollIntoView({ behavior: 'smooth', block: 'start' });
      form.elements.name.focus();
    });
    container.querySelector('#hide-source-form').addEventListener('click', () => {
      formPanel.hidden = true;
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api.post('/api/sources', readSourceForm(form));
        notify('Source submitted for approval. It will be available for scraping after approval.');
        renderSources();
      } catch (error) { notify(error.message, 'error'); }
    });
    bindLoadMore(container, renderSources);
    container.querySelectorAll('[data-source-action]').forEach((button) => {
      button.addEventListener('click', async () => {
        const source = state.sources.find((item) => item.id === button.dataset.id);
        if (!source) return;
        const action = button.dataset.sourceAction;
        try {
          if (action === 'scrape') {
            button.disabled = true;
            button.classList.add('is-loading');
            button.innerHTML = '<span class="spinner"></span>';
            const result = await api.post(`/api/sources/${source.id}/scrape`);
            notify(`Scrape completed: ${result.proposal.change_type} ${result.proposal.target_collection}.`);
            showFullText({
              source_name: source.name,
              source_url: source.url,
              run: result.run,
              scraped: result.scraped,
            });
            button.disabled = false;
            button.classList.remove('is-loading');
            button.innerHTML = icon('play', 16);
          } else if (action === 'info' || action === 'fulltext') {
            try {
              const result = await api.get(`/api/sources/${source.id}/latest-scrape`);
              if (action === 'info') showSourceInfo(result);
              else showFullText(result);
            } catch (viewError) {
              notify('No stored scrape yet. Click "Scrape" first.', 'error');
            }
          } else if (action === 'delete') {
            if (!confirm(`Delete source "${source.name}"?`)) return;
            await api.delete(`/api/sources/${source.id}`);
            notify('Source deleted.');
          } else if (action === 'toggle') {
            await api.put(`/api/sources/${source.id}`, editableSource(source, { enabled: !source.enabled }));
            notify(`Source ${source.enabled ? 'disabled' : 'enabled'}.`);
          } else if (action === 'edit') {
            const name = prompt('Source name:', source.name);
            if (name === null) return;
            const url = prompt('Source URL:', source.url);
            if (url === null) return;
            await api.put(`/api/sources/${source.id}`, editableSource(source, { name, url }));
            notify('Source updated.');
          }
          renderSources();
        } catch (error) { if (button) { button.disabled = false; button.classList.remove('is-loading'); button.innerHTML = icon('play', 16); } notify(error.message, 'error'); }
      });
    });
  } catch (error) {
    container.innerHTML = `<div class="panel">${escapeHtml(error.message)}</div>`;
  }
}

async function renderHistory() {
  const container = pageMap.history;
  const initialLoad = !Array.isArray(state.historyRuns);
  if (initialLoad) container.innerHTML = '<div class="panel">Loading history…</div>';
  try {
    if (!Array.isArray(state.historyRuns)) state.historyRuns = await api.get('/api/scraping-runs');
    const runs = state.historyRuns;
    const query = (state.searches.runs || '').trim().toLowerCase();
    const filtered = query ? runs.filter((run) => [run.source_name, run.status, (run.errors || []).join(' '), run.started_at, run.completed_at].filter(Boolean).some((v) => String(v).toLowerCase().includes(query))) : runs;
    const shown = ensureVisible('runs', filtered.length, 10);
    const rows = filtered.slice(0, shown).map((run) => `<tr>
      <td>${escapeHtml(run.source_name)}</td><td>${formatDate(run.started_at)}</td>
      <td>${formatDate(run.completed_at)}</td><td>${badge(run.status)}</td>
      <td>${run.items_found}</td><td>${run.items_processed}</td>
      <td>${escapeHtml((run.errors || []).join('; ') || 'None')}</td>
      <td><button class="action-btn content-action" data-run-content="${escapeHtml(run.id)}" ${!run.scraped_payload && !run.proposal_id ? 'disabled' : ''}>${icon('view', 15)}<span>View content</span></button></td>
    </tr>`).join('');
    container.innerHTML = `<div class="panel"><div class="panel-heading"><div><h3>Scraping History</h3><p>Recent scraping runs and stored results.</p></div><span class="source-count">${filtered.length}${filtered.length !== runs.length ? ` / ${runs.length}` : ''} runs</span></div>
      <div class="listing-toolbar"><label class="listing-search">Search runs<input id="runs-search" type="search" placeholder="Search by source, status, errors..." value="${escapeHtml(state.searches.runs || '')}" /></label></div>
      <div class="table-wrap">
      <table><thead><tr><th>Source</th><th>Started</th><th>Completed</th><th>Status</th><th>Found</th><th>Processed</th><th>Errors</th><th>Content</th></tr></thead>
      <tbody>${rows || `<tr><td colspan="8"><div class="empty-state">${runs.length ? 'No runs match this search.' : 'No runs yet.'}</div></td></tr>`}</tbody></table></div>${loadMoreControl('runs', shown, filtered.length, 'runs')}</div>`;
    const searchInput = container.querySelector('#runs-search');
    if (searchInput) {
      searchInput.addEventListener('input', () => { state.searches.runs = searchInput.value; resetVisible('runs'); preserveFocus(renderHistory); });
      searchInput.focus();
      searchInput.setSelectionRange(searchInput.value.length, searchInput.value.length);
    }
    bindLoadMore(container, renderHistory);
    container.querySelectorAll('[data-run-content]').forEach((button) => {
      button.addEventListener('click', async () => {
        try {
          const run = await api.get(`/api/scraping-runs/${button.dataset.runContent}`);
          showScrapedContent(run);
        } catch (error) { notify(error.message, 'error'); }
      });
    });
  } catch (error) { container.innerHTML = `<div class="panel">${escapeHtml(error.message)}</div>`; }
}

async function renderReview() {
  const container = pageMap.review;
  if (container.dataset.reviewRendered !== 'true') container.innerHTML = '<div class="panel">Loading proposals…</div>';
  try {
    const [proposals, sourceProposals] = await Promise.all([
      api.get('/api/proposals'),
      api.get('/api/source-proposals'),
    ]);
    // Fetch full detail for every pending proposal in a single batch
    // instead of firing one request per proposal (N+1 problem).
    const pendingIds = proposals
      .filter((item) => item.status === 'pending')
      .map((item) => item.id);
    const detailResults = await Promise.all(
      pendingIds.map((id) => api.get(`/api/proposals/${id}`).catch(() => null)),
    );
    const detailById = new Map(
      detailResults.filter(Boolean).map((item) => [item.id, item]),
    );
    const detailed = proposals.map((item) => detailById.get(item.id) || item);
    state.proposals = detailed;

    // Only keep proposals whose status is still "pending" — rejected/deferred
    // proposals must not be re-shown on the next render.
    const pendingSourceRequestsAll = sourceProposals.filter((item) => item.status === 'pending');
    const pendingProposalsAll = detailed.filter((item) => item.status === 'pending');
    const sourceQuery = (state.searches.review_source || '').trim().toLowerCase();
    const contentQuery = (state.searches.review_content || '').trim().toLowerCase();
    const pendingSourceRequests = sourceQuery ? pendingSourceRequestsAll.filter((p) => [p.payload?.name, p.payload?.url, p.security_scan?.verdict, ...(p.security_scan?.reasons || []), p.status, p.detected_at].filter(Boolean).some((v) => String(v).toLowerCase().includes(sourceQuery))) : pendingSourceRequestsAll;
    const pendingProposals = contentQuery ? pendingProposalsAll.filter((p) => {
      const payload = p.payload || {};
      return [payload.title, payload.name, payload.summary, payload.description, payload.body, payload.category_id, p.target_collection, p.change_type, p.status, p.reason, p.source_name, p.security_scan?.verdict, ...(p.security_scan?.reasons || [])].filter(Boolean).some((v) => String(v).toLowerCase().includes(contentQuery));
    }) : pendingProposalsAll;

    const sourceRequestCard = (proposal) => {
      const scan = proposal.security_scan || proposal.payload?.security_scan || {};
      const legacyUnavailable = scan.verdict === 'unavailable' && (scan.reasons || []).some((reason) => /checking this source url|may take a little while/i.test(reason));
      const scanning = scan.status === 'scanning' || scan.verdict === 'scanning' || legacyUnavailable;
      const scanStatus = scanning ? 'scanning' : scan.status || (['accept', 'flag'].includes(scan.verdict) ? 'completed' : 'unavailable');
      const accepted = scanStatus === 'completed' && scan.verdict === 'accept';
      const flagged = scanStatus === 'completed' && scan.verdict === 'flag';
      const scanLabel = accepted ? 'ACCEPT' : flagged ? 'FLAGGED' : 'SCAN UNAVAILABLE';
      const scanClass = scanning ? 'scan-pending' : accepted ? 'scan-accept' : flagged ? 'scan-flag' : 'scan-unavailable';
      const scoreLabel = scan.score == null ? 'Score unavailable' : `Risk score ${Number(scan.score)}/100`;
      const scanLoader = scanning ? '<span class="scan-loader" role="status" aria-label="VirusTotal scan in progress"></span>' : '';
      const scanReasons = legacyUnavailable ? ['VirusTotal scan is in progress.'] : (scan.reasons || []);
      const scanStats = scan.stats ? ` · Engines: ${Number(scan.stats.malicious || 0)} malicious, ${Number(scan.stats.suspicious || 0)} suspicious` : '';
      const approvalNote = !scanning && !accepted && !flagged && proposal.review_note ? `<p class="security-warning">${escapeHtml(proposal.review_note)}</p>` : '';
      return `
      <div class="review-card is-pending ${accepted ? 'security-accepted' : flagged ? 'security-flagged' : scanning ? 'security-scanning' : 'security-unavailable'}">
        <div class="review-card-head">
          <div><strong>${escapeHtml(proposal.payload.name)}</strong>
          <a class="review-url" href="${escapeHtml(proposal.payload.url)}" target="_blank" rel="noreferrer">${escapeHtml(proposal.payload.url)}</a></div>
          ${badge(proposal.status)}
        </div>
        <div class="security-scan-result ${scanClass}">
          <div class="scan-loading-label"><strong>VirusTotal scan</strong>${scanLoader}${scanning ? '<span>Analysis in progress</span>' : ''}</div>
          ${scanning ? '' : `<span class="scan-outcome">${scanLabel}</span>`}
          ${scanning ? '' : `<span>${scoreLabel}${scanStats}${scan.scanned_at ? ` · ${escapeHtml(formatDate(scan.scanned_at))}` : ''}</span>`}
          ${scanReasons.length ? `<ul>${scanReasons.map((reason) => `<li>${escapeHtml(reason)}</li>`).join('')}</ul>` : ''}
          ${!scanning && !legacyUnavailable && scan.scope ? `<small>${escapeHtml(scan.scope)}</small>` : ''}
          ${scanning ? '' : '<p class="scan-disclosure">VirusTotal public scan—URL shared with provider.</p>'}
          ${approvalNote}
        </div>
        <div class="review-card-foot">
          <span class="muted">Submitted ${formatDate(proposal.detected_at)}</span>
          <span class="review-actions">
            <button class="action-btn approve" data-source-proposal-action="approve" data-id="${escapeHtml(proposal.id)}" ${accepted ? '' : 'disabled title="A completed VirusTotal ACCEPT result is required."'}>Approve</button>
            ${!scanning && !accepted && !flagged ? `<button class="action-btn" data-source-proposal-action="scan" data-id="${escapeHtml(proposal.id)}">Retry VirusTotal scan</button>` : ''}
            <button class="action-btn reject" data-source-proposal-action="reject" data-id="${escapeHtml(proposal.id)}">Reject</button>
          </span>
        </div>
      </div>`;
    };

    const proposalCard = (proposal) => {
      const canApprove = ['new', 'updated'].includes(proposal.change_type);
      const payload = proposal.payload || {};
      const cat = payload.category_id ? ` ${categoryBadge(payload.category_id)}` : '';
      const scan = proposal.security_scan;
      const scanAccepted = scan?.verdict === 'accept';
      const scanLabel = scan?.verdict === 'accept' ? 'ACCEPT' : scan?.verdict === 'flag' ? 'FLAGGED' : 'UNAVAILABLE';
      const scanClass = scan?.verdict === 'accept' ? 'scan-accept' : scan?.verdict === 'flag' ? 'scan-flag' : 'scan-unavailable';
      const scanScore = scan?.score == null ? 'Score unavailable' : `Risk score ${Number(scan.score)}/100`;
      const scanStats = scan?.stats ? ` · Engines: ${Number(scan.stats.malicious || 0)} malicious, ${Number(scan.stats.suspicious || 0)} suspicious` : '';
      const scanDisplay = scan ? `<div class="security-scan-result ${scanClass}">
        <strong>VirusTotal source scan: ${scanLabel}</strong>
        <span>${scanScore}${scanStats}${scan.scanned_at ? ` · ${escapeHtml(formatDate(scan.scanned_at))}` : ''}</span>
        <ul>${(scan.reasons || []).map((reason) => `<li>${escapeHtml(reason)}</li>`).join('')}</ul>
        ${scan.scope ? `<small>${escapeHtml(scan.scope)}</small>` : ''}
        <p class="scan-disclosure">VirusTotal public scan—URL shared with provider.</p>
        ${proposal.review_note ? `<p class="security-warning">${escapeHtml(proposal.review_note)}</p>` : ''}
      </div>` : `<div class="security-scan-result scan-unavailable"><strong>VirusTotal source scan: UNAVAILABLE</strong><span>Scan result is missing; treat as unapproved.</span><p class="scan-disclosure">VirusTotal public scan—URL shared with provider.</p>${proposal.review_note ? `<p class="security-warning">${escapeHtml(proposal.review_note)}</p>` : ''}</div>`;
      return `
      <div class="review-card is-pending ${payload.category_id ? categoryClass(payload.category_id) : ''}">
        <div class="review-card-head">
          <div>
            <strong>${escapeHtml(payload.title || payload.name || 'TICT record')}</strong>
            <div class="review-meta">${collectionBadge(proposal.target_collection)} <span class="meta-sep">·</span> ${formatDate(proposal.detected_at)}
            ${proposal.source_url ? ` · <a href="${escapeHtml(proposal.source_url)}" target="_blank" rel="noreferrer">${escapeHtml(proposal.source_name || 'source')}</a>` : ''}</div>
          </div>
          <span>${badge(proposal.change_type)}${cat}${badge(proposal.status)}</span>
        </div>
        ${scanDisplay}
        ${(() => {
          const text = String(payload.summary || payload.description || payload.body || '');
          if (!text) return '';
          const escaped = escapeHtml(text);
          return `<details class="review-content"><summary>Show full content (${text.length.toLocaleString()} characters)</summary><div class="review-fulltext">${escaped}</div></details>`;
        })()}
        <details class="review-compare">
          <summary>Compare with existing record</summary>
          <p class="muted">${escapeHtml(proposal.reason || '')}</p>
          <div class="review-detail">
            ${comparisonPanel('Existing', proposal.existing_record, payload)}
            ${comparisonPanel('Proposed', payload, proposal.existing_record)}
          </div>
        </details>
        <div class="review-card-foot">
          <span class="muted">${canApprove ? 'Approving applies this change to the knowledge database.' : 'This change type cannot be applied automatically.'}</span>
          <span class="review-actions">
            <button class="action-btn approve" data-proposal-action="approve" data-id="${escapeHtml(proposal.id)}" ${!canApprove ? 'disabled' : ''}>Approve</button>
            <button class="action-btn reject" data-proposal-action="reject" data-id="${escapeHtml(proposal.id)}">Reject</button>
            <button class="action-btn defer" data-proposal-action="defer" data-id="${escapeHtml(proposal.id)}">Defer</button>
          </span>
        </div>
      </div>`;
    };

    const approvableContent = pendingProposalsAll.filter((item) => ['new', 'updated'].includes(item.change_type));
    const sourcesWithAcceptScan = pendingSourceRequestsAll.filter((item) => item.security_scan?.verdict === 'accept').length;
    const shownSource = ensureVisible('review_source', pendingSourceRequests.length, 10);
    const shownContent = ensureVisible('review_content', pendingProposals.length, 10);
    container.innerHTML = `
      <div class="review-toolbar panel">
        <div>
          <span class="eyebrow">REVIEW CENTER</span>
          <h3>Pending requests</h3>
          <p class="muted">${pendingSourceRequestsAll.length} source request(s) · ${pendingProposalsAll.length} content change(s). Nothing is added until approved.</p>
        </div>
      </div>

      <section class="panel review-section">
        <div class="panel-heading">
          <div><h3>Source requests</h3><p>New source submissions awaiting approval.</p></div>
          <div class="source-heading-actions">
            <span class="source-count">${pendingSourceRequests.length}${pendingSourceRequests.length !== pendingSourceRequestsAll.length ? ` / ${pendingSourceRequestsAll.length}` : ''} pending</span>
            <button id="approve-all-source-requests" class="primary-btn" ${sourcesWithAcceptScan ? '' : 'disabled'}>Approve all VirusTotal-accepted requests (${sourcesWithAcceptScan})</button>
          </div>
        </div>
        <div class="listing-toolbar"><label class="listing-search">Search requests<input id="review-source-search" type="search" placeholder="Search by name or URL..." value="${escapeHtml(state.searches.review_source || '')}" /></label></div>
        ${pendingSourceRequests.slice(0, shownSource).map(sourceRequestCard).join('') || `<div class="empty-state">${pendingSourceRequestsAll.length ? 'No source requests match this search.' : 'No pending source requests.'}</div>`}
        ${loadMoreControl('review_source', shownSource, pendingSourceRequests.length, 'requests')}
      </section>

      <section class="panel review-section">
        <div class="panel-heading">
          <div><h3>Content changes</h3><p>Proposed records awaiting review.</p></div>
          <div class="source-heading-actions">
            <span class="source-count">${pendingProposals.length}${pendingProposals.length !== pendingProposalsAll.length ? ` / ${pendingProposalsAll.length}` : ''} pending</span>
            <button id="approve-all-content-changes" class="primary-btn" ${approvableContent.length ? '' : 'disabled'}>Approve all content changes</button>
          </div>
        </div>
        <div class="listing-toolbar"><label class="listing-search">Search changes<input id="review-content-search" type="search" placeholder="Search by title, collection, category, type..." value="${escapeHtml(state.searches.review_content || '')}" /></label></div>
        ${pendingProposals.slice(0, shownContent).map(proposalCard).join('') || `<div class="empty-state">${pendingProposalsAll.length ? 'No content changes match this search.' : 'No pending content changes.'}</div>`}
        ${loadMoreControl('review_content', shownContent, pendingProposals.length, 'changes')}
      </section>`;
    container.dataset.reviewRendered = 'true';

    // Poll for VirusTotal scan completion, but only when there are actually
    // scans in progress. Stop polling once every scan has resolved to a
    // terminal state (completed OR unavailable).
    if (pendingSourceRequestsAll.some((item) => {
      const s = item.security_scan || {};
      return s.status === 'scanning' || s.verdict === 'scanning';
    })) {
      const previousScans = new Map(sourceProposals.map((item) => [item.id, `${item.security_scan?.status || ''}:${item.security_scan?.verdict || ''}`]));
      let pollCount = 0;
      const MAX_POLLS = 30; // 60 seconds at 2s interval
      const pollSourceScans = async () => {
        if (state.page !== 'review') return;
        if (++pollCount > MAX_POLLS) return;
        try {
          const latestSourceProposals = await api.get('/api/source-proposals');
          const scanChanged = latestSourceProposals.some((item) => previousScans.get(item.id) !== `${item.security_scan?.status || ''}:${item.security_scan?.verdict || ''}`);
          if (scanChanged) renderReview();
          else if (latestSourceProposals.some((item) => {
            if (item.status !== 'pending') return false;
            const s = item.security_scan || {};
            return s.status === 'scanning' || s.verdict === 'scanning';
          })) setTimeout(pollSourceScans, 2000);
        } catch (error) { setTimeout(pollSourceScans, 5000); }
      };
      setTimeout(pollSourceScans, 2000);
    }

    const rs = container.querySelector('#review-source-search');
    if (rs) { rs.addEventListener('input', () => { state.searches.review_source = rs.value; resetVisible('review_source'); preserveFocus(renderReview); }); rs.focus(); rs.setSelectionRange(rs.value.length, rs.value.length); }
    const rc = container.querySelector('#review-content-search');
    if (rc) { rc.addEventListener('input', () => { state.searches.review_content = rc.value; resetVisible('review_content'); preserveFocus(renderReview); }); }
    // keep focus on the active search field
    if (state.searches.review_content && rc) { rc.focus(); rc.setSelectionRange(rc.value.length, rc.value.length); }

    const approveAllSourceBtn = container.querySelector('#approve-all-source-requests');
    if (approveAllSourceBtn) {
      approveAllSourceBtn.addEventListener('click', async () => {
        if (!confirm(`Approve all ${sourcesWithAcceptScan} source request(s) with a VirusTotal ACCEPT scan? Flagged or unscanned requests will remain pending.`)) return;
        try {
          const result = await api.post('/api/source-proposals/bulk-approve', { confirmed: true });
          const approvedCount = result.count ?? (result.approved || []).length;
          const failed = result.failed || [];
          if (failed.length) {
            notify(`Approved ${approvedCount} source request(s); ${failed.length} failed.`, 'error');
          } else {
            notify(`Approved ${approvedCount} source request(s).`);
          }
          renderReview();
        } catch (error) { notify(error.message, 'error'); }
      });
    }

    const approveAllContentBtn = container.querySelector('#approve-all-content-changes');
    if (approveAllContentBtn) {
      approveAllContentBtn.addEventListener('click', async () => {
        if (!confirm(`Approve all ${approvableContent.length} approvable content change(s)?`)) return;
        try {
          const result = await api.post('/api/proposals/bulk-approve-pending', { confirmed: true });
          const approvedCount = result.count ?? (result.approved || []).length;
          const failed = result.failed || [];
          if (approvedCount === 0 && failed.length === 0) {
            notify('No approvable content changes to approve. Duplicates/conflicts must be handled individually.', 'error');
          } else if (failed.length) {
            const reasons = [...new Set(failed.map((f) => f.error).filter(Boolean))].slice(0, 2).join(' | ');
            notify(`Approved ${approvedCount} change(s); ${failed.length} remain pending${reasons ? ': ' + reasons : '.'}`, 'error');
          } else {
            notify(`Approved ${approvedCount} content change(s).`);
          }
          renderReview();
        } catch (error) { notify(error.message, 'error'); }
      });
    }

    bindLoadMore(container, renderReview);
    container.querySelectorAll('[data-source-proposal-action]').forEach((button) => {
      button.addEventListener('click', async () => {
        const proposal = sourceProposals.find((item) => item.id === button.dataset.id);
        const action = button.dataset.sourceProposalAction;
        if (action === 'approve' && !confirm(`Approve source "${proposal.payload.name}" and add it to sources?`)) return;
        if (action === 'reject' && !confirm(`Reject source request "${proposal.payload.name}"?`)) return;
        try {
          await api.post(`/api/source-proposals/${proposal.id}/${action}`);
          notify(action === 'approve' ? 'Source approved and added to sources.' : action === 'reject' ? 'Source request rejected.' : 'VirusTotal scan restarted.');
          renderReview();
        } catch (error) { notify(error.message, 'error'); }
      });
    });

    container.querySelectorAll('[data-proposal-action]').forEach((button) => {
      button.addEventListener('click', async () => {
        const proposal = detailed.find((item) => item.id === button.dataset.id);
        const action = button.dataset.proposalAction;
        try {
          if (action === 'approve') {
            if (!confirm(`Approve this ${proposal.change_type} ${proposal.target_collection} record?`)) return;
            await api.post(`/api/proposals/${proposal.id}/approve`);
          } else if (action === 'reject') {
            if (!confirm('Reject this proposal?')) return;
            await api.post(`/api/proposals/${proposal.id}/reject`);
          } else {
            await api.post(`/api/proposals/${proposal.id}/defer`);
          }
          notify({ approve: 'Proposal approved.', reject: 'Proposal rejected.', defer: 'Proposal deferred.' }[action]);
          renderReview();
        } catch (error) { notify(error.message, 'error'); }
      });
    });
  } catch (error) { container.innerHTML = `<div class="panel">${escapeHtml(error.message)}</div>`; }
}

function showKnowledgeEditor(item) {
  const container = pageMap.knowledge;
  const listState = {
    collection: container.querySelector('#knowledge-collection')?.value || '',
    category: container.querySelector('#knowledge-category')?.value || '',
    branch: container.querySelector('#knowledge-branch')?.value || '',
  };
  state.knowledgeEditorReturn = listState;
  state.knowledgeEditorItem = item;
  const collection = item.target_collection;
  const fieldsByCollection = {
    categories: [
      { key: 'title', label: 'Title' },
      { key: 'description', label: 'Description', multiline: true, wide: true },
      { key: 'slug', label: 'Slug' },
    ],
    branches: [
      { key: 'name', label: 'Name' },
      { key: 'description', label: 'Description', multiline: true, wide: true },
    ],
    courses: [
      { key: 'title', label: 'Title' },
      { key: 'summary', label: 'Summary / content', multiline: true, wide: true },
      { key: 'category_id', label: 'Category ID' },
      { key: 'branch_id', label: 'Branch ID' },
    ],
    coursesSections: [
      { key: 'title', label: 'Title' },
      { key: 'body', label: 'Section content', multiline: true, wide: true },
      { key: 'course_id', label: 'Course ID' },
      { key: 'order', label: 'Order', type: 'number' },
    ],
    sources: [
      { key: 'title', label: 'Title' },
      { key: 'summary', label: 'Summary / content', multiline: true, wide: true },
      { key: 'category_id', label: 'Category ID' },
      { key: 'branch_id', label: 'Branch ID' },
    ],
  };
  const fields = fieldsByCollection[collection] || [];
  const editableKeys = new Set(fields.map((field) => field.key));
  const readOnly = Object.fromEntries(Object.entries(item).filter(([key]) => key !== 'target_collection' && !editableKeys.has(key)));
  const inputs = fields.map((field) => {
    const value = item[field.key] ?? '';
    const control = field.multiline
      ? `<textarea id="knowledge-edit-${escapeHtml(field.key)}" name="${escapeHtml(field.key)}" rows="${field.key === 'body' || field.key === 'summary' ? 10 : 5}">${escapeHtml(value)}</textarea>`
      : `<input id="knowledge-edit-${escapeHtml(field.key)}" name="${escapeHtml(field.key)}" type="${field.type || 'text'}" value="${escapeHtml(value)}" />`;
    return `<label class="editor-field ${field.wide || field.multiline ? 'editor-field-wide' : ''}">${escapeHtml(field.label)}${control}</label>`;
  }).join('');

  container.innerHTML = `<section class="knowledge-editor">
    <div class="panel editor-heading">
      <button type="button" class="secondary-btn" id="knowledge-edit-back">← Back to knowledge</button>
      <div class="editor-title"><span class="eyebrow">EDIT APPROVED RECORD</span><h3>${escapeHtml(item.title || item.name || 'Knowledge record')}</h3><div class="editor-meta">${collectionBadge(collection)} <span class="muted">Record ID: ${escapeHtml(item.id)}</span></div></div>
    </div>
    <form id="knowledge-edit-form" class="panel knowledge-edit-form">
      <div class="panel-heading"><div><h3>Record details</h3><p>Edit the content fields below. Generated identifiers and system metadata are shown beneath the form.</p></div></div>
      <div class="editor-fields">${inputs}</div>
      <div class="editor-actions"><span class="muted" id="knowledge-edit-status"></span><div class="button-row"><button type="button" class="secondary-btn" id="knowledge-edit-cancel">Cancel</button><button type="submit" class="primary-btn">Save changes</button></div></div>
    </form>
    <details class="panel editor-metadata" open><summary>Other record information (read-only)</summary><pre>${escapeHtml(JSON.stringify(readOnly, null, 2))}</pre></details>
  </section>`;
  const returnToList = async () => {
    await renderKnowledge();
    const list = pageMap.knowledge;
    list.querySelector('#knowledge-collection').value = listState.collection;
    list.querySelector('#knowledge-category').value = listState.category;
    list.querySelector('#knowledge-branch').value = listState.branch;
    const search = list.querySelector('#knowledge-search');
    if (search && state.searches.knowledge) search.value = state.searches.knowledge;
    list.querySelector('#knowledge-collection').dispatchEvent(new Event('change'));
  };
  container.querySelector('#knowledge-edit-back').addEventListener('click', returnToList);
  container.querySelector('#knowledge-edit-cancel').addEventListener('click', returnToList);
  container.querySelector('#knowledge-edit-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const fieldsToSave = {};
    fields.forEach((field) => {
      const input = event.currentTarget.elements.namedItem(field.key);
      fieldsToSave[field.key] = field.type === 'number' ? Number(input.value) : input.value;
    });
    const submit = event.currentTarget.querySelector('button[type="submit"]');
    const status = container.querySelector('#knowledge-edit-status');
    submit.disabled = true;
    status.textContent = 'Saving…';
    try {
      await api.put(`/api/knowledge/${encodeURIComponent(item.id)}`, fieldsToSave);
      notify('Record updated.');
      await renderKnowledge();
    } catch (error) {
      status.textContent = error.message;
      submit.disabled = false;
    }
  });
}

async function renderKnowledge() {
  const container = pageMap.knowledge;
  const pageToken = (state.knowledgePageToken || 0) + 1;
  state.knowledgePageToken = pageToken;
  try {
    // Categories and branches are lookup data that rarely changes — cache
    // them in module state so filter changes don't re-hitting the API.
    let categories, branches;
    if (state.knowledgeLookups) {
      categories = state.knowledgeLookups.categories;
      branches = state.knowledgeLookups.branches;
    } else {
      [categories, branches] = await Promise.all([
        api.get('/api/categories'), api.get('/api/branches'),
      ]);
      state.knowledgeLookups = { categories, branches };
    }
    const records = await api.get('/api/knowledge?include_lookup_records=true');
    if (state.page !== 'knowledge' || state.knowledgePageToken !== pageToken) return;
    state.knowledgeCategories = categories;
    const catTitle = new Map(categories.map((c) => [c.category_id, c.title || c.name || c.category_id]));
    const categoryIds = new Set(categories.map((category) => category.category_id).filter(Boolean));
    const branchLabels = new Map(branches.filter((branch) => branch.branch_id && String(branch.branch_id).trim()).map((branch) => [branch.branch_id, branch.name || branch.branch_id]));
    const branchIds = new Set(branchLabels.keys());
    records.forEach((record) => {
      if (record.target_collection !== 'categories' && record.category_id) categoryIds.add(record.category_id);
      if (record.target_collection !== 'branches' && record.branch_id && String(record.branch_id).trim()) branchIds.add(record.branch_id);
    });
    const categoriesForFilter = [...categoryIds].filter(Boolean).sort((a, b) => String(catTitle.get(a) || a).localeCompare(String(catTitle.get(b) || b)));
    const branchesForFilter = [...branchIds].filter(Boolean).sort((a, b) => String(a).localeCompare(String(b)));
    const previousFilters = state.knowledgeFilter || {};
    state.knowledgeFilter = {
      category: categoryIds.has(previousFilters.category) ? previousFilters.category : '',
      branch: branchIds.has(previousFilters.branch) ? previousFilters.branch : '',
      collection: allowedCollections.includes(previousFilters.collection) ? previousFilters.collection : '',
    };
    container.innerHTML = `<div class="panel knowledge-panel">
      <div class="panel-heading knowledge-page-heading">
        <div>
          <span class="eyebrow">KNOWLEDGE DATABASE</span>
          <h3>Approved records</h3>
          <p>Browse and search approved TICT knowledge items.</p>
        </div>
        <div class="knowledge-heading-actions">
          <span class="source-count" id="knowledge-count">Loading…</span>
          <button id="knowledge-export-button" class="secondary-btn" type="button">${icon('download', 17)} Export ZIP</button>
        </div>
      </div>
      <div class="knowledge-filters grid two-columns">
        <label>Search<input id="knowledge-search" type="search" placeholder="Search TICT records" value="${escapeHtml(state.searches.knowledge || '')}" /></label>
        <label>Collection<select id="knowledge-collection"><option value="">All collections</option>${allowedCollections.map((c) => `<option value="${c}" ${state.knowledgeFilter.collection === c ? 'selected' : ''}>${escapeHtml(knowledgeCollectionLabels[c])}</option>`).join('')}</select></label>
        <label>Category<select id="knowledge-category"><option value="">All categories</option>${categoriesForFilter.map((id) => `<option value="${escapeHtml(id)}" ${state.knowledgeFilter.category === id ? 'selected' : ''}>${escapeHtml(catTitle.get(id) || id)}</option>`).join('')}</select></label>
        <label>Branch<select id="knowledge-branch"><option value="">All branches</option>${branchesForFilter.map((id) => `<option value="${escapeHtml(id)}" ${state.knowledgeFilter.branch === id ? 'selected' : ''}>${escapeHtml(branchLabels.get(id) || id)}</option>`).join('')}</select></label>
      </div>
      <div id="knowledge-results" class="table-wrap"></div>
    </div>`;
    const results = container.querySelector('#knowledge-results');
    const countEl = container.querySelector('#knowledge-count');
    container.querySelector('#knowledge-export-button').addEventListener('click', async (event) => {
      const exportButton = event.currentTarget;
      const apiKey = window.prompt('For security, enter your API key again to export all knowledge and source documents:');
      if (!apiKey || !apiKey.trim()) return;
      exportButton.disabled = true;
      exportButton.innerHTML = `${icon('download', 17)} Preparing ZIP…`;
      try {
        const response = await fetch('/api/knowledge/export', {
          method: 'POST',
          headers: { Authorization: `Bearer ${apiKey.trim()}` },
        });
        if (!response.ok) {
          const errorBody = await response.json().catch(() => ({}));
          throw new Error(formatError(errorBody.detail) || `Export failed (${response.status}).`);
        }
        const blob = await response.blob();
        const disposition = response.headers.get('Content-Disposition') || '';
        const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || 'knowledge-database.zip';
        const downloadUrl = URL.createObjectURL(blob);
        const anchor = document.createElement('a');
        anchor.href = downloadUrl;
        anchor.download = filename;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
        notify('Knowledge ZIP export downloaded.');
      } catch (error) {
        notify(error.message, 'error');
      } finally {
        exportButton.disabled = false;
        exportButton.innerHTML = `${icon('download', 17)} Export ZIP`;
      }
    });
    const load = async () => {
      const requestToken = ++state.knowledgeLoadToken;
      const query = new URLSearchParams();
      const search = container.querySelector('#knowledge-search').value.trim();
      state.searches.knowledge = search;
      const categoryId = container.querySelector('#knowledge-category').value;
      const branchId = container.querySelector('#knowledge-branch').value;
      const collection = container.querySelector('#knowledge-collection').value;
      state.knowledgeFilter = { category: categoryId, branch: branchId, collection };
      query.set('include_lookup_records', 'true');
      if (search) query.set('search', search);
      if (categoryId) query.set('category_id', categoryId);
      if (branchId) query.set('branch_id', branchId);
      if (collection) query.set('target_collection', collection);
      let items;
      try {
        items = await api.get(`/api/knowledge?${query.toString()}`);
      } catch (error) {
        if (requestToken === state.knowledgeLoadToken) results.innerHTML = `<div class="empty-state">Could not load records: ${escapeHtml(error.message)}</div>`;
        return;
      }
      if (requestToken !== state.knowledgeLoadToken || state.page !== 'knowledge') return;
      state.knowledge = items;
      const shown = ensureVisible('knowledge', items.length, 10);
      if (countEl) countEl.textContent = `${items.length} record${items.length === 1 ? '' : 's'}`;
      items.forEach((item) => {
        if (item.target_collection !== 'categories' && item.category_id && !catTitle.has(item.category_id)) catTitle.set(item.category_id, item.category_id);
      });
      const rows = items.slice(0, shown).map((item) => {
        const catId = item.category_id;
        const catLabel = catId ? (catTitle.get(catId) || catId) : '—';
        return `<tr class="knowledge-row ${catId ? categoryClass(catId) : ''}">
        <td><strong>${escapeHtml(item.title || item.name || 'Untitled')}</strong></td>
        <td>${collectionBadge(item.target_collection)}</td>
        <td>${catId ? `<span class="badge category-badge ${categoryClass(catId)}" title="${escapeHtml(catId)}">${escapeHtml(catLabel)}</span>` : '<span class="muted">—</span>'}</td>
        <td>${escapeHtml(item.branch_id || '—')}</td>
        <td><div class="row-actions">
          <button class="secondary-btn action-btn" data-version-id="${escapeHtml(item.id)}" data-version-title="${escapeHtml(item.title || item.name || 'Record')}">Version history</button>
          <button class="action-btn edit-action" data-knowledge-edit="${escapeHtml(item.id)}" title="Edit record" aria-label="Edit record">${icon('edit', 15)}</button>
          <button class="action-btn delete-action" data-knowledge-delete="${escapeHtml(item.id)}" data-knowledge-title="${escapeHtml(item.title || item.name || 'Record')}" title="Delete record" aria-label="Delete record">${icon('trash', 15)}</button>
        </div></td>
      </tr>`;
      }).join('');
      results.innerHTML = `<table class="knowledge-table"><thead><tr><th>Title/name</th><th>Collection</th><th>Category</th><th>Branch</th><th>Actions</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="5"><div class="empty-state">No approved records match these filters.</div></td></tr>'}</tbody></table>${loadMoreControl('knowledge', shown, items.length, 'records')}`;
      bindLoadMore(container, load);
      results.querySelectorAll('[data-version-id]').forEach((button) => {
        button.addEventListener('click', async () => {
          try {
            const versions = await api.get(`/api/knowledge/${button.dataset.versionId}/versions`);
            showVersionHistory(button.dataset.versionTitle || 'Record', versions);
          } catch (error) { notify(error.message, 'error'); }
        });
      });
      results.querySelectorAll('[data-knowledge-edit]').forEach((button) => {
        button.addEventListener('click', () => {
          const item = state.knowledge.find((record) => record.id === button.dataset.knowledgeEdit);
          if (item) showKnowledgeEditor(item);
        });
      });
      results.querySelectorAll('[data-knowledge-delete]').forEach((button) => {
        button.addEventListener('click', async () => {
          if (!confirm(`Delete "${button.dataset.knowledgeTitle}" from the knowledge database? This cannot be undone.`)) return;
          try {
            await api.delete(`/api/knowledge/${button.dataset.knowledgeDelete}`);
            notify('Knowledge item deleted.');
            await load();
          } catch (error) { notify(error.message, 'error'); }
        });
      });
    };
    container.querySelector('#knowledge-search').addEventListener('input', () => { resetVisible('knowledge'); load(); });
    ['knowledge-collection', 'knowledge-category', 'knowledge-branch'].forEach((id) => {
      container.querySelector(`#${id}`).addEventListener('change', () => { resetVisible('knowledge'); load(); });
    });
    await load();
    const ks = container.querySelector('#knowledge-search');
    if (ks && state.searches.knowledge) { ks.focus(); ks.setSelectionRange(ks.value.length, ks.value.length); }
  } catch (error) { container.innerHTML = `<div class="panel">${escapeHtml(error.message)}</div>`; }
}

/* -------------------------------------------------------------------------- */
/* Event wiring / bootstrap                                                    */
/* -------------------------------------------------------------------------- */

document.querySelectorAll('.nav-item').forEach((button) => {
  button.addEventListener('click', () => showPage(button.dataset.page, true));
});
document.getElementById('refresh-button').addEventListener('click', () => {
    // Clear cached lookup data so categories/branches are re-fetched,
    // then re-render the current page only after an explicit user action.
    state.pageDataLoaded = true;
    state.knowledgeLookups = null;
    if (state.page === 'api-keys') renderApiKeys();
    else renderPage(state.page);
  });
document.addEventListener('click', (event) => {
  const loadButton = event.target.closest('[data-load-page]');
  if (loadButton) {
    state.pageDataLoaded = true;
    renderPage(loadButton.dataset.loadPage);
  }
});

// Login form: validate the entered API key against the backend.
if (loginForm) {
  loginForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const input = loginForm.elements.namedItem('api_key');
    const key = (input && input.value) ? input.value.trim() : '';
    if (!key) return;
    const submit = loginForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    submit.textContent = 'Checking…';
    try {
      const valid = await validateApiKey(key);
      if (!valid) {
        loginError.hidden = false;
        loginError.textContent = 'Invalid API key. Please try again.';
        submit.disabled = false;
        submit.textContent = 'Unlock';
        return;
      }
      sessionApiKey = key;
      saveSessionKey(key);
      loginError.hidden = true;
      unlockApp();
      showPage('dashboard', true);
    } catch (error) {
      loginError.hidden = false;
      loginError.textContent = error.message || 'Failed to validate API key.';
      submit.disabled = false;
      submit.textContent = 'Unlock';
    }
  });
}

// Bootstrap: load any stored (non-expired) API key from session storage.
// Session storage persists across page refreshes but expires after 1 hour.
sessionApiKey = loadSessionKey();
if (!sessionApiKey) {
  lockApp();
} else {
  unlockApp();
  showPage('dashboard', true);
}
