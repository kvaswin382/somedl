'use strict';

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];

const ICONS = {
  back: '<polyline points="15 18 9 12 15 6"></polyline>',
  up: '<polyline points="18 15 12 9 6 15"></polyline>',
  down: '<polyline points="6 9 12 15 18 9"></polyline>',
  refresh: '<polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 11-2.12-9.36L23 10"></path>',
  settings: '<circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 01-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 01-2.83-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 012.83-2.83l.06.06a1.65 1.65 0 001.82.33H9a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 012.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82V9c.26.6.77 1 1.51 1H21a2 2 0 010 4h-.09a1.65 1.65 0 00-1.51 1z"></path>',
  volOn: '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M15.54 8.46a5 5 0 010 7.07"></path><path d="M19.07 4.93a10 10 0 010 14.14"></path>',
  volOff: '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><line x1="23" y1="9" x2="17" y2="15"></line><line x1="17" y1="9" x2="23" y2="15"></line>',
  play: '<polygon points="6 4 20 12 6 20 6 4"></polygon>',
  pause: '<rect x="6" y="4" width="4" height="16" rx="1"></rect><rect x="14" y="4" width="4" height="16" rx="1"></rect>',
  fit: '<polyline points="15 3 21 3 21 9"></polyline><polyline points="9 21 3 21 3 15"></polyline><line x1="21" y1="3" x2="14" y2="10"></line><line x1="3" y1="21" x2="10" y2="14"></line>',
  download: '<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"></rect><path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"></path>',
  trash: '<polyline points="3 6 5 6 21 6"></polyline><path d="M19 6l-1 14a2 2 0 01-2 2H8a2 2 0 01-2-2L5 6"></path><path d="M10 11v6M14 11v6"></path><path d="M9 6V4a1 1 0 011-1h4a1 1 0 011 1v2"></path>',
  info: '<circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path><circle cx="12" cy="12" r="3"></circle>',
  eyeOff: '<path d="M17.94 17.94A10.07 10.07 0 0112 20c-7 0-11-8-11-8a18.45 18.45 0 015.06-5.94M9.9 4.24A9.12 9.12 0 0112 4c7 0 11 8 11 8a18.5 18.5 0 01-2.16 3.19m-6.72-1.07a3 3 0 11-4.24-4.24"></path><line x1="1" y1="1" x2="23" y2="23"></line>',
  moon: '<path d="M21 12.79A9 9 0 1111.21 3 7 7 0 0021 12.79z"></path>',
  sun: '<circle cx="12" cy="12" r="5"></circle><path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42"></path>',
  reels: '<rect x="5" y="2" width="14" height="20" rx="2.5"></rect><polygon points="10 9 15 12 10 15 10 9"></polygon>',
};

function ico(name, size = 16) {
  const body = ICONS[name] || ICONS.reels;
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

function E(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function bytes(n) {
  let v = Number(n) || 0;
  const units = ['B', 'KiB', 'MiB', 'GiB'];
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

function shortDate(ts) {
  if (!ts) return '—';
  try {
    const parts = new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: '2-digit' }).formatToParts(new Date(Number(ts) * 1000));
    const m = Object.fromEntries(parts.map(p => [p.type, p.value]));
    return `${m.day} ${m.month} ${m.year}`;
  } catch {
    return '—';
  }
}

function formatSec(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, '0')}`;
}

const reelsState = {
  authenticated: false,
  setup: false,
  csrf: '',
  route: window.location.pathname.startsWith('/reels/settings') ? 'settings' : 'player',
  folderOverride: new URLSearchParams(window.location.search).get('folder') || '',
  quickType: null,
  settings: {
    scope: 'all',
    folders: [],
    exclude_folders: [],
    media_type: 'all',
    order: 'smart',
    auto_advance_sec: 0,
    video_end: 'loop',
    default_muted: true,
    fit: 'contain',
    preload_count: 2,
    min_size_kb: 0,
    browser_safe: true,
  },
  draftSettings: null,
  tree: { ready: true, total: 0, images: 0, videos: 0, indexed_at: 0, folders: [] },
  folderQuery: '',
  history: [],
  totalMatching: 0,
  activeIndex: 0,
  paused: false,
  muted: true,
  fit: 'contain',
  hudHidden: false,
  showInfo: localStorage.getItem('zdl_reels_info') === '1',
  loadingFeed: false,
  feedGen: 0,
  feedAbortCtrl: null,
  seenPaths: new Set(),
  autoTimerId: null,
  autoStartedAt: 0,
  scrollTimerId: null,
  programmaticUntil: 0,
  scrubbing: false,
  darkMode: localStorage.getItem('zdl_theme') === 'dark',
};

// Preload blob & range warmup cache (bounded LRU)
const blobCache = new Map();
const inflightPrefetch = new Map();
const videoWarmCache = new Set();

let toastTimer = null;
function hideToast() {
  clearTimeout(toastTimer);
  const el = $('#toast');
  if (!el) return;
  try { if (typeof el.hidePopover === 'function' && el.matches(':popover-open')) el.hidePopover(); } catch {}
  el.hidden = true;
}
window.hideToast = hideToast;

function toast(message, type = 'info') {
  const el = $('#toast');
  $('#toastLabel').textContent = type === 'error' ? 'Error' : type === 'success' ? 'Done' : type === 'warning' ? 'Notice' : 'Info';
  $('#toastText').textContent = String(message || '');
  el.dataset.type = type;
  el.hidden = false;
  try { if (typeof el.showPopover === 'function' && !el.matches(':popover-open')) el.showPopover(); } catch {}
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, 3800);
}
$('#toastClose').onclick = hideToast;

function applyTheme(dark) {
  reelsState.darkMode = !!dark;
  localStorage.setItem('zdl_theme', reelsState.darkMode ? 'dark' : 'light');
  document.body.classList.toggle('dark', reelsState.darkMode);
  const btn = $('#settingsThemeBtn');
  if (btn) btn.innerHTML = ico(reelsState.darkMode ? 'sun' : 'moon', 16);
}

async function withBusy(triggerOrOpts, fn) {
  let el = null;
  let busyText = '';
  if (triggerOrOpts && (triggerOrOpts instanceof Element || triggerOrOpts.nodeType === 1)) {
    el = triggerOrOpts;
  } else if (triggerOrOpts && typeof triggerOrOpts === 'object') {
    el = triggerOrOpts.submitter || triggerOrOpts.trigger || null;
    busyText = triggerOrOpts.busyText || '';
  }
  if (!el) return await fn();
  if (el.dataset.busy === '1') return null;
  const prevDisabled = !!el.disabled;
  el.setAttribute('aria-busy', 'true');
  el.dataset.busy = '1';
  el.classList.add('is-busy');
  if ('disabled' in el) el.disabled = true;
  const canSwapLabel = busyText && !el.classList.contains('hud-icon-btn') && !el.classList.contains('rail-btn') && !el.classList.contains('icon-btn');
  if (canSwapLabel) {
    el.dataset.origLabel = el.textContent;
    if (!el.style.minWidth && el.offsetWidth) el.style.minWidth = el.offsetWidth + 'px';
    el.textContent = busyText;
  }
  try {
    return await fn(el);
  } finally {
    el.removeAttribute('aria-busy');
    delete el.dataset.busy;
    el.classList.remove('is-busy');
    if ('disabled' in el) el.disabled = prevDisabled;
    if (el.dataset.origLabel !== undefined) {
      el.textContent = el.dataset.origLabel;
      delete el.dataset.origLabel;
      el.style.minWidth = '';
    }
  }
}

async function api(path, body = null, opts = {}) {
  const headers = {};
  const init = { method: body === null ? 'GET' : 'POST', headers, credentials: 'same-origin' };
  if (body !== null) {
    headers['Content-Type'] = 'application/json';
    if (reelsState.csrf) headers['X-Zedair-CSRF'] = reelsState.csrf;
    init.body = JSON.stringify(body);
  }
  const ctrl = new AbortController();
  const routePath = path.replace(/^\/+/, '');
  const timeoutMs = opts.timeout || (/reindex|files\/delete/.test(routePath) ? 60000 : 20000);
  let timedOut = false;
  let extAbort = null;
  if (opts.signal) {
    if (opts.signal.aborted) ctrl.abort();
    else {
      extAbort = () => ctrl.abort();
      opts.signal.addEventListener('abort', extAbort, { once: true });
    }
  }
  const timer = setTimeout(() => { timedOut = true; ctrl.abort(); }, timeoutMs);
  init.signal = ctrl.signal;
  let res;
  try {
    res = await fetch(path.startsWith('/') ? path : `/api/${routePath}`, init);
  } catch (err) {
    if (err.name === 'AbortError') {
      if (opts.signal?.aborted && !timedOut) {
        const cancelled = new Error('Request cancelled');
        cancelled.aborted = true;
        throw cancelled;
      }
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)} seconds`);
    }
    throw err;
  } finally {
    clearTimeout(timer);
    if (opts.signal && extAbort) opts.signal.removeEventListener('abort', extAbort);
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== 'auth' && path !== 'login' && path !== 'setup') {
    reelsState.authenticated = false;
    renderAuthGate();
  }
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function hydrateStaticIcons() {
  $$('[data-rico]').forEach(el => { el.innerHTML = ico(el.dataset.rico, 15); });
  $('#toggleAuthPass').innerHTML = ico('eye', 16);
  $('#shuffleBtn').innerHTML = ico('refresh', 15);
  $('#openSettingsBtn').innerHTML = ico('settings', 16);
  $('#emptyIcon').innerHTML = ico('reels', 22);
  $('#downloadBtn').innerHTML = ico('download', 17);
  $('#copyPathBtn').innerHTML = ico('copy', 17);
  $('#deleteBtn').innerHTML = ico('trash', 17);
  $('#hudToggleBtn').innerHTML = ico('eyeOff', 17);
  $('#hudRestoreBtn').innerHTML = ico('eye', 17);
  $('#prevSlideBtn').innerHTML = ico('up', 18);
  $('#nextSlideBtn').innerHTML = ico('down', 18);
  $('#settingsThemeBtn').innerHTML = ico(reelsState.darkMode ? 'sun' : 'moon', 16);
}

function renderAuthGate() {
  const authed = reelsState.authenticated;
  $('#authView').hidden = authed;
  $('#reelsApp').hidden = !authed;
  if (!authed) {
    $('#authHeading').textContent = reelsState.setup ? 'Create ZDL Admin Account' : 'Sign in to ZDL Reels';
    $('#setupKeyField').hidden = !reelsState.setup;
    $('#authSetupKey').required = reelsState.setup;
    $('#authPasswordHint').hidden = !reelsState.setup;
    $('#authSubmit').textContent = reelsState.setup ? 'Create Account & Open Reels' : 'Sign In';
  }
}

$('#toggleAuthPass').onclick = () => {
  const inp = $('#authPassword');
  const hidden = inp.type === 'password';
  inp.type = hidden ? 'text' : 'password';
  $('#toggleAuthPass').innerHTML = ico(hidden ? 'eyeOff' : 'eye', 16);
};

$('#authForm').onsubmit = ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  return withBusy({ trigger: ev.submitter || $('#authSubmit'), busyText: reelsState.setup ? 'Creating…' : 'Signing in…' }, async () => {
    $('#authError').hidden = true;
    const fd = new FormData(form);
    try {
      const endpoint = reelsState.setup ? 'setup' : 'login';
      const payload = { username: String(fd.get('username') || '').trim(), password: String(fd.get('password') || '') };
      if (reelsState.setup) payload.setup_key = String(fd.get('setup_key') || '').trim();
      const res = await api(endpoint, payload);
      reelsState.authenticated = true;
      reelsState.setup = false;
      reelsState.csrf = res.csrf || '';
      renderAuthGate();
      await loadReelsInitial();
    } catch (err) {
      $('#authError').textContent = err.message || 'Authentication failed';
      $('#authError').hidden = false;
    }
  });
};

function clearAllBlobCache() {
  for (const ctrl of inflightPrefetch.values()) ctrl.abort();
  inflightPrefetch.clear();
  for (const entry of blobCache.values()) {
    try { URL.revokeObjectURL(entry.objectUrl); } catch {}
  }
  blobCache.clear();
  videoWarmCache.clear();
}

function setRoute(route, push = true) {
  const nextRoute = route === 'settings' ? 'settings' : 'player';
  reelsState.route = nextRoute;
  const targetPath = nextRoute === 'settings'
    ? '/reels/settings'
    : (reelsState.folderOverride ? `/reels?folder=${encodeURIComponent(reelsState.folderOverride)}` : '/reels');
  if (push && window.location.pathname + window.location.search !== targetPath) {
    window.history.pushState({ route: nextRoute }, '', targetPath);
  }
  $('#playerView').hidden = nextRoute !== 'player';
  $('#settingsView').hidden = nextRoute !== 'settings';
  if (nextRoute === 'settings') {
    pauseActiveMedia();
    clearAutoAdvance();
    openSettingsScreen();
  } else {
    syncHudButtons();
    resumeActiveMedia();
  }
}

window.addEventListener('popstate', () => {
  reelsState.route = window.location.pathname.startsWith('/reels/settings') ? 'settings' : 'player';
  reelsState.folderOverride = new URLSearchParams(window.location.search).get('folder') || '';
  setRoute(reelsState.route, false);
});

async function loadReelsInitial() {
  try {
    const sRes = await api('reels/settings');
    if (sRes && sRes.settings) applySettingsToState(sRes.settings, true);
  } catch (err) {
    toast(err.message || 'Could not load Reels settings', 'error');
  }
  if (reelsState.route === 'settings') {
    setRoute('settings', false);
  } else {
    setRoute('player', false);
    await reloadFeed(true);
  }
}

function applySettingsToState(cfg, initDefaults = false) {
  reelsState.settings = { ...reelsState.settings, ...cfg };
  if (initDefaults) {
    const savedMute = localStorage.getItem('zdl_reels_muted');
    reelsState.muted = savedMute === null ? !!reelsState.settings.default_muted : savedMute === '1';
    const savedFit = localStorage.getItem('zdl_reels_fit');
    reelsState.fit = savedFit === 'cover' || savedFit === 'contain' ? savedFit : (reelsState.settings.fit || 'contain');
    reelsState.quickType = reelsState.settings.media_type || 'all';
  }
  syncHudButtons();
}

function activeMediaType() {
  return reelsState.quickType || reelsState.settings.media_type || 'all';
}

function syncHudButtons() {
  const frame = $('#theaterFrame');
  frame.classList.toggle('fit-cover', reelsState.fit === 'cover');
  $('#playerView').classList.toggle('hud-hidden', reelsState.hudHidden);
  $('#hudRestoreBtn').hidden = !reelsState.hudHidden;

  $('#muteBtn').innerHTML = ico(reelsState.muted ? 'volOff' : 'volOn', 17);
  $('#muteBtn').classList.toggle('active', !reelsState.muted);
  $('#playBtn').innerHTML = ico(reelsState.paused ? 'play' : 'pause', 17);
  $('#fitBtn').innerHTML = ico('fit', 17);
  $('#fitBtn').classList.toggle('active', reelsState.fit === 'cover');
  $('#infoBtn').innerHTML = ico('info', 17);
  $('#infoBtn').classList.toggle('active', reelsState.showInfo);
  $('#hudBottomLeft').hidden = !reelsState.showInfo || reelsState.hudHidden || reelsState.history.length === 0;

  const chip = $('#folderChip');
  if (reelsState.folderOverride) {
    chip.textContent = `${reelsState.folderOverride} ×`;
    chip.hidden = false;
  } else {
    chip.hidden = true;
  }

  const qt = activeMediaType();
  $$('[data-quick-type]').forEach(btn => {
    btn.classList.toggle('selected', btn.dataset.quickType === qt);
  });

  $('#prevSlideBtn').disabled = reelsState.activeIndex <= 0;
  $('#nextSlideBtn').disabled = reelsState.history.length <= 1 && reelsState.totalMatching <= 1;
}

async function fetchMoreSlides(limit = 12, opts = {}) {
  if (reelsState.loadingFeed && !opts.abortPrevious) return [];
  if (opts.abortPrevious && reelsState.feedAbortCtrl) {
    try { reelsState.feedAbortCtrl.abort(); } catch {}
  }
  const gen = reelsState.feedGen;
  const ctrl = new AbortController();
  reelsState.feedAbortCtrl = ctrl;
  reelsState.loadingFeed = true;
  try {
    const body = {
      limit,
      media_type: activeMediaType(),
      seen: [...reelsState.seenPaths].slice(-800),
    };
    if (reelsState.folderOverride) body.folder = reelsState.folderOverride;
    const res = await api('reels/feed', body, { signal: ctrl.signal });
    if (gen !== reelsState.feedGen) return [];
    reelsState.totalMatching = Number(res.total) || 0;
    const added = [];
    for (const item of res.items || []) {
      const key = `${item.drive || 'primary'}::${item.path}`;
      const last = reelsState.history.at(-1);
      if (last && `${last.drive || 'primary'}::${last.path}` === key && reelsState.totalMatching > 1) continue;
      reelsState.history.push(item);
      reelsState.seenPaths.add(key);
      added.push(item);
    }
    if (res.cycled) reelsState.seenPaths.clear();
    return added;
  } catch (err) {
    if (!err?.aborted) toast(err.message || 'Failed to load media feed', 'error');
    return [];
  } finally {
    if (reelsState.feedAbortCtrl === ctrl) {
      reelsState.loadingFeed = false;
      reelsState.feedAbortCtrl = null;
    }
  }
}

async function reloadFeed(resetScroll = true, triggerEl = null) {
  const gen = ++reelsState.feedGen;
  if (reelsState.feedAbortCtrl) {
    try { reelsState.feedAbortCtrl.abort(); } catch {}
  }
  return withBusy(triggerEl, async () => {
    clearAutoAdvance();
    clearAllBlobCache();
    reelsState.history = [];
    reelsState.seenPaths.clear();
    reelsState.activeIndex = 0;
    $('#feedViewport').innerHTML = '';
    const added = await fetchMoreSlides(12, { abortPrevious: true });
    if (gen !== reelsState.feedGen) return;
    appendSlots(added);
    updateEmptyState();
    if (resetScroll) $('#feedViewport').scrollTop = 0;
    if (reelsState.history.length) {
      await activateSlide(0);
    }
  });
}

function appendSlots(items) {
  const viewport = $('#feedViewport');
  const start = viewport.children.length;
  items.forEach((item, offset) => {
    const slot = document.createElement('div');
    slot.className = 'reel-slot';
    slot.dataset.idx = String(start + offset);
    slot.dataset.path = item.path;
    viewport.appendChild(slot);
  });
}

function updateEmptyState() {
  const empty = reelsState.history.length === 0;
  $('#playerEmpty').hidden = !empty;
  $('#hudBottomLeft').hidden = empty || !reelsState.showInfo || reelsState.hudHidden;
  $('#hudRail').hidden = empty;
  $('#progressBarWrap').hidden = empty;
  if (empty) {
    $('#emptyTitle').textContent = reelsState.folderOverride
      ? `No matching media in "${reelsState.folderOverride}"`
      : 'No media matched your Reels filters';
  }
}

function resolveImageSrc(item) {
  const cached = blobCache.get(`${item.drive || 'primary'}::${item.path}`);
  if (cached && cached.stamp === item.stamp) return cached.objectUrl;
  return item.url;
}

function mountSlotMedia(idx) {
  const viewport = $('#feedViewport');
  const slot = viewport.children[idx];
  const item = reelsState.history[idx];
  if (!slot || !item || slot.dataset.mounted === '1') return;

  slot.dataset.mounted = '1';
  slot.innerHTML = '<div class="reel-loading"><div class="spinner"></div></div>';

  if (item.kind === 'image') {
    const img = document.createElement('img');
    img.className = 'reel-media';
    img.alt = item.name;
    img.decoding = 'async';
    img.src = resolveImageSrc(item);
    const done = () => {
      const sp = slot.querySelector('.reel-loading');
      if (sp) sp.remove();
    };
    img.onload = done;
    img.onerror = done;
    slot.appendChild(img);
  } else {
    const vid = document.createElement('video');
    vid.className = 'reel-media';
    vid.src = item.url;
    vid.preload = idx === reelsState.activeIndex ? 'auto' : 'metadata';
    vid.playsInline = true;
    vid.muted = reelsState.muted;
    vid.loop = reelsState.settings.video_end !== 'next';
    vid.disablePictureInPicture = true;

    const clearSpinner = () => {
      const sp = slot.querySelector('.reel-loading');
      if (sp) sp.remove();
    };
    vid.addEventListener('loadeddata', clearSpinner);
    vid.addEventListener('canplay', clearSpinner);
    vid.addEventListener('error', clearSpinner);
    vid.addEventListener('timeupdate', () => {
      if (idx === reelsState.activeIndex && !reelsState.scrubbing && vid.duration > 0) {
        $('#scrubber').value = String(Math.round((vid.currentTime / vid.duration) * 1000));
        $('#scrubberTime').textContent = `${formatSec(vid.currentTime)} / ${formatSec(vid.duration)}`;
        $('#scrubberTime').hidden = false;
      }
    });
    vid.addEventListener('ended', () => {
      if (idx === reelsState.activeIndex && reelsState.settings.video_end === 'next' && !reelsState.paused) {
        goToSlide(reelsState.activeIndex + 1);
      }
    });
    slot.appendChild(vid);
  }
}

function unmountSlotMedia(idx) {
  const slot = $('#feedViewport').children[idx];
  if (!slot || slot.dataset.mounted !== '1') return;
  const vid = slot.querySelector('video');
  if (vid) {
    try {
      vid.pause();
      vid.removeAttribute('src');
      vid.load();
    } catch {}
  }
  slot.innerHTML = '';
  slot.dataset.mounted = '0';
}

function reconcileWindow(centerIdx) {
  const lookahead = Math.max(1, Math.min(3, Number(reelsState.settings.preload_count) || 2));
  const minKeep = Math.max(0, centerIdx - 1);
  const maxKeep = Math.min(reelsState.history.length - 1, centerIdx + lookahead);
  const viewport = $('#feedViewport');
  for (let i = 0; i < viewport.children.length; i++) {
    if (i >= minKeep && i <= maxKeep) {
      mountSlotMedia(i);
    } else {
      unmountSlotMedia(i);
    }
  }
}

async function prefetchSlide(item) {
  if (!item) return;
  const cacheKey = `${item.drive || 'primary'}::${item.path}`;
  if (item.kind === 'image') {
    const existing = blobCache.get(cacheKey);
    if (existing && existing.stamp === item.stamp) {
      blobCache.delete(cacheKey);
      blobCache.set(cacheKey, existing);
      return;
    }
    if (inflightPrefetch.has(cacheKey)) return;
    const ctrl = new AbortController();
    inflightPrefetch.set(cacheKey, ctrl);
    try {
      const res = await fetch(item.url, { signal: ctrl.signal, credentials: 'same-origin' });
      if (!res.ok) return;
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const probe = new Image();
      probe.src = objectUrl;
      if (typeof probe.decode === 'function') {
        await probe.decode().catch(() => {});
      }
      blobCache.set(cacheKey, { objectUrl, stamp: item.stamp, kind: 'image' });
      const mountedSlot = $$(`.reel-slot`, $('#feedViewport')).find(s => s.dataset.path === item.path);
      const mountedImg = mountedSlot?.querySelector('img.reel-media');
      if (mountedImg && mountedImg.src !== objectUrl) {
        mountedImg.src = objectUrl;
      }
      while (blobCache.size > 8) {
        const oldestKey = blobCache.keys().next().value;
        const oldest = blobCache.get(oldestKey);
        blobCache.delete(oldestKey);
        if (oldest) try { URL.revokeObjectURL(oldest.objectUrl); } catch {}
      }
    } catch {} finally {
      inflightPrefetch.delete(cacheKey);
    }
  } else if (item.kind === 'video') {
    if (videoWarmCache.has(item.url)) return;
    videoWarmCache.add(item.url);
    const ctrl = new AbortController();
    inflightPrefetch.set(cacheKey, ctrl);
    try {
      await fetch(item.url, {
        headers: { Range: 'bytes=0-2097151' },
        signal: ctrl.signal,
        credentials: 'same-origin',
      });
      if (videoWarmCache.size > 10) {
        videoWarmCache.delete(videoWarmCache.values().next().value);
      }
    } catch {} finally {
      inflightPrefetch.delete(cacheKey);
    }
  }
}

function lookaheadWarmup(centerIdx) {
  const count = Math.max(1, Math.min(3, Number(reelsState.settings.preload_count) || 2));
  for (let offset = 1; offset <= count; offset++) {
    const item = reelsState.history[centerIdx + offset];
    if (item) prefetchSlide(item);
  }
}

function pauseActiveMedia() {
  $$('.reel-media', $('#feedViewport')).forEach(el => {
    if (el.tagName === 'VIDEO') {
      try { el.pause(); } catch {}
    }
  });
}

function clearAutoAdvance() {
  if (reelsState.autoTimerId) {
    clearInterval(reelsState.autoTimerId);
    reelsState.autoTimerId = null;
  }
}

function startImageTimerIfEnabled(item) {
  clearAutoAdvance();
  const sec = Number(reelsState.settings.auto_advance_sec) || 0;
  $('#scrubberTime').hidden = true;
  if (!item || item.kind !== 'image' || sec <= 0) {
    if (item && item.kind === 'image') $('#scrubber').value = '0';
    return;
  }
  reelsState.autoStartedAt = performance.now();
  reelsState.autoTimerId = setInterval(() => {
    if (reelsState.paused || reelsState.route !== 'player') {
      reelsState.autoStartedAt = performance.now() - ((Number($('#scrubber').value) / 1000) * sec * 1000);
      return;
    }
    const elapsed = (performance.now() - reelsState.autoStartedAt) / 1000;
    const pct = Math.min(1000, Math.round((elapsed / sec) * 1000));
    $('#scrubber').value = String(pct);
    if (elapsed >= sec) {
      clearAutoAdvance();
      goToSlide(reelsState.activeIndex + 1);
    }
  }, 100);
}

async function resumeActiveMedia() {
  const item = reelsState.history[reelsState.activeIndex];
  const slot = $('#feedViewport').children[reelsState.activeIndex];
  if (!item || !slot) return;
  const vid = slot.querySelector('video');
  $('#unmutePrompt').hidden = true;
  if (vid) {
    if (vid.preload !== 'auto') vid.preload = 'auto';
    vid.muted = reelsState.muted;
    vid.loop = reelsState.settings.video_end !== 'next';
    if (!reelsState.paused) {
      try {
        await vid.play();
      } catch {
        // Fallback when unmuted autoplay is blocked by browser policy
        if (!vid.muted) {
          vid.muted = true;
          reelsState.muted = true;
          syncHudButtons();
          $('#unmutePrompt').hidden = false;
          try { await vid.play(); } catch {}
        }
      }
    }
  } else {
    startImageTimerIfEnabled(item);
  }
}

async function activateSlide(idx) {
  if (idx < 0 || idx >= reelsState.history.length) return;
  reelsState.activeIndex = idx;
  clearAutoAdvance();
  lookaheadWarmup(idx);
  reconcileWindow(idx);

  const item = reelsState.history[idx];
  const poolTotal = Math.max(1, reelsState.totalMatching || reelsState.history.length);
  const displayPos = (idx % poolTotal) + 1;
  $('#hudCounter').textContent = `${displayPos} / ${poolTotal}`;
  $('#hudFolder').textContent = item.folder || 'External Storage';
  $('#hudKindBadge').textContent = item.ext ? item.ext.toUpperCase() : item.kind.toUpperCase();
  $('#hudSub').textContent = `${bytes(item.size)} · ${shortDate(item.created)}`;
  $('#downloadBtn').href = item.download_url;
  $('#downloadBtn').setAttribute('download', item.name);
  $('#scrubber').value = '0';
  $('#scrubberTime').hidden = item.kind !== 'video';

  $$('video', $('#feedViewport')).forEach(v => {
    const parentIdx = Number(v.closest('.reel-slot')?.dataset.idx ?? -1);
    if (parentIdx !== idx) {
      try { v.pause(); } catch {}
    }
  });

  syncHudButtons();
  resumeActiveMedia();

  // Replenish queue smoothly before reaching the end
  const prefetchMargin = reelsState.totalMatching <= 3 ? 0 : 4;
  if (reelsState.history.length - 1 - idx <= prefetchMargin && reelsState.totalMatching > 1) {
    const more = await fetchMoreSlides(12);
    if (more.length) {
      appendSlots(more);
      reconcileWindow(reelsState.activeIndex);
    }
  }
}

async function goToSlide(targetIdx) {
  if (targetIdx < 0) return;
  if (targetIdx >= reelsState.history.length) {
    const more = await fetchMoreSlides(12);
    if (more.length) appendSlots(more);
  }
  const bounded = Math.min(targetIdx, reelsState.history.length - 1);
  if (bounded < 0) return;
  const vp = $('#feedViewport');
  const h = vp.clientHeight || window.innerHeight;
  reelsState.programmaticUntil = performance.now() + 600;
  vp.scrollTo({ top: bounded * h, behavior: 'smooth' });
  await activateSlide(bounded);
}

// Viewport scroll tracking
const viewport = $('#feedViewport');
viewport.addEventListener('scroll', () => {
  clearTimeout(reelsState.scrollTimerId);
  if (performance.now() < reelsState.programmaticUntil) return;
  reelsState.scrollTimerId = setTimeout(() => {
    if (performance.now() < reelsState.programmaticUntil) return;
    const h = viewport.clientHeight || 1;
    const settled = Math.round(viewport.scrollTop / h);
    if (settled !== reelsState.activeIndex && settled >= 0 && settled < reelsState.history.length) {
      activateSlide(settled);
    }
  }, 130);
}, { passive: true });

// Scrubber interaction
$('#scrubber').addEventListener('input', () => {
  reelsState.scrubbing = true;
  const slot = viewport.children[reelsState.activeIndex];
  const vid = slot?.querySelector('video');
  if (vid && vid.duration > 0) {
    vid.currentTime = (Number($('#scrubber').value) / 1000) * vid.duration;
  }
});
$('#scrubber').addEventListener('change', () => { reelsState.scrubbing = false; });

// HUD actions
$('#muteBtn').onclick = () => {
  reelsState.muted = !reelsState.muted;
  localStorage.setItem('zdl_reels_muted', reelsState.muted ? '1' : '0');
  const vid = viewport.children[reelsState.activeIndex]?.querySelector('video');
  if (vid) vid.muted = reelsState.muted;
  $('#unmutePrompt').hidden = true;
  syncHudButtons();
};

$('#unmutePrompt').onclick = () => {
  reelsState.muted = false;
  localStorage.setItem('zdl_reels_muted', '0');
  const vid = viewport.children[reelsState.activeIndex]?.querySelector('video');
  if (vid) {
    vid.muted = false;
    vid.play().catch(() => {});
  }
  $('#unmutePrompt').hidden = true;
  syncHudButtons();
};

$('#playBtn').onclick = () => {
  reelsState.paused = !reelsState.paused;
  const slot = viewport.children[reelsState.activeIndex];
  const vid = slot?.querySelector('video');
  if (vid) {
    if (reelsState.paused) vid.pause();
    else vid.play().catch(() => {});
  }
  syncHudButtons();
};

// Tap on media toggles Play/Pause gently
viewport.addEventListener('click', e => {
  if (e.target.closest('.hud-rail, .hud-top, .scrubber-wrap, .hud-restore')) return;
  const slot = viewport.children[reelsState.activeIndex];
  if (slot && slot.querySelector('video')) {
    $('#playBtn').click();
  }
});

$('#fitBtn').onclick = () => {
  reelsState.fit = reelsState.fit === 'cover' ? 'contain' : 'cover';
  localStorage.setItem('zdl_reels_fit', reelsState.fit);
  syncHudButtons();
};

$('#infoBtn').onclick = () => {
  reelsState.showInfo = !reelsState.showInfo;
  localStorage.setItem('zdl_reels_info', reelsState.showInfo ? '1' : '0');
  syncHudButtons();
};

$('#copyPathBtn').onclick = async () => {
  const item = reelsState.history[reelsState.activeIndex];
  if (!item) return;
  let ok = false;
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(item.path);
      ok = true;
    } catch {}
  }
  if (!ok) {
    const ta = document.createElement('textarea');
    ta.value = item.path;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, item.path.length);
    try { ok = document.execCommand('copy'); } catch {}
    ta.remove();
  }
  toast(ok ? `Copied path: ${item.path}` : item.path, ok ? 'success' : 'info');
};

$('#hudToggleBtn').onclick = () => { reelsState.hudHidden = true; syncHudButtons(); };
$('#hudRestoreBtn').onclick = () => { reelsState.hudHidden = false; syncHudButtons(); };
$('#prevSlideBtn').onclick = () => goToSlide(reelsState.activeIndex - 1);
$('#nextSlideBtn').onclick = () => goToSlide(reelsState.activeIndex + 1);
$('#shuffleBtn').onclick = e => reloadFeed(true, e.currentTarget);
$('#openSettingsBtn').onclick = () => setRoute('settings', true);
$('#emptySettingsBtn').onclick = () => setRoute('settings', true);
$('#emptyRescanBtn').onclick = e => rescanCatalog(true, { trigger: e.currentTarget, busyText: 'Scanning…' });

$('#folderChip').onclick = e => {
  reelsState.folderOverride = '';
  window.history.replaceState({ route: 'player' }, '', '/reels');
  reloadFeed(true, e.currentTarget);
};

$$('[data-quick-type]').forEach(btn => {
  btn.onclick = () => {
    reelsState.quickType = btn.dataset.quickType;
    syncHudButtons();
    reloadFeed(true, btn);
  };
});

// Delete flow
function confirmDeleteModal(item) {
  return new Promise(resolve => {
    const dlg = $('#confirmDialog');
    $('#confirmTitle').textContent = 'Delete Media File';
    $('#confirmMessage').textContent = `Permanently delete "${item.name}" from External Storage (${item.folder || 'Root'})?`;
    let settled = false;
    const cleanup = ans => {
      if (settled) return;
      settled = true;
      dlg.removeEventListener('cancel', onCancel);
      if (dlg.open) dlg.close();
      resolve(ans);
    };
    const onCancel = e => { e.preventDefault(); cleanup(false); };
    dlg.addEventListener('cancel', onCancel);
    $('#confirmCloseBtn').onclick = () => cleanup(false);
    $('#confirmCancelBtn').onclick = () => cleanup(false);
    $('#confirmAcceptBtn').onclick = () => cleanup(true);
    dlg.showModal();
  });
}

$('#deleteBtn').onclick = async e => {
  const delBtn = e.currentTarget;
  const item = reelsState.history[reelsState.activeIndex];
  if (!item) return;
  const wasPaused = reelsState.paused;
  pauseActiveMedia();
  const ok = await confirmDeleteModal(item);
  if (!ok) {
    if (!wasPaused) resumeActiveMedia();
    return;
  }
  await withBusy(delBtn, async () => {
    try {
      await api('files/delete', { confirm: true, files: [{ drive: item.drive || 'primary', path: item.path, stamp: item.stamp }] });
      toast(`Deleted ${item.name}`, 'success');
      const rmIdx = reelsState.activeIndex;
      unmountSlotMedia(rmIdx);
      reelsState.history.splice(rmIdx, 1);
      const vp = $('#feedViewport');
      if (vp.children[rmIdx]) vp.children[rmIdx].remove();
      for (let i = 0; i < vp.children.length; i++) vp.children[i].dataset.idx = String(i);
      reelsState.totalMatching = Math.max(0, reelsState.totalMatching - 1);
      updateEmptyState();
      if (reelsState.history.length > 0) {
        await activateSlide(Math.min(rmIdx, reelsState.history.length - 1));
      }
    } catch (err) {
      toast(err.message || 'Could not delete file', 'error');
    }
  });
};

// Keyboard shortcuts
document.addEventListener('keydown', e => {
  if (reelsState.route !== 'player' || !reelsState.authenticated) return;
  if ($('#confirmDialog').open) return;
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName || '')) return;
  if (e.key === 'ArrowDown' || e.key === 'j' || e.key === 'J') {
    e.preventDefault();
    goToSlide(reelsState.activeIndex + 1);
  } else if (e.key === 'ArrowUp' || e.key === 'k' || e.key === 'K') {
    e.preventDefault();
    goToSlide(reelsState.activeIndex - 1);
  } else if (e.key === ' ') {
    e.preventDefault();
    $('#playBtn').click();
  } else if (e.key === 'm' || e.key === 'M') {
    $('#muteBtn').click();
  } else if (e.key === 'f' || e.key === 'F') {
    $('#fitBtn').click();
  } else if (e.key === 'i' || e.key === 'I') {
    $('#infoBtn').click();
  } else if (e.key === 'h' || e.key === 'H') {
    reelsState.hudHidden = !reelsState.hudHidden;
    syncHudButtons();
  } else if (e.key === 's' || e.key === 'S') {
    setRoute('settings', true);
  }
});

// ==================== STANDALONE SETTINGS VIEW ====================
async function openSettingsScreen() {
  reelsState.draftSettings = JSON.parse(JSON.stringify(reelsState.settings));
  renderDraftControls();
  await loadFolderTree();
}

async function loadFolderTree() {
  try {
    const res = await api('reels/folders');
    reelsState.tree = res || reelsState.tree;
    renderStatsStrip();
    renderFolderLists();
  } catch (err) {
    toast(err.message || 'Could not load folder tree', 'error');
  }
}

async function rescanCatalog(reloadAfter = false, triggerEl = null) {
  return withBusy(triggerEl || { trigger: $('#rescanReelsBtn'), busyText: 'Scanning…' }, async () => {
    try {
      const res = await api('reels/reindex', {});
      toast(`Indexed ${res.total || 0} media item(s) across External Storage.`, 'success');
      if (reelsState.route === 'settings') await loadFolderTree();
      if (reloadAfter) await reloadFeed(true);
    } catch (err) {
      toast(err.message || 'Rescan failed', 'error');
    }
  });
}

function renderStatsStrip() {
  const t = reelsState.tree || {};
  $('#statTotal').textContent = String(t.total || 0);
  $('#statImages').textContent = String(t.images || 0);
  $('#statVideos').textContent = String(t.videos || 0);
  $('#statUpdated').textContent = t.indexed_at ? shortDate(t.indexed_at) : 'Not indexed';
}

function renderDraftControls() {
  const d = reelsState.draftSettings;
  $$('[data-scope-mode]').forEach(btn => {
    btn.classList.toggle('selected', btn.dataset.scopeMode === d.scope);
  });
  $('#allScopeNote').hidden = d.scope !== 'all';
  $('#selectedScopePanel').hidden = d.scope !== 'selected';

  $('#cfgMediaType').value = d.media_type || 'all';
  $('#cfgOrder').value = d.order || 'smart';
  $('#cfgAutoAdvance').value = String(d.auto_advance_sec ?? 0);
  $('#cfgVideoEnd').value = d.video_end || 'loop';
  $('#cfgFit').value = d.fit || 'contain';
  $('#cfgPreload').value = String(d.preload_count ?? 2);
  $('#cfgMinSize').value = String(d.min_size_kb ?? 0);
  $('#cfgDefaultMuted').checked = !!d.default_muted;
  $('#cfgBrowserSafe').checked = d.browser_safe !== false;
}

function renderFolderLists() {
  const d = reelsState.draftSettings;
  const folders = reelsState.tree.folders || [];
  const q = reelsState.folderQuery.trim().toLowerCase();
  const incSet = new Set(d.folders || []);
  const excSet = new Set(d.exclude_folders || []);

  const visible = q ? folders.filter(f => f.path.toLowerCase().includes(q)) : folders;
  const incRoot = $('#folderTreeList');
  if (!visible.length) {
    incRoot.innerHTML = `<div class="folder-empty">${folders.length ? 'No folders match that filter.' : 'No subfolders found in External Storage yet.'}</div>`;
  } else {
    incRoot.innerHTML = visible.map(f => {
      const checked = incSet.has(f.path);
      const pad = Math.min(4, f.depth || 0) * 16;
      const directTotal = f.direct_images + f.direct_videos;
      const meta = f.total === directTotal ? `${f.total} items` : `${f.total} (+sub)`;
      const titleMeta = `${f.total} items (${f.images} img, ${f.videos} vid incl. subfolders)`;
      return `
        <label class="folder-item" role="listitem">
          <span class="folder-item-left" style="padding-left:${pad}px">
            <input type="checkbox" data-inc-folder="${E(f.path)}" ${checked ? 'checked' : ''}>
            <span class="folder-name" title="${E(f.path)}">${E(f.name)}</span>
          </span>
          <span class="folder-count" title="${E(titleMeta)}">${E(meta)}</span>
        </label>
      `;
    }).join('');
  }

  const excRoot = $('#excludeFolderList');
  $('#excludeCount').textContent = String(excSet.size);
  if (!folders.length) {
    excRoot.innerHTML = '<div class="folder-empty">No folders to exclude.</div>';
  } else {
    excRoot.innerHTML = folders.map(f => {
      const checked = excSet.has(f.path);
      const pad = Math.min(4, f.depth || 0) * 14;
      return `
        <label class="folder-item" role="listitem">
          <span class="folder-item-left" style="padding-left:${pad}px">
            <input type="checkbox" data-exc-folder="${E(f.path)}" ${checked ? 'checked' : ''}>
            <span class="folder-name" title="${E(f.path)}">${E(f.path)}</span>
          </span>
          <span class="folder-count">${f.total} items</span>
        </label>
      `;
    }).join('');
  }
}

function syncDraftFromForm() {
  const d = reelsState.draftSettings;
  d.media_type = $('#cfgMediaType').value;
  d.order = $('#cfgOrder').value;
  d.auto_advance_sec = Number($('#cfgAutoAdvance').value);
  d.video_end = $('#cfgVideoEnd').value;
  d.fit = $('#cfgFit').value;
  d.preload_count = Number($('#cfgPreload').value);
  d.min_size_kb = Number($('#cfgMinSize').value);
  d.default_muted = $('#cfgDefaultMuted').checked;
  d.browser_safe = $('#cfgBrowserSafe').checked;
}

async function saveDraftSettings(openPlayer = false, triggerEl = null) {
  syncDraftFromForm();
  return withBusy(triggerEl, async () => {
    try {
      const res = await api('reels/settings', reelsState.draftSettings);
      applySettingsToState(res.settings, true);
      clearAutoAdvance();
      clearAllBlobCache();
      reelsState.history = [];
      reelsState.seenPaths.clear();
      reelsState.activeIndex = 0;
      toast('Reels settings saved.', 'success');
      if (openPlayer) {
        setRoute('player', true);
        await reloadFeed(true);
      }
    } catch (err) {
      toast(err.message || 'Could not save Reels settings', 'error');
    }
  });
}

// Settings event listeners
$('#backToPlayerBtn').onclick = () => {
  setRoute('player', true);
  if (!reelsState.history.length) reloadFeed(true);
};
$('#settingsThemeBtn').onclick = () => applyTheme(!reelsState.darkMode);
$('#rescanReelsBtn').onclick = e => rescanCatalog(false, { trigger: e.currentTarget, busyText: 'Scanning…' });
$('#saveReelsBtn').onclick = e => saveDraftSettings(false, { trigger: e.currentTarget, busyText: 'Saving…' });
$('#saveAndWatchBtn').onclick = e => saveDraftSettings(true, { trigger: e.currentTarget, busyText: 'Saving…' });

$$('[data-scope-mode]').forEach(btn => {
  btn.onclick = () => {
    reelsState.draftSettings.scope = btn.dataset.scopeMode;
    renderDraftControls();
  };
});

$('#folderFilterInput').addEventListener('input', e => {
  reelsState.folderQuery = e.target.value || '';
  renderFolderLists();
});

$('#selectAllFoldersBtn').onclick = () => {
  reelsState.draftSettings.folders = (reelsState.tree.folders || []).map(f => f.path);
  renderFolderLists();
};
$('#clearFoldersBtn').onclick = () => {
  reelsState.draftSettings.folders = [];
  renderFolderLists();
};

$('#folderTreeList').addEventListener('change', e => {
  const box = e.target.closest('[data-inc-folder]');
  if (!box) return;
  const set = new Set(reelsState.draftSettings.folders || []);
  if (box.checked) set.add(box.dataset.incFolder);
  else set.delete(box.dataset.incFolder);
  reelsState.draftSettings.folders = [...set];
});

$('#excludeFolderList').addEventListener('change', e => {
  const box = e.target.closest('[data-exc-folder]');
  if (!box) return;
  const set = new Set(reelsState.draftSettings.exclude_folders || []);
  if (box.checked) set.add(box.dataset.excFolder);
  else set.delete(box.dataset.excFolder);
  reelsState.draftSettings.exclude_folders = [...set];
  $('#excludeCount').textContent = String(set.size);
});

async function boot() {
  applyTheme(reelsState.darkMode);
  hydrateStaticIcons();
  const tryAuth = async () => {
    try {
      const a = await api('auth');
      reelsState.setup = !!a.setup;
      reelsState.authenticated = !!a.authenticated;
      reelsState.csrf = a.csrf || '';
      renderAuthGate();
      if (reelsState.authenticated) {
        await loadReelsInitial();
      }
    } catch (err) {
      toast(err.message || 'Connecting to server…', 'warning');
      renderAuthGate();
      setTimeout(tryAuth, 2000);
    }
  };
  await tryAuth();
}

boot();
