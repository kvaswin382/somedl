'use strict';

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];

const state = {
  authenticated: false,
  setup: false,
  csrf: '',
  jobs: [],
  torrents: [],
  storage: { ready: true, free: 0, total: 0 },
  drives: { drives: [], default_drive: 'primary', drive_failover: true, drive_priority: [], aggregate: {} },
  settings: {},
  settings_schema: {},
  platforms: {},
  cookie_status: {},
  engine_versions: {},
  speedtest: { status: 'idle', history: [] },
  about: null,
  tools: {},
  version: '3.4.1',
  uptime: 0,
  session_days: 35,
  threads_policy: {},
  instagram_policy: {},
  telegram_result: {},
};

let currentPage = 'queue';
let settingsTab = 'general';
let queueLane = 'base';
let filter = 'all';
let queuePage = 1;
let queuePageSize = 20;
const selectedJobs = new Set();

let currentPlatform = 'instagram';
let currentDrive = 'primary';
let currentFolder = '';
let fileView = localStorage.getItem('zdl_file_view') || 'grid';
let filePage = 1;
let filePageSize = 24;
let fileSort = 'date-desc';
let fileSearch = '';
const selectedFiles = new Set();
const fileHistory = [{ drive: 'primary', path: '', page: 1, sort: 'date-desc', pageSize: 24, search: '' }];
let fileHistoryPos = 0;
const folderViewMemory = new Map();
let currentEntries = [];
let lastFilesData = null;
let filesSeq = 0;
let filesInFlight = false;
let previewList = [];
let previewIndex = -1;

let speedFilter = 'all';
let speedPage = 1;
const speedPageSize = 15;

let darkMode = localStorage.getItem('zdl_theme') === 'dark';
let settingsLoaded = false;
let timezonesLoaded = false;
let initialStateReady = false;
let initialLoadFailed = false;
let initRetryAttempt = 0;
let retryInitTimer = null;
let pollFails = 0;
let toastTimer = null;
let refreshTimer = null;
let fastTimer = null;
let refreshPromise = null;
let refreshLaterTimer = null;
let forceRefreshPromise = null;
let fastInFlight = false;
let lastRefreshOkAt = 0;
let lastFocusBeforeDialog = null;
let jobsSearchTimer = null;
let filesSearchTimer = null;
let filesAbortCtrl = null;
const busyControls = new Map();

function E(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function bytes(n) {
  let v = Number(n) || 0;
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

function rate(bps) {
  const v = Number(bps) || 0;
  return v > 0 ? `${bytes(v)}/s` : '0 B/s';
}

function eta(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return '—';
  const s = Math.floor(seconds);
  if (s >= 86400) {
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600);
    return `${d}d ${h}h`;
  }
  if (s >= 3600) {
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
    return `${h}h ${m}m`;
  }
  if (s >= 60) {
    const m = Math.floor(s / 60), r = s % 60;
    return `${m}m ${r}s`;
  }
  return `${s}s`;
}

function appTz() {
  return state.settings?.timezone || 'Asia/Kolkata';
}

function appDate(ts) {
  if (!ts) return '—';
  try {
    return new Date(Number(ts) * 1000).toLocaleString(undefined, {
      timeZone: appTz(), year: '2-digit', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit',
    });
  } catch {
    return new Date(Number(ts) * 1000).toLocaleString();
  }
}

function appDateShort(ts) {
  if (!ts) return '—';
  try {
    const d = new Date(Number(ts) * 1000);
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: appTz(), day: '2-digit', month: 'short', year: '2-digit',
    }).formatToParts(d);
    const map = Object.fromEntries(parts.map(p => [p.type, p.value]));
    return `${map.day} ${map.month} ${map.year}`;
  } catch {
    return '—';
  }
}

function svgIcon(name, size = 16) {
  const paths = {
    queue: '<path d="M4 6h16M4 12h16M4 18h10"></path>',
    torrents: '<path d="M12 3v12m0 0l-4-4m4 4l4-4M4 17v2a2 2 0 002 2h12a2 2 0 002-2v-2"></path>',
    files: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z"></path>',
    speed: '<path d="M12 14l4-4M3.34 17A9 9 0 1120.66 17"></path><circle cx="12" cy="14" r="1.5"></circle>',
    tools: '<path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z"></path>',
    settings: '<circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 01-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 01-2.83-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 012.83-2.83l.06.06a1.65 1.65 0 001.82.33H9a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 012.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82V9c.26.6.77 1 1.51 1H21a2 2 0 010 4h-.09a1.65 1.65 0 00-1.51 1z"></path>',
    folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z"></path>',
    file: '<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"></path><polyline points="14 2 14 8 20 8"></polyline>',
    video: '<rect x="2" y="5" width="15" height="14" rx="2"></rect><polygon points="23 7 17 12 23 17 23 7"></polygon>',
    image: '<rect x="3" y="3" width="18" height="18" rx="2"></rect><circle cx="8.5" cy="8.5" r="1.5"></circle><polyline points="21 15 16 10 5 21"></polyline>',
    left: '<polyline points="15 18 9 12 15 6"></polyline>',
    right: '<polyline points="9 18 15 12 9 6"></polyline>',
    up: '<polyline points="18 15 12 9 6 15"></polyline>',
    refresh: '<polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 11-2.12-9.36L23 10"></path>',
    moon: '<path d="M21 12.79A9 9 0 1111.21 3 7 7 0 0021 12.79z"></path>',
    sun: '<circle cx="12" cy="12" r="5"></circle><path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42"></path>',
    logout: '<path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9"></path>',
    eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path><circle cx="12" cy="12" r="3"></circle>',
    info: '<circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line>',
    warn: '<path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line>',
    pause: '<rect x="6" y="4" width="4" height="16" rx="1"></rect><rect x="14" y="4" width="4" height="16" rx="1"></rect>',
    play: '<polygon points="6 4 20 12 6 20 6 4"></polygon>',
    trash: '<polyline points="3 6 5 6 21 6"></polyline><path d="M19 6l-1 14a2 2 0 01-2 2H8a2 2 0 01-2-2L5 6"></path><path d="M10 11v6M14 11v6"></path><path d="M9 6V4a1 1 0 011-1h4a1 1 0 011 1v2"></path>',
    copy: '<rect x="9" y="9" width="13" height="13" rx="2"></rect><path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"></path>',
    edit: '<path d="M12 20h9"></path><path d="M16.5 3.5a2.121 2.121 0 013 3L7 19l-4 1 1-4L16.5 3.5z"></path>',
    globe: '<circle cx="12" cy="12" r="10"></circle><line x1="2" y1="12" x2="22" y2="12"></line><path d="M12 2a15.3 15.3 0 014 10 15.3 15.3 0 01-4 10 15.3 15.3 0 01-4-10 15.3 15.3 0 014-10z"></path>',
    download: '<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line>',
    reels: '<rect x="5" y="2" width="14" height="20" rx="2.5"></rect><polygon points="10 9 15 12 10 15 10 9"></polygon>',
    list: '<line x1="8" y1="6" x2="21" y2="6"></line><line x1="8" y1="12" x2="21" y2="12"></line><line x1="8" y1="18" x2="21" y2="18"></line><line x1="3" y1="6" x2="3.01" y2="6"></line><line x1="3" y1="12" x2="3.01" y2="12"></line><line x1="3" y1="18" x2="3.01" y2="18"></line>',
  };
  const body = paths[name] || paths.file;
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

async function copyText(text, successMsg = 'Copied to clipboard.', flashEl = null) {
  const value = String(text ?? '');
  if (!value) return false;
  let ok = false;
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value);
      ok = true;
    } catch {}
  }
  if (!ok) {
    const host = document.querySelector('dialog[open]') || document.body;
    const ta = document.createElement('textarea');
    ta.value = value;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0';
    host.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, value.length);
    try { ok = document.execCommand('copy'); } catch {}
    ta.remove();
  }
  if (ok && flashEl && flashEl.classList) {
    flashEl.classList.add('copy-flash');
    setTimeout(() => flashEl.classList.remove('copy-flash'), 650);
  }
  toast(ok ? successMsg : 'Copy failed — select and copy manually.', ok ? 'success' : 'warning');
  return ok;
}

document.addEventListener('click', e => {
  const target = e.target.closest('[data-copy-text], #pluginCodeBody');
  if (!target) return;
  const val = target.dataset.copyText !== undefined && target.dataset.copyText !== ''
    ? target.dataset.copyText
    : target.textContent;
  const msg = target.id === 'pluginCodeBody'
    ? 'Plugin source copied to clipboard.'
    : (target.dataset.copyLabel || 'Copied to clipboard.');
  copyText(val, msg, target);
});

function hydrateIcons() {
  $$('[data-ico]').forEach(el => { el.innerHTML = svgIcon(el.dataset.ico, 19); });
  $('#filesBack').innerHTML = svgIcon('left', 16);
  $('#filesForward').innerHTML = svgIcon('right', 16);
  $('#filesUp').innerHTML = svgIcon('up', 16);
  $('#refreshFiles').innerHTML = svgIcon('refresh', 15);
  $('#deleteFolder').innerHTML = svgIcon('trash', 15);
  $('#copyPluginCode').innerHTML = svgIcon('copy', 15);
  $('#copyPluginCode').onclick = () => copyText($('#pluginCodeBody').textContent || '', 'Plugin source copied to clipboard.');
  $('#mobileLogoutBtn').innerHTML = svgIcon('logout', 16);
  const mobileReels = $('#mobileReelsBtn');
  if (mobileReels) mobileReels.innerHTML = svgIcon('reels', 16);
  $('#toggleAuthPass').innerHTML = svgIcon('eye', 16);
}

function applyTheme(dark) {
  darkMode = !!dark;
  localStorage.setItem('zdl_theme', darkMode ? 'dark' : 'light');
  document.body.classList.toggle('dark', darkMode);
  $('#themeBtn').textContent = darkMode ? 'Light Mode' : 'Dark Mode';
  $('#mobileThemeBtn').innerHTML = svgIcon(darkMode ? 'sun' : 'moon', 16);
}

function mountToastToTopLayer() {
  const el = $('#toast');
  if (!el) return;
  const openDialogs = $$('dialog[open]');
  const targetParent = openDialogs.length ? openDialogs.at(-1) : document.body;
  if (el.parentElement !== targetParent) targetParent.appendChild(el);
  if (typeof el.showPopover === 'function') {
    try { el.showPopover(); } catch {}
  }
}

function hideToast() {
  const el = $('#toast');
  if (!el) return;
  clearTimeout(toastTimer);
  if (typeof el.hidePopover === 'function') {
    try { el.hidePopover(); } catch {}
  }
  el.hidden = true;
  if ($('#toastText')) $('#toastText').textContent = '';
}

function toast(text, type = 'info') {
  const el = $('#toast');
  const labels = { success: 'Success', error: 'Error', warning: 'Warning', info: 'Info' };
  el.dataset.type = type in labels ? type : 'info';
  $('#toastLabel').textContent = labels[el.dataset.type];
  $('#toastText').textContent = text;
  el.hidden = false;
  mountToastToTopLayer();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => hideToast(), 5500);
}

$('#toastClose').onclick = () => hideToast();

function openDialog(id) {
  const dlg = typeof id === 'string' ? $('#' + id) : id;
  if (!dlg) return;
  if (!dlg.open) {
    lastFocusBeforeDialog = document.activeElement;
    dlg.showModal();
  }
  if (dlg.id === 'downloadDialog') {
    if (typeof setDownloadStep === 'function') setDownloadStep(0);
    if (typeof evaluateDownloadRouting === 'function') evaluateDownloadRouting();
  }
  if (!$('#toast').hidden) mountToastToTopLayer();
}

function closeDialog(dlg) {
  if (!dlg) return;
  if (dlg.open) dlg.close();
  if (!$('#toast').hidden) mountToastToTopLayer();
  if (lastFocusBeforeDialog && typeof lastFocusBeforeDialog.focus === 'function') {
    try { lastFocusBeforeDialog.focus(); } catch {}
  }
}

document.addEventListener('click', e => {
  const closeBtn = e.target.closest('[data-close], [data-dialog-cancel]');
  if (closeBtn) {
    const dlg = closeBtn.closest('dialog');
    if (dlg) closeDialog(dlg);
    return;
  }
  if (e.target.tagName === 'DIALOG' && e.target.open) {
    const box = e.target.querySelector('.dialog-box, .preview-shell');
    if (box) {
      const r = box.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) {
        closeDialog(e.target);
      }
    }
  }
});

function uiMessage(text, opts = {}) {
  const dlg = $('#messageDialog');
  const isPrompt = !!opts.prompt;
  const danger = !!opts.danger;
  $('#messageTitle').textContent = opts.title || (isPrompt ? 'Input Required' : danger ? 'Confirm Action' : 'Confirm');
  $('#messageText').textContent = text;
  const badge = $('#messageBadge');
  badge.className = 'msg-badge ' + (danger ? 'danger' : 'info');
  badge.innerHTML = svgIcon(danger ? 'warn' : 'info', 16);
  const inputWrap = $('#messageInputWrap');
  const input = $('#messageInput');
  inputWrap.hidden = !isPrompt;
  input.value = isPrompt ? (opts.defaultValue ?? '') : '';
  input.placeholder = opts.placeholder || '';
  const accept = $('#messageAccept');
  accept.textContent = opts.accept || 'Confirm';
  accept.className = danger ? 'danger' : 'primary';

  return new Promise(resolve => {
    let settled = false;
    const finish = val => {
      if (settled) return;
      settled = true;
      dlg.removeEventListener('close', onClose);
      closeDialog(dlg);
      resolve(val);
    };
    const onClose = () => finish(isPrompt ? null : false);
    dlg.addEventListener('close', onClose);
    $('#messageCancel').onclick = () => finish(isPrompt ? null : false);
    $('#messageForm').onsubmit = ev => {
      ev.preventDefault();
      finish(isPrompt ? input.value : true);
    };
    dlg.oncancel = ev => {
      ev.preventDefault();
      finish(isPrompt ? null : false);
    };
    openDialog(dlg);
    setTimeout(() => (isPrompt ? input : accept).focus(), 20);
  });
}

async function api(path, body = null, opts = {}) {
  const headers = {};
  const init = { method: body === null ? 'GET' : 'POST', headers, credentials: 'same-origin' };
  if (body !== null) {
    headers['Content-Type'] = 'application/json';
    if (state.csrf) headers['X-Zedair-CSRF'] = state.csrf;
    init.body = JSON.stringify(body);
  }
  const ctrl = new AbortController();
  const routePath = path.replace(/^\/+/, '');
  const slowRoute = /^(remotes|backup|cleaner|storage\/|system|files\/|folders|drives|vpn\/|torrent|cache\/|thumbnails\/|reels\/|engines|plugins|usage|activity|speedtest)/.test(routePath);
  const timeoutMs = opts.timeout || (slowRoute ? 95000 : routePath === 'state' ? 25000 : 15000);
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
  let resp;
  try {
    resp = await fetch('/api/' + routePath, init);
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
  if (resp.status === 401 && path !== 'auth' && path !== 'login' && path !== 'setup') {
    state.authenticated = false;
    initialStateReady = false;
    initialLoadFailed = false;
    initRetryAttempt = 0;
    clearTimeout(retryInitTimer);
    retryInitTimer = null;
    updateAuthScreen();
  }
  const text = await resp.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { error: text || `HTTP ${resp.status}` }; }
  if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
  return data;
}

function resolveBusyTarget(triggerOrOpts) {
  let target = null;
  let opts = {};
  if (triggerOrOpts && (triggerOrOpts instanceof Element || triggerOrOpts.nodeType === 1)) {
    target = triggerOrOpts;
  } else if (triggerOrOpts && typeof triggerOrOpts === 'object') {
    opts = triggerOrOpts;
    target = opts.submitter || opts.trigger || null;
  }
  if (!target) return { el: null, opts };
  if (target.tagName === 'FORM') {
    target = opts.submitter || target.querySelector('button[type="submit"]:not([disabled]), input[type="submit"]:not([disabled]), button.primary');
  }
  return { el: target instanceof Element ? target : null, opts };
}

function busyKeyFor(el) {
  if (!el) return '';
  if (el.dataset.jobAct && el.dataset.id) return `job:${el.dataset.jobAct}:${el.dataset.id}`;
  if (el.dataset.detail) return `job:detail:${el.dataset.detail}`;
  if (el.dataset.tAct && el.dataset.id) return `torrent:${el.dataset.tAct}:${el.dataset.id}`;
  if (el.dataset.tFiles) return `torrent:files:${el.dataset.tFiles}`;
  if (el.dataset.vpnUse) return `vpn:use:${el.dataset.vpnUse}`;
  if (el.dataset.vpnDelete) return `vpn:del:${el.dataset.vpnDelete}`;
  if (el.dataset.pluginEnabled && el.dataset.pluginName) return `plugin:toggle:${el.dataset.pluginName}`;
  if (el.dataset.pluginDomains) return `plugin:domains:${el.dataset.pluginDomains}`;
  if (el.dataset.pluginInspect) return `plugin:inspect:${el.dataset.pluginInspect}`;
  if (el.dataset.pluginDel) return `plugin:del:${el.dataset.pluginDel}`;
  if (el.id) return `id:${el.id}`;
  return '';
}

function applyBusyAttrs(el, busyText = '') {
  if (!el) return;
  el.setAttribute('aria-busy', 'true');
  el.dataset.busy = '1';
  el.classList.add('is-busy');
  if ('disabled' in el) el.disabled = true;
  if (busyText && !el.classList.contains('icon-btn')) {
    if (!el.dataset.origLabel) el.dataset.origLabel = el.textContent;
    if (!el.style.minWidth && el.offsetWidth) el.style.minWidth = el.offsetWidth + 'px';
    el.textContent = busyText;
  }
}

function clearBusyAttrs(el, prevDisabled = false) {
  if (!el) return;
  el.removeAttribute('aria-busy');
  delete el.dataset.busy;
  el.classList.remove('is-busy');
  if ('disabled' in el) el.disabled = !!prevDisabled;
  if (el.dataset.origLabel !== undefined) {
    el.textContent = el.dataset.origLabel;
    delete el.dataset.origLabel;
    el.style.minWidth = '';
  }
}

function syncBusyState(root = document) {
  if (!busyControls.size || !root) return;
  for (const [key, entry] of busyControls) {
    if (key.startsWith('job:') && root !== document) {
      const parts = key.split(':');
      const sel = parts[1] === 'detail'
        ? `[data-detail="${CSS.escape(parts[2])}"]`
        : `[data-job-act="${CSS.escape(parts[1])}"][data-id="${CSS.escape(parts[2])}"]`;
      const hit = root.querySelector(sel);
      if (hit) applyBusyAttrs(hit, entry.busyText);
    } else if (key.startsWith('torrent:') && root !== document) {
      const parts = key.split(':');
      const sel = parts[1] === 'files'
        ? `[data-t-files="${CSS.escape(parts[2])}"]`
        : `[data-t-act="${CSS.escape(parts[1])}"][data-id="${CSS.escape(parts[2])}"]`;
      const hit = root.querySelector(sel);
      if (hit) applyBusyAttrs(hit, entry.busyText);
    } else if (key.startsWith('vpn:')) {
      const parts = key.split(':');
      const attr = parts[1] === 'use' ? 'data-vpn-use' : 'data-vpn-delete';
      const hit = root.querySelector(`[${attr}="${CSS.escape(parts[2])}"]`);
      if (hit) applyBusyAttrs(hit, entry.busyText);
    } else if (key.startsWith('plugin:')) {
      const parts = key.split(':');
      const sel = parts[1] === 'toggle'
        ? `[data-plugin-name="${CSS.escape(parts[2])}"][data-plugin-enabled]`
        : parts[1] === 'domains'
          ? `[data-plugin-domains="${CSS.escape(parts[2])}"]`
          : parts[1] === 'inspect'
            ? `[data-plugin-inspect="${CSS.escape(parts[2])}"]`
            : `[data-plugin-del="${CSS.escape(parts[2])}"]`;
      const hit = root.querySelector(sel);
      if (hit) applyBusyAttrs(hit, entry.busyText);
    }
  }
}

async function withBusy(triggerOrOpts, fn) {
  const { el, opts } = resolveBusyTarget(triggerOrOpts);
  if (!el) return await fn();
  if (el.dataset.busy === '1') return null;
  const key = opts.key || busyKeyFor(el);
  if (key && busyControls.has(key)) return null;
  const prevDisabled = !!el.disabled;
  const busyText = opts.busyText || '';
  if (key) busyControls.set(key, { busyText, prevDisabled });
  applyBusyAttrs(el, busyText);
  try {
    return await fn(el);
  } finally {
    if (key) busyControls.delete(key);
    clearBusyAttrs(el, prevDisabled);
    if (key && !el.isConnected) syncBusyState(document);
  }
}

async function action(fn, triggerOrOpts = null) {
  return await withBusy(triggerOrOpts, async () => {
    try {
      return await fn();
    } catch (err) {
      if (!err?.aborted) toast(err.message || 'Operation failed', 'error');
      return null;
    }
  });
}

window.withBusy = withBusy;
window.syncBusyState = syncBusyState;

/* Reusable Custom UI Folder Autocomplete Dropdown */
function attachFolderCombo(inputEl, menuEl, options = {}) {
  if (!inputEl || !menuEl || inputEl.dataset.comboBound) return;
  inputEl.dataset.comboBound = '1';
  let timer = null;
  let reqSeq = 0;
  let activeIdx = -1;
  let items = [];

  function hideMenu() {
    menuEl.hidden = true;
    activeIdx = -1;
  }

  function renderMenu(paths, query) {
    items = paths || [];
    activeIdx = -1;
    if (!items.length) {
      const targetLabel = query.trim() || 'Auto platform folder';
      menuEl.innerHTML = `<div class="folder-menu-empty">${E(query.trim() ? `New folder will be created: ${targetLabel}` : 'Type a folder name or leave blank for auto folder')}</div>`;
      menuEl.hidden = false;
      return;
    }
    const q = query.trim();
    menuEl.innerHTML = items.map((p, idx) => {
      const matchLen = q && p.toLowerCase().startsWith(q.toLowerCase()) ? q.length : 0;
      const label = matchLen ? `<strong>${E(p.slice(0, matchLen))}</strong>${E(p.slice(matchLen))}` : E(p);
      return `<button type="button" class="folder-opt" data-folder-idx="${idx}">${svgIcon('folder', 14)}<span>${label}</span></button>`;
    }).join('');
    menuEl.hidden = false;
  }

  async function queryFolders() {
    const val = inputEl.value || '';
    const drv = options.getDrive ? String(options.getDrive() || '') : '';
    const dq = drv && drv !== 'primary' ? `&drive=${encodeURIComponent(drv)}` : '';
    const seq = ++reqSeq;
    try {
      const res = await api(`folder-suggestions?prefix=${encodeURIComponent(val)}${dq}`);
      if (seq === reqSeq && document.activeElement === inputEl) renderMenu(res.paths || [], val);
    } catch {
      if (seq === reqSeq) hideMenu();
    }
  }

  inputEl.addEventListener('focus', () => queryFolders());
  inputEl.addEventListener('input', () => {
    if (options.onInput) options.onInput(inputEl.value);
    clearTimeout(timer);
    timer = setTimeout(queryFolders, 150);
  });
  inputEl.addEventListener('keydown', e => {
    if (menuEl.hidden || !items.length) return;
    const btns = $$('.folder-opt', menuEl);
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      activeIdx = (activeIdx + 1) % btns.length;
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      activeIdx = (activeIdx - 1 + btns.length) % btns.length;
    } else if (e.key === 'Enter' && activeIdx >= 0) {
      e.preventDefault();
      inputEl.value = items[activeIdx];
      inputEl.dispatchEvent(new Event('change', { bubbles: true }));
      hideMenu();
      return;
    } else if (e.key === 'Escape') {
      hideMenu();
      return;
    } else return;
    btns.forEach((b, i) => b.classList.toggle('active', i === activeIdx));
  });
  menuEl.addEventListener('mousedown', e => {
    const btn = e.target.closest('[data-folder-idx]');
    if (!btn) return;
    e.preventDefault();
    const chosen = items[Number(btn.dataset.folderIdx)];
    if (chosen !== undefined) {
      inputEl.value = chosen;
      inputEl.dispatchEvent(new Event('input', { bubbles: true }));
      inputEl.dispatchEvent(new Event('change', { bubbles: true }));
    }
    hideMenu();
  });
  inputEl.addEventListener('blur', () => setTimeout(hideMenu, 140));
}

function showPage(page, opts = {}) {
  currentPage = page;
  $$('[data-page]').forEach(b => b.classList.toggle('selected', b.dataset.page === page));
  $$('.workspace > .page').forEach(p => { p.hidden = p.id !== page + 'Page'; });
  if (page === 'files' && !opts.skipLoad) loadFiles();
  if (page === 'speed') renderSpeed();
  if (page === 'tools') renderTools();
  if (page === 'settings') showSettingsTab(settingsTab);
}

function showSettingsTab(tab) {
  settingsTab = tab;
  $$('[data-settings-tab]').forEach(b => b.classList.toggle('selected', b.dataset.settingsTab === tab));
  const activeTabBtn = $$('[data-settings-tab]').find(b => b.classList.contains('selected'));
  if (activeTabBtn && typeof activeTabBtn.scrollIntoView === 'function') {
    try { activeTabBtn.scrollIntoView({ behavior: 'auto', block: 'nearest', inline: 'center' }); } catch {}
  }
  $$('[data-settings-panel]').forEach(p => { p.hidden = p.dataset.settingsPanel !== tab; });
  if (tab === 'general') loadTimezones();
  if (tab === 'platforms') renderPlatform();
  if (tab === 'engines' && typeof loadEnginesView === 'function') loadEnginesView();
  if (tab === 'storage') { renderStoragePanel(); loadDrivesData(); }
  if (tab === 'cleaner' && typeof renderCleaner === 'function') renderCleaner();
  if (tab === 'backup' && typeof loadCloud === 'function') loadCloud();
  if (tab === 'usage' && typeof loadUsage === 'function') loadUsage();
  if (tab === 'system' && typeof renderSystemTab === 'function') renderSystemTab();
  if (tab === 'vpn' && typeof loadVpnView === 'function') loadVpnView();
  if (tab === 'activity' && typeof loadActivity === 'function') loadActivity(true);
  if (tab === 'about') renderAbout();
  if (tab === 'account') $('#accountSessionDays').textContent = state.session_days || 35;
}

$$('[data-page]').forEach(btn => btn.onclick = () => showPage(btn.dataset.page));
$$('[data-settings-tab]').forEach(btn => btn.onclick = () => showSettingsTab(btn.dataset.settingsTab));
$$('[data-open]').forEach(btn => btn.onclick = () => openDialog(btn.dataset.open));

function updateAuthScreen() {
  const showAuth = !state.authenticated;
  $('#auth').hidden = !showAuth;
  $('#shell').inert = showAuth || (!initialStateReady && !initialLoadFailed);
  if (showAuth && $('#connectionBanner')) $('#connectionBanner').hidden = true;
  if (showAuth) {
    $('#authHeading').textContent = state.setup ? 'Create Administrator Account' : 'Sign in to ZDL';
    $('#authIntro').textContent = state.setup ? 'Set up initial administrator access using your host setup key.' : 'Self-hosted downloader and media workspace';
    $('#setupKeyField').hidden = !state.setup;
    $('#authSetupKey').required = !!state.setup;
    $('#authPasswordHint').hidden = !state.setup;
    $('#authPassword').autocomplete = state.setup ? 'new-password' : 'current-password';
    $('#authSubmit').textContent = state.setup ? 'Create Account' : 'Sign In';
  }
}

$('#toggleAuthPass').onclick = () => {
  const inp = $('#authPassword');
  inp.type = inp.type === 'password' ? 'text' : 'password';
};

$('#authForm').onsubmit = ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  const trigger = ev.submitter || $('#authSubmit');
  return withBusy({ trigger, busyText: state.setup ? 'Creating…' : 'Signing in…' }, async () => {
    const fd = new FormData(form);
    const endpoint = state.setup ? 'setup' : 'login';
    const payload = { username: String(fd.get('username') || '').trim(), password: String(fd.get('password') || '') };
    if (state.setup) payload.setup_key = String(fd.get('setup_key') || '').trim();
    const errEl = $('#authError');
    errEl.hidden = true;
    try {
      const res = await api(endpoint, payload);
      state.csrf = res.csrf || '';
      state.authenticated = true;
      state.setup = false;
      initialStateReady = false;
      initialLoadFailed = false;
      initRetryAttempt = 0;
      form.reset();
      updateAuthScreen();
      await refresh({ force: true });
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    }
  });
};

async function logout(trigger = null) {
  await action(async () => {
    await api('logout', {});
    state.authenticated = false;
    initialStateReady = false;
    initialLoadFailed = false;
    initRetryAttempt = 0;
    clearTimeout(retryInitTimer);
    retryInitTimer = null;
    setConnectionStatus(true);
    updateAuthScreen();
  }, { trigger, busyText: 'Signing out…' });
}

$('#logoutBtn').onclick = e => logout(e.currentTarget);
$('#mobileLogoutBtn').onclick = e => logout(e.currentTarget);
$('#accountLogoutBtn').onclick = e => logout(e.currentTarget);
$('#themeBtn').onclick = () => applyTheme(!darkMode);
$('#mobileThemeBtn').onclick = () => applyTheme(!darkMode);
$$('[data-theme]').forEach(b => b.onclick = () => applyTheme(!darkMode));

function toggleHoldQueue(trigger = null) {
  return action(async () => {
    const next = !state.settings?.hold;
    const res = await api('hold', { hold: next });
    state.settings = { ...(state.settings || {}), hold: res.hold ?? next };
    toast(state.settings.hold ? 'Queue held. New items stay paused.' : 'Queue resumed.', 'info');
    renderOverview();
    refreshLater(120);
  }, trigger);
}

$('#holdToggle').onclick = e => toggleHoldQueue(e.currentTarget);

function setConnectionStatus(ok, detail = '') {
  const badge = $('#connection');
  if (badge) {
    badge.classList.toggle('offline', !ok);
    badge.textContent = ok ? 'Connected' : 'Reconnecting…';
    badge.title = ok ? '' : (detail || 'Server did not respond');
  }
  const banner = $('#connectionBanner');
  if (banner) {
    banner.hidden = ok || !state.authenticated;
    if (!ok && state.authenticated && $('#connectionBannerText')) {
      $('#connectionBannerText').textContent = detail
        ? `Server unavailable (${detail}). Controls remain usable while reconnecting…`
        : 'Server unavailable. Controls remain usable while reconnecting…';
    }
  }
}

$('#retryConnectionBtn')?.addEventListener('click', ev => {
  clearTimeout(retryInitTimer);
  retryInitTimer = null;
  initRetryAttempt = 0;
  return withBusy({ trigger: ev.currentTarget, busyText: 'Retrying…' }, () => refresh({ force: true }));
});
$('#bannerLogoutBtn')?.addEventListener('click', ev => logout(ev.currentTarget));

function driveParam(driveId = currentDrive) {
  return driveId && driveId !== 'primary' ? `&drive=${encodeURIComponent(driveId)}` : '';
}

function driveLabelById(id) {
  const list = state.drives?.drives || [];
  const hit = list.find(d => d.id === id);
  return hit ? hit.label : (id === 'primary' || !id ? 'External Storage' : id);
}

function populateDriveSelect(el, wrap, includeAuto = true) {
  if (!el || !wrap) return;
  const list = state.drives?.drives || [];
  if (list.length <= 1) {
    wrap.hidden = true;
    return;
  }
  const prev = el.value;
  const opts = [];
  if (includeAuto) {
    const defLabel = driveLabelById(state.drives?.default_drive || list[0]?.id);
    opts.push(`<option value="">Auto (${E(defLabel)} + Overflow)</option>`);
  }
  for (const d of list) {
    const tag = d.writable ? `${bytes(d.free)} free` : d.full ? 'Full' : d.ready ? 'Disabled' : 'Offline';
    opts.push(`<option value="${E(d.id)}" ${d.id === prev ? 'selected' : ''}>${E(d.label)} (${E(tag)})</option>`);
  }
  const html = opts.join('');
  if (el.dataset.lastOpts !== html) {
    el.innerHTML = html;
    el.dataset.lastOpts = html;
    if (prev && [...el.options].some(o => o.value === prev)) el.value = prev;
  }
  wrap.hidden = false;
}

function populateDriveSelects() {
  populateDriveSelect($('#dlDrive'), $('#dlDriveWrap'), true);
  populateDriveSelect($('#torrentDrive'), $('#torrentDriveWrap'), true);
  populateDriveSelect($('#organizeDrive'), $('#organizeDriveWrap'), false);
}

function renderFileDriveBar() {
  const bar = $('#fileDriveBar');
  if (!bar) return;
  const list = state.drives?.drives || [];
  if (list.length <= 1) {
    bar.hidden = true;
    if (list[0] && currentDrive !== list[0].id) currentDrive = list[0].id;
    return;
  }
  if (!list.some(d => d.id === currentDrive)) currentDrive = list[0].id;
  bar.hidden = false;
  bar.innerHTML = list.map(d => `
    <button type="button" class="pill ${d.id === currentDrive ? 'selected' : ''}" data-file-drive="${E(d.id)}">
      <span>${E(d.label)}</span>
      <small class="muted">${d.ready ? bytes(d.free) : 'Offline'}</small>
    </button>
  `).join('');
}

function renderOverview() {
  const s = state.storage || {};
  const banner = $('#storageBanner');
  if (!s.ready) {
    banner.hidden = false;
    banner.className = 'banner error';
    banner.textContent = s.reason || 'External Storage is not ready.';
  } else if (s.failover_active && s.failover_notice) {
    banner.hidden = false;
    banner.className = 'banner warn';
    banner.textContent = s.failover_notice;
  } else {
    banner.hidden = true;
  }

  const held = !!state.settings?.hold;
  $('#holdBanner').hidden = !held;
  $('#holdStatus').textContent = held ? 'Held' : 'Active';
  $('#holdToggle').textContent = held ? 'Resume Queue' : 'Pause Queue';

  const resNotice = state.queue_resource_notice || '';
  $('#queueResourceBanner').hidden = !resNotice;
  $('#queueResourceBanner').textContent = resNotice;

  $('#appVersion').textContent = 'v' + (state.version || '3.4.1');
  const sideVpn = $('#sideVpnBadge');
  if (sideVpn) {
    const v = state.vpn || {};
    sideVpn.hidden = !v.configured;
    if (v.configured) {
      sideVpn.classList.toggle('is-on', v.status === 'connected');
      sideVpn.classList.toggle('is-err', v.status === 'error');
      const label = v.status === 'connected'
        ? `VPN · ${v.location || v.profile_name || 'Connected'}`
        : v.status === 'connecting'
          ? 'VPN · Connecting…'
          : `VPN · Off (${v.profile_name || 'Ready'})`;
      sideVpn.innerHTML = `<span class="side-vpn-dot" aria-hidden="true"></span><span>${E(label)}</span>`;
    }
  }

  const jobs = state.jobs || [];
  const running = jobs.filter(j => j.status === 'running');
  const waiting = jobs.filter(j => ['queued', 'retry', 'blocked'].includes(j.status));
  const doneBytes = jobs.reduce((acc, j) => acc + (Number(j.bytes) || 0), 0);
  const usedPct = s.total ? Math.min(100, Math.round(((s.total - (s.free || 0)) / s.total) * 100)) : 0;
  const driveCount = state.drives?.drives?.length || 1;
  const storageHeading = driveCount > 1 ? `Storage (${s.aggregate?.writable_count ?? driveCount}/${driveCount} drives)` : 'External Storage';

  $('#stats').innerHTML = `
    <div class="stat-card"><span>Downloading Now</span><strong>${running.length}</strong></div>
    <div class="stat-card"><span>Waiting / Retry</span><strong>${waiting.length}</strong></div>
    <div class="stat-card"><span>Active Queue Session</span><strong>${bytes(doneBytes)}</strong></div>
    <div class="stat-card storage-stat ${s.ready ? '' : 'is-down'}">
      <span>${E(storageHeading)}</span>
      <strong>${s.ready ? `${bytes(s.free)} free` : 'Unavailable'}</strong>
      ${s.total ? `<div class="disk-track"><i style="width:${usedPct}%"></i></div>` : ''}
    </div>
  `;

  populateDriveSelects();
  renderFileDriveBar();

  const agg = $('#aggregateSpeed');
  if (agg) {
    const activeTorrents = (state.torrents || []).filter(t => t.status === 4);
    const sumSpeed = running.reduce((a, j) => a + (Number(j.speed) || 0), 0)
      + activeTorrents.reduce((a, t) => a + (Number(t.rateDownload) || 0), 0);
    agg.textContent = `↓ ${rate(sumSpeed)}`;
    agg.hidden = false;
  }

  const speedHoldBtn = $('#speedHoldBtn');
  if (speedHoldBtn) {
    speedHoldBtn.hidden = held;
    speedHoldBtn.textContent = 'Hold Queue';
  }
}

/* Queue rendering with keyed DOM reconciliation */
function laneJobs() {
  return (state.jobs || []).filter(j => (j.queue_lane || 'base') === queueLane);
}

function matchesFilter(job, name) {
  if (name === 'all') return true;
  if (name === 'active') return job.status === 'running';
  if (name === 'waiting') return (job.status === 'queued' || job.status === 'blocked') && !job.attempts;
  if (name === 'retrying') return job.status === 'retry' || ((job.status === 'queued' || job.status === 'blocked') && job.attempts > 0);
  if (name === 'paused') return job.status === 'paused';
  if (name === 'error') return job.status === 'error';
  if (name === 'done') return job.status === 'done' || job.status === 'cancelled';
  return true;
}

function progressSummary(job) {
  if (job.status !== 'running') return '';
  if (job.progress_unknown) {
    const parts = [];
    if (job.items > 0) parts.push(`${job.items} item${job.items === 1 ? '' : 's'} saved`);
    if (job.bytes > 0) parts.push(bytes(job.bytes));
    if (job.speed > 0) parts.push(rate(job.speed));
    return parts.length ? parts.join(' · ') : (job.detail || 'Downloading…');
  }
  if (['finishing', 'merging'].includes(job.transfer_state)) return 'Merging / finishing · ETA —';
  if (job.transfer_state === 'waiting') return 'Waiting for data · ETA —';
  return `${rate(job.speed)} · ETA ${eta(job.eta)} · current file`;
}

function jobStatusBadge(job) {
  const map = {
    running: ['ok', 'Running'],
    queued: ['accent', 'Queued'],
    retry: ['warn', 'Retrying'],
    blocked: ['warn', 'Blocked'],
    paused: ['', 'Paused'],
    error: ['err', 'Attention'],
    done: ['ok', 'Done'],
    cancelled: ['', 'Cancelled'],
  };
  const [cls, text] = map[job.status] || ['', job.status];
  return `<span class="badge ${cls}">${E(text)}</span>`;
}

function renderJobRow(el, job, fastOnly = false) {
  el.dataset.progressJob = job.id;
  el.className = 'job-row';
  let domain = '?';
  try { domain = new URL(job.url).hostname.replace(/^www\./, '')[0]?.toUpperCase() || '?'; } catch {}

  let iconBox = el.querySelector('.source-icon');
  if (!iconBox) {
    iconBox = document.createElement('div');
    iconBox.className = 'source-icon';
    const img = document.createElement('img');
    img.className = 'queue-favicon';
    img.alt = '';
    img.decoding = 'async';
    img.onload = () => iconBox.classList.add('favicon-loaded');
    img.onerror = () => iconBox.classList.remove('favicon-loaded');
    img.src = '/api/favicon?id=' + encodeURIComponent(job.id);
    const fb = document.createElement('span');
    fb.className = 'source-fallback';
    fb.textContent = domain;
    iconBox.append(img, fb);
  } else {
    iconBox.querySelector('.source-fallback').textContent = domain;
  }

  let chk = el.querySelector('[data-select-job]');
  if (!chk) {
    chk = document.createElement('input');
    chk.type = 'checkbox';
    chk.dataset.selectJob = job.id;
  }
  chk.checked = selectedJobs.has(job.id);

  const showBar = job.status === 'running';
  const indet = !!job.progress_unknown;
  const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));

  let main = el.querySelector('.job-main');
  if (!main) {
    main = document.createElement('div');
    main.className = 'job-main';
  }

  const canFastPatch = fastOnly && el.children.length === 4 && el.dataset.renderedStatus === job.status;
  if (canFastPatch) {
    const titleEl = main.querySelector('.job-title');
    if (titleEl && titleEl.textContent !== (job.name || job.url)) {
      titleEl.textContent = job.name || job.url;
      titleEl.title = job.name || job.url;
    }
    const barEl = main.querySelector('.progress-bar');
    if (showBar && barEl) {
      barEl.className = `progress-bar ${indet ? 'indeterminate' : ''}`;
      const span = barEl.firstElementChild;
      if (span) span.style.width = `${indet ? 38 : pct}%`;
    }
    const speedEl = main.querySelector('.job-speed');
    if (speedEl) {
      speedEl.hidden = !showBar;
      if (showBar) speedEl.textContent = progressSummary(job);
    }
    return;
  }

  const dest = [job.folder, job.subdir].filter(Boolean).join('/') || 'Auto';
  const detailText = job.detail || (job.status === 'done' ? 'Completed' : '');
  const jDrive = job.resolved_drive || job.drive || '';
  const showDriveTag = (state.drives?.drives?.length || 1) > 1 && jDrive;
  main.innerHTML = `
    <div class="job-title-line">
      ${jobStatusBadge(job)}
      ${showDriveTag ? `<span class="badge">${E(driveLabelById(jDrive))}</span>` : ''}
      <span class="job-title" title="${E(job.name || job.url)}">${E(job.name || job.url)}</span>
    </div>
    <div class="job-meta">
      <span>Folder: ${E(dest)}</span>
      <span>${E(job.quality || 'best')} · ${E(job.container || 'auto')}</span>
      ${detailText ? `<span>${E(detailText)}</span>` : ''}
    </div>
    ${showBar ? `<div class="progress-bar ${indet ? 'indeterminate' : ''}"><span style="width:${indet ? 38 : pct}%"></span></div>` : ''}
    <div class="job-speed" ${showBar ? '' : 'hidden'}>${E(progressSummary(job))}</div>
  `;

  let ctrls = el.querySelector('.job-controls');
  if (!ctrls) {
    ctrls = document.createElement('div');
    ctrls.className = 'job-controls';
  }
  const canPause = ['running', 'queued', 'retry', 'blocked'].includes(job.status);
  const canResume = job.status === 'paused';
  const canRetry = ['error', 'retry', 'cancelled'].includes(job.status);
  const canBrowser = canRetry && ['video', 'threads'].includes(job.kind) && !job.profile_mode;
  ctrls.innerHTML = `
    ${canPause ? `<button type="button" class="icon-btn act-warn" data-job-act="pause" data-id="${E(job.id)}" title="Pause" aria-label="Pause">${svgIcon('pause', 15)}</button>` : ''}
    ${canResume ? `<button type="button" class="icon-btn act-ok" data-job-act="resume" data-id="${E(job.id)}" title="Resume" aria-label="Resume">${svgIcon('play', 15)}</button>` : ''}
    ${canRetry ? `<button type="button" class="icon-btn act-primary" data-job-act="retry" data-id="${E(job.id)}" title="Retry" aria-label="Retry">${svgIcon('refresh', 15)}</button>` : ''}
    ${canBrowser ? `<button type="button" class="icon-btn act-info" data-job-act="browser" data-id="${E(job.id)}" title="Retry with Browser" aria-label="Retry with Browser">${svgIcon('globe', 15)}</button>` : ''}
    <button type="button" class="icon-btn act-neutral" data-detail="${E(job.id)}" title="Details" aria-label="Details">${svgIcon('info', 15)}</button>
    <button type="button" class="icon-btn danger-outline" data-job-act="remove" data-id="${E(job.id)}" title="Remove" aria-label="Remove">${svgIcon('trash', 15)}</button>
  `;
  syncBusyState(ctrls);
  el.dataset.renderedStatus = job.status;

  if (el.children.length !== 4) {
    el.replaceChildren(chk, iconBox, main, ctrls);
  }
}

function updateToolbarVisibility(scoped) {
  const counts = { all: scoped.length, active: 0, waiting: 0, retrying: 0, paused: 0, error: 0, done: 0 };
  for (const j of scoped) {
    const s = j.status;
    if (s === 'running') counts.active++;
    else if ((s === 'queued' || s === 'blocked') && !j.attempts) counts.waiting++;
    else if (s === 'retry' || ((s === 'queued' || s === 'blocked') && j.attempts > 0)) counts.retrying++;
    else if (s === 'paused') counts.paused++;
    else if (s === 'error') counts.error++;
    else if (s === 'done' || s === 'cancelled') counts.done++;
  }
  for (const n of Object.keys(counts)) {
    const el = $('#count-' + n);
    if (el) el.textContent = counts[n];
  }
  $('#pauseAll').hidden = !['all', 'active'].includes(filter);
  $('#pauseWaiting').hidden = filter !== 'waiting';
  $('#clearWaiting').hidden = filter !== 'waiting';
  $('#pauseRetrying').hidden = filter !== 'retrying';
  $('#startAll').hidden = filter !== 'paused';
  $('#retryAll').hidden = filter !== 'error';
  $('#clearTab').hidden = !['retrying', 'paused', 'error', 'done'].includes(filter);
  $('#clearHistory').hidden = filter !== 'done';
}

function renderJobs(fastOnly = false) {
  const scoped = laneJobs();
  updateToolbarVisibility(scoped);
  const term = ($('#searchJobs').value || '').trim().toLowerCase();
  const visibleIds = new Set(scoped.map(j => j.id));
  for (const id of [...selectedJobs]) {
    if (!visibleIds.has(id)) selectedJobs.delete(id);
  }
  const filtered = scoped.filter(j => {
    if (!matchesFilter(j, filter)) return false;
    if (!term) return true;
    return [j.name, j.url, j.folder, j.subdir, j.detail].some(v => String(v || '').toLowerCase().includes(term));
  });

  if (fastOnly) {
    filtered.forEach(job => {
      const row = $(`#jobs [data-progress-job="${CSS.escape(job.id)}"]`);
      if (row) renderJobRow(row, job, true);
    });
    return;
  }

  const totalPages = Math.max(1, Math.ceil(filtered.length / queuePageSize));
  if (queuePage > totalPages) queuePage = totalPages;
  const pageItems = filtered.slice((queuePage - 1) * queuePageSize, queuePage * queuePageSize);

  const container = $('#jobs');
  const existing = new Map($$('[data-progress-job]', container).map(el => [el.dataset.progressJob, el]));
  if (!pageItems.length) {
    container.innerHTML = '<div class="sub-card muted">No queue entries match this filter.</div>';
  } else {
    const emptyNode = container.querySelector('.sub-card');
    if (emptyNode) emptyNode.remove();
    const desired = [];
    for (const job of pageItems) {
      let row = existing.get(job.id);
      if (!row) row = document.createElement('div');
      renderJobRow(row, job, false);
      desired.push(row);
    }
    for (const [id, node] of existing) {
      if (!pageItems.some(j => j.id === id)) node.remove();
    }
    desired.forEach((node, idx) => {
      if (container.children[idx] !== node) container.insertBefore(node, container.children[idx] || null);
    });
  }

  const selBar = $('#queueSelectBar');
  selBar.hidden = filtered.length === 0;
  $('#selectQueuePage').checked = pageItems.length > 0 && pageItems.every(j => selectedJobs.has(j.id));
  $('#queueSelectionCount').textContent = `${selectedJobs.size} selected`;
  $('#selectedQueueActions').hidden = selectedJobs.size < 2;

  const pager = $('#queuePager');
  pager.hidden = totalPages <= 1;
  $('#queuePageInfo').textContent = `Page ${queuePage} of ${totalPages} (${filtered.length} total)`;
  $('#queuePrev').disabled = queuePage <= 1;
  $('#queueNext').disabled = queuePage >= totalPages;

  if (typeof renderQueuePolicies === 'function') renderQueuePolicies();
}

$('#searchJobs').addEventListener('input', () => {
  queuePage = 1;
  selectedJobs.clear();
  clearTimeout(jobsSearchTimer);
  jobsSearchTimer = setTimeout(() => { jobsSearchTimer = null; renderJobs(); }, 120);
});
$('#queuePageSize').onchange = e => { clearTimeout(jobsSearchTimer); jobsSearchTimer = null; queuePageSize = Number(e.target.value) || 20; queuePage = 1; renderJobs(); };
$('#queuePrev').onclick = () => { if (queuePage > 1) { clearTimeout(jobsSearchTimer); jobsSearchTimer = null; queuePage--; renderJobs(); } };
$('#queueNext').onclick = () => { clearTimeout(jobsSearchTimer); jobsSearchTimer = null; queuePage++; renderJobs(); };

$$('[data-queue-lane]').forEach(b => b.onclick = () => {
  clearTimeout(jobsSearchTimer);
  jobsSearchTimer = null;
  queueLane = b.dataset.queueLane;
  queuePage = 1;
  selectedJobs.clear();
  $$('[data-queue-lane]').forEach(x => x.classList.toggle('selected', x === b));
  renderJobs();
});

$$('[data-filter]').forEach(b => b.onclick = () => {
  clearTimeout(jobsSearchTimer);
  jobsSearchTimer = null;
  filter = b.dataset.filter;
  queuePage = 1;
  selectedJobs.clear();
  $$('[data-filter]').forEach(x => x.classList.toggle('selected', x === b));
  renderJobs();
});

$('#selectQueuePage').onchange = e => {
  const checked = e.target.checked;
  const rows = $$('#jobs [data-select-job]');
  rows.forEach(box => {
    box.checked = checked;
    if (checked) selectedJobs.add(box.dataset.selectJob);
    else selectedJobs.delete(box.dataset.selectJob);
  });
  $('#queueSelectionCount').textContent = `${selectedJobs.size} selected`;
  $('#selectedQueueActions').hidden = selectedJobs.size < 2;
};

$('#jobs').addEventListener('change', e => {
  const box = e.target.closest('[data-select-job]');
  if (!box) return;
  if (box.checked) selectedJobs.add(box.dataset.selectJob);
  else selectedJobs.delete(box.dataset.selectJob);
  const pageBoxes = $$('#jobs [data-select-job]');
  $('#selectQueuePage').checked = pageBoxes.length > 0 && pageBoxes.every(b => b.checked);
  $('#queueSelectionCount').textContent = `${selectedJobs.size} selected`;
  $('#selectedQueueActions').hidden = selectedJobs.size < 2;
});

function applyLocalJobMutation(ids, act) {
  const idSet = new Set(ids);
  if (act === 'remove') {
    state.jobs = (state.jobs || []).filter(j => !idSet.has(j.id));
    for (const id of idSet) selectedJobs.delete(id);
    return;
  }
  const held = !!state.settings?.hold;
  for (const j of state.jobs || []) {
    if (!idSet.has(j.id)) continue;
    if (act === 'pause') j.status = 'paused';
    else if (['resume', 'start', 'retry', 'browser'].includes(act)) {
      j.status = held ? 'paused' : 'queued';
      if (act === 'retry' || act === 'browser') j.attempts = 0;
    }
  }
}

$('#jobs').addEventListener('click', e => {
  const actBtn = e.target.closest('[data-job-act]');
  if (actBtn) {
    const id = actBtn.dataset.id, act = actBtn.dataset.jobAct;
    action(async () => {
      if (act === 'remove' && !await uiMessage('Remove this item from queue? Downloaded files remain safe.', { title: 'Remove queue item', accept: 'Remove', danger: true })) return;
      await api('job/action', { id, action: act });
      applyLocalJobMutation([id], act);
      toast(`Queue item updated (${act}).`, 'success');
      renderJobs(false);
      renderOverview();
      refreshLater(140);
    }, actBtn);
    return;
  }
  const detailBtn = e.target.closest('[data-detail]');
  if (detailBtn) showDetail(detailBtn.dataset.detail, detailBtn);
});

$$('[data-queue-bulk]').forEach(btn => btn.onclick = () => action(async () => {
  const act = btn.dataset.queueBulk;
  const ids = [...selectedJobs];
  if (ids.length < 2) return;
  if (act === 'remove' && !await uiMessage(`Remove ${ids.length} selected queue entries? Downloaded and partial files remain untouched.`, { title: 'Remove selected items', accept: 'Remove', danger: true })) return;
  const res = await api('jobs/selected', { action: act, ids, confirm: act === 'remove' });
  applyLocalJobMutation(ids, act);
  if (res.held && act === 'start') {
    toast('Queue is held; items queued to resume once unheld.', 'warning');
  } else {
    toast(`${res.count} queue item(s) updated.`, 'success');
  }
  selectedJobs.clear();
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, btn));

$('#pauseAll').onclick = e => action(async () => {
  const r = await api('jobs/pause-all', { lane: queueLane });
  for (const j of state.jobs || []) {
    if ((j.queue_lane || 'base') === queueLane && ['running', 'queued', 'retry', 'blocked'].includes(j.status)) j.status = 'paused';
  }
  toast(`${r.count} active download(s) pausing.`, 'info');
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, e.currentTarget);

$('#startAll').onclick = e => action(async () => {
  const r = await api('jobs/start-all', { lane: queueLane });
  const held = !!state.settings?.hold;
  for (const j of state.jobs || []) {
    if ((j.queue_lane || 'base') === queueLane && j.status === 'paused' && !held) j.status = 'queued';
  }
  toast(`${r.count} download(s) queued to resume.`, 'success');
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, e.currentTarget);

$('#retryAll').onclick = e => action(async () => {
  const r = await api('jobs/retry-all', { lane: queueLane });
  const held = !!state.settings?.hold;
  for (const j of state.jobs || []) {
    if ((j.queue_lane || 'base') === queueLane && ['error', 'retry', 'cancelled'].includes(j.status)) j.status = held ? 'paused' : 'queued';
  }
  toast(`Queued ${r.retried} failed item(s) for retry.`, 'success');
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, e.currentTarget);

$('#clearHistory').onclick = e => action(async () => {
  if (!await uiMessage('Clear completed entries in this lane? Downloaded files stay.', { title: 'Clear finished history', accept: 'Clear', danger: true })) return;
  await api('history/clear', { lane: queueLane });
  state.jobs = (state.jobs || []).filter(j => !((j.queue_lane || 'base') === queueLane && (j.status === 'done' || j.status === 'cancelled')));
  toast('Finished entries cleared.', 'success');
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, e.currentTarget);

async function showDetail(jid, triggerBtn = null) {
  await action(async () => {
    $('#detailTitle').textContent = 'Download Details';
    $('#detailContent').innerHTML = '<div class="sub-card muted" style="display:flex;align-items:center;gap:8px"><span class="zdl-spin-inline" aria-hidden="true"></span>Loading details…</div>';
    openDialog('detailDialog');
    let job;
    try {
      job = await api('job?id=' + encodeURIComponent(jid));
    } catch (err) {
      closeDialog($('#detailDialog'));
      throw err;
    }
    $('#detailTitle').textContent = job.name || 'Download Details';
    const dest = [job.folder, job.subdir].filter(Boolean).join('/') || 'Root';
    const logText = job.last_error || job.detail || 'No diagnostic output recorded yet.';
    $('#detailContent').innerHTML = `
      <div class="tools-grid">
        <div class="about-kv"><span>Status</span><strong>${E(job.status)}</strong></div>
        <div class="about-kv"><span>Engine / Kind</span><strong>${E(job.engine || job.kind || 'auto')}</strong></div>
        <div class="about-kv copyable" data-copy-text="${E(dest)}" data-copy-label="Destination copied." title="Tap to copy destination"><span>Destination</span><strong>${E(dest)}</strong></div>
        <div class="about-kv"><span>Attempts</span><strong>${E(job.attempts)} · ${E(appDate(job.updated))}</strong></div>
      </div>
      <div class="about-kv copyable" data-copy-text="${E(job.url)}" data-copy-label="Source URL copied." title="Tap to copy URL">
        <div class="section-head"><span>Source URL</span><span class="muted">${svgIcon('copy', 13)}</span></div>
        <strong style="word-break:break-all">${E(job.url)}</strong>
      </div>
      <a class="diagnostic-log-link" href="/api/job/log?id=${encodeURIComponent(job.id)}" download="download-${E(job.id)}.log">Download diagnostic log</a>
      <pre class="log copyable" data-copy-text="${E(logText)}" data-copy-label="Diagnostic log copied." title="Tap to copy output">${E(logText)}</pre>
      <div class="dialog-footer">
        <button type="button" class="icon-btn act-neutral" data-copy-text="${E(logText)}" data-copy-label="Diagnostic log copied." title="Copy Log" aria-label="Copy Log">${svgIcon('copy', 14)}</button>
        <div class="spacer"></div>
        ${['error', 'retry', 'cancelled'].includes(job.status) ? `<button type="button" class="primary" id="detailRetryBtn">Retry Now</button>` : ''}
        <button type="button" data-dialog-cancel>Close</button>
      </div>
    `;
    $('#detailRetryBtn')?.addEventListener('click', ev => action(async () => {
      await api('job/action', { id: job.id, action: 'retry' });
      applyLocalJobMutation([job.id], 'retry');
      closeDialog($('#detailDialog'));
      toast('Queued for retry.', 'success');
      renderJobs(false);
      renderOverview();
      refreshLater(140);
    }, { trigger: ev.currentTarget, busyText: 'Retrying…' }));
  }, triggerBtn);
}

function cleanLinks(raw) {
  const matches = String(raw || '').match(/https?:\/\/[^\s"'<>]+/gi) || [];
  const unique = [];
  const seen = new Set();
  for (let m of matches) {
    m = m.replace(/[.,;!?)]+$/, '');
    try {
      const u = new URL(m);
      if (!seen.has(u.href)) { seen.add(u.href); unique.push(u.href); }
    } catch {}
  }
  return unique;
}

$('#downloadForm [name=urls]').addEventListener('input', e => {
  const links = cleanLinks(e.target.value);
  $('#linkCount').textContent = `${links.length} link${links.length === 1 ? '' : 's'}`;
});

$('#downloadForm').onsubmit = async ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  const fd = new FormData(form);
  const urls = cleanLinks(fd.get('urls'));
  if (!urls.length) { toast('Add at least one valid HTTP/HTTPS URL.', 'warning'); return; }
  await action(async () => {
    const rawFolder = String(fd.get('folder') || '').trim();
    const res = await api('jobs', {
      urls,
      drive: String(fd.get('drive') || ''),
      folder: rawFolder,
      folder_selected: typeof folderEdited !== 'undefined' && folderEdited && !rawFolder,
      quality: fd.get('quality'),
      container: fd.get('container'),
      cookie_profile: fd.get('cookie_profile'),
      filename: String(fd.get('filename') || '').trim(),
      playlist: !!fd.get('playlist'),
      subtitles: !!fd.get('subtitles'),
    });
    if (Array.isArray(res.jobs) && res.jobs.length) {
      const existingIds = new Set((state.jobs || []).map(j => j.id));
      for (const job of res.jobs) {
        if (!existingIds.has(job.id)) state.jobs.push(job);
      }
      renderJobs(false);
      renderOverview();
    }
    closeDialog($('#downloadDialog'));
    form.reset();
    $('#linkCount').textContent = '0 links';
    const destLabel = res.destination || String(fd.get('folder') || '').trim() || 'Auto folder';
    toast(`Queued ${res.ids.length} download(s) → ${destLabel}.`, 'success');
    refreshLater(120);
  }, { trigger: ev.submitter || $('#downloadSubmit'), busyText: 'Queuing…' });
};

/* Torrents */
function torrentStateLabel(status) {
  return { 0: 'Stopped', 1: 'Check wait', 2: 'Checking', 3: 'Queued', 4: 'Downloading', 5: 'Seed wait', 6: 'Seeding' }[status] || 'Active';
}

function renderTorrents() {
  const errEl = $('#torrentErrorBanner');
  errEl.hidden = !state.torrent_error;
  if (state.torrent_error) errEl.textContent = state.torrent_error;

  const list = $('#torrentList');
  const items = state.torrents || [];
  if (!items.length) {
    list.innerHTML = '<div class="sub-card muted">No active or recent torrents in Transmission.</div>';
    return;
  }
  const existing = new Map($$('[data-torrent-id]', list).map(el => [el.dataset.torrentId, el]));
  const empty = list.querySelector('.sub-card');
  if (empty) empty.remove();

  const ordered = [];
  for (const t of items) {
    let row = existing.get(t.hashString);
    if (!row) {
      row = document.createElement('div');
      row.className = 'torrent-job';
      row.dataset.torrentId = t.hashString;
    }
    const pct = Math.round((Number(t.percentDone) || 0) * 100);
    const active = [2, 4, 6].includes(t.status);
    row.innerHTML = `
      <div class="source-icon"><span class="source-fallback">BT</span></div>
      <div class="torrent-info">
        <div class="job-title-line">
          <span class="badge ${t.status === 4 ? 'ok' : t.error ? 'err' : ''}">${E(torrentStateLabel(t.status))}</span>
          <span class="job-title" title="${E(t.name)}">${E(t.name)}</span>
        </div>
        <div class="job-meta">
          <span>${pct}% of ${bytes(t.totalSize || 0)}</span>
          ${t.rateDownload ? `<span>↓ ${rate(t.rateDownload)}</span>` : ''}
          ${t.rateUpload ? `<span>↑ ${rate(t.rateUpload)}</span>` : ''}
          <span>Ratio ${(Number(t.uploadRatio) || 0).toFixed(2)}</span>
        </div>
        ${active || pct < 100 ? `<div class="progress-bar"><span style="width:${pct}%"></span></div>` : ''}
      </div>
      <div class="job-controls">
        ${t.status === 0
          ? `<button type="button" class="icon-btn act-ok" data-t-act="resume" data-id="${E(t.hashString)}" title="Start" aria-label="Start">${svgIcon('play', 15)}</button>`
          : `<button type="button" class="icon-btn act-warn" data-t-act="pause" data-id="${E(t.hashString)}" title="Pause" aria-label="Pause">${svgIcon('pause', 15)}</button>`}
        <button type="button" class="icon-btn act-info" data-t-files="${E(t.hashString)}" title="Files &amp; Trackers" aria-label="Files &amp; Trackers">${svgIcon('list', 15)}</button>
        <button type="button" class="icon-btn danger-outline" data-t-act="remove" data-id="${E(t.hashString)}" title="Remove" aria-label="Remove">${svgIcon('trash', 15)}</button>
      </div>
    `;
    syncBusyState(row);
    ordered.push(row);
  }
  for (const [id, node] of existing) {
    if (!items.some(t => t.hashString === id)) node.remove();
  }
  ordered.forEach((node, idx) => {
    if (list.children[idx] !== node) list.insertBefore(node, list.children[idx] || null);
  });
}

$('#torrentList').addEventListener('click', e => {
  const act = e.target.closest('[data-t-act]');
  if (act) {
    const id = act.dataset.id, op = act.dataset.tAct;
    action(async () => {
      if (op === 'remove' && !await uiMessage('Remove this torrent from queue? Downloaded files remain untouched.', { title: 'Remove torrent', accept: 'Remove', danger: true })) return;
      await api('torrent/action', { id, action: op });
      if (op === 'remove') state.torrents = (state.torrents || []).filter(t => t.hashString !== id);
      else {
        const hit = (state.torrents || []).find(t => t.hashString === id);
        if (hit) hit.status = op === 'pause' ? 0 : 4;
      }
      renderTorrents();
      renderOverview();
      toast('Torrent updated.', 'success');
      refreshLater(140);
    }, act);
    return;
  }
  const filesBtn = e.target.closest('[data-t-files]');
  if (filesBtn) showTorrentFiles(filesBtn.dataset.tFiles, filesBtn);
});

$('#removeCompletedTorrents').onclick = e => action(async () => {
  if (!await uiMessage('Remove completed stopped torrents from the queue? Your downloaded files stay intact on External Storage.', { title: 'Clear completed torrents', accept: 'Remove Completed', danger: true })) return;
  const r = await api('torrents/remove-completed', { confirm: true });
  state.torrents = (state.torrents || []).filter(t => !(t.status === 0 && Number(t.percentDone) >= 1));
  renderTorrents();
  toast(`Removed ${r.removed} completed torrent(s).`, 'success');
  refreshLater(140);
}, { trigger: e.currentTarget, busyText: 'Clearing…' });

async function showTorrentFiles(id, triggerBtn = null) {
  await action(async () => {
    $('#detailTitle').textContent = 'Torrent Details';
    $('#detailContent').innerHTML = '<div class="sub-card muted" style="display:flex;align-items:center;gap:8px"><span class="zdl-spin-inline" aria-hidden="true"></span>Loading torrent details…</div>';
    openDialog('detailDialog');
    let t;
    try {
      t = await api('torrent?id=' + encodeURIComponent(id));
    } catch (err) {
      closeDialog($('#detailDialog'));
      throw err;
    }
    $('#detailTitle').textContent = t.name || 'Torrent Details';
    const files = t.files || [];
    const stats = t.fileStats || [];
    const trackers = t.trackerStats || [];
    $('#detailContent').innerHTML = `
      <div class="torrent-detail stack">
        <div class="section-head">
          <div class="segmented" role="tablist">
            <button type="button" data-torrent-tab="files" class="selected">Files (${files.length})</button>
            <button type="button" data-torrent-tab="trackers">Trackers (${trackers.length})</button>
          </div>
          <div class="dialog-actions">
            <button type="button" class="torrent-folder-link" data-open-folder="${E(t.folder || '')}">Open Folder</button>
            <button type="button" class="small-btn" data-td-act="verify">Verify Data</button>
            <button type="button" class="small-btn" data-td-act="announce">Reannounce</button>
          </div>
        </div>
        <form id="torrentFilesForm" class="stack">
          <div class="list compact-list">
            ${files.length ? files.map((f, idx) => `
              <label class="torrent-detail-row">
                <input type="checkbox" name="wanted" value="${idx}" ${stats[idx]?.wanted !== false ? 'checked' : ''}>
                <span class="torrent-detail-label">${E(f.name)}<br><small class="muted">${bytes(f.bytesCompleted || 0)} / ${bytes(f.length || 0)}</small></span>
              </label>
            `).join('') : '<div class="sub-card muted">Waiting for torrent metadata. Start briefly to fetch file list.</div>'}
          </div>
          <div class="dialog-footer">
            <div class="spacer"></div>
            <button type="submit" class="primary" ${files.length ? '' : 'disabled'}>Save File Selection</button>
          </div>
        </form>
        <div class="torrent-trackers stack" hidden>
          ${trackers.length ? trackers.map(tr => `
            <div class="sub-card">
              <div style="word-break:break-all"><strong>${E(tr.host || tr.announce || 'Tracker')}</strong></div>
              <div class="muted">Seeds: ${tr.seederCount ?? 0} · Leechers: ${tr.leecherCount ?? 0} · ${E(tr.lastAnnounceResult || 'Pending')}</div>
            </div>
          `).join('') : '<div class="sub-card muted">No tracker statistics reported yet.</div>'}
        </div>
      </div>
    `;

    $('#torrentFilesForm').onsubmit = ev => {
      ev.preventDefault();
      return action(async () => {
        const wanted = $$('#torrentFilesForm [name=wanted]:checked').map(c => Number(c.value));
        await api('torrent/action', { id, action: 'files', wanted });
        toast('Torrent file selection saved.', 'success');
        closeDialog($('#detailDialog'));
      }, { trigger: ev.submitter || $('#torrentFilesForm button[type="submit"]'), busyText: 'Saving…' });
    };

    $$('[data-td-act]', $('#detailContent')).forEach(btn => btn.onclick = () => action(async () => {
      await api('torrent/action', { id, action: btn.dataset.tdAct });
      toast(`Torrent ${btn.dataset.tdAct} requested.`, 'info');
    }, btn));

    const folderLink = $('.torrent-folder-link', $('#detailContent'));
    if (folderLink) folderLink.onclick = () => {
      closeDialog($('#detailDialog'));
      showPage('files', { skipLoad: true });
      navigateFolder(folderLink.dataset.openFolder || '', true, { mode: 'open' });
    };
  }, triggerBtn);
}

$('#torrentFiles').onchange = e => {
  const count = e.target.files?.length || 0;
  $('#torrentFileCount').textContent = `${count} file${count === 1 ? '' : 's'} selected`;
};

function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(new Error('Could not read torrent file'));
    reader.readAsDataURL(file);
  });
}

$('#torrentForm').onsubmit = async ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  const submitBtn = ev.submitter || form.querySelector('button[type="submit"]');
  const fd = new FormData(form);
  const magnet = String(fd.get('magnet') || '').trim();
  const files = [...($('#torrentFiles').files || [])];
  const folder = String(fd.get('folder') || '').trim();
  const drive = String(fd.get('drive') || '').trim();
  const paused = !!fd.get('paused');
  if (!magnet && !files.length) { toast('Provide a magnet link or select .torrent files.', 'warning'); return; }
  if (files.length > 20) { toast('Select up to 20 torrent files per batch.', 'warning'); return; }

  const batchList = $('#torrentBatchList');
  if (magnet) {
    await action(async () => {
      const r = await api('torrents', { magnet, folder, drive, paused });
      if (r.status === 'duplicate') toast(`Torrent already queued: ${r.name}`, 'warning');
      else toast(`Added torrent: ${r.name}`, 'success');
      closeDialog($('#torrentDialog'));
      form.reset();
      $('#torrentFileCount').textContent = '0 files selected';
      refreshLater(100);
    }, { trigger: submitBtn, busyText: 'Adding…' });
    return;
  }

  batchList.hidden = false;
  batchList.innerHTML = files.map((f, i) => `<div id="torrent-batch-${i}" class="sub-card torrent-batch-row" data-status="pending"><strong>${E(f.name)}</strong> <span class="muted">Pending…</span></div>`).join('');
  $('#torrentFiles').disabled = true;

  await withBusy({ trigger: submitBtn, busyText: 'Adding…' }, async () => {
    try {
      for (let i = 0; i < files.length; i++) {
        const row = $('#torrent-batch-' + i);
        try {
          const metainfo = await readFileBase64(files[i]);
          const r = await api('torrents', { metainfo, folder, drive, paused });
          if (r.status === 'duplicate' && r.can_fresh) {
            const fresh = await uiMessage(`"${r.name}" already exists in External Storage (${r.old_folder || 'Root'}).\n\nIf confirmed, a fresh copy downloads into "${r.folder}" and your old files are kept untouched.`, {
              title: 'Duplicate torrent detected', accept: 'Download Fresh Copy',
            });
            if (fresh) {
              await api('torrents/fresh-copy', { token: r.token, metainfo, confirm: true });
              row.dataset.status = 'done';
              row.querySelector('span').textContent = 'Added to download queue (fresh copy)';
            } else {
              await api('torrents/duplicate-dismiss', { token: r.token });
              row.dataset.status = 'skipped';
              row.querySelector('span').textContent = 'Skipped (kept untouched)';
            }
          } else if (r.status === 'duplicate') {
            row.dataset.status = 'skipped';
            row.querySelector('span').textContent = 'Skipped (already in queue)';
          } else {
            row.dataset.status = 'done';
            row.querySelector('span').textContent = 'Added to download queue';
          }
        } catch (err) {
          row.dataset.status = 'error';
          row.querySelector('span').textContent = err.message || 'Failed';
        }
      }
      refreshLater(100);
    } finally {
      $('#torrentFiles').disabled = false;
    }
  });
};

/* File Explorer */
function explorerSnapshot() {
  return {
    drive: currentDrive || 'primary',
    path: currentFolder || '',
    page: Math.max(1, Number(filePage) || 1),
    sort: fileSort || 'date-desc',
    pageSize: Number(filePageSize) || 24,
    search: fileSearch || '',
  };
}

function folderViewKey(path, sort = fileSort, pageSize = filePageSize, search = fileSearch, drive = currentDrive) {
  return `${drive || 'primary'}\0${path || ''}\0${sort || 'date-desc'}\0${Number(pageSize) || 24}\0${search || ''}`;
}

function syncExplorerControls() {
  const sortEl = $('#fileSort');
  const sizeEl = $('#filePageSize');
  const searchEl = $('#fileSearch');
  if (sortEl && sortEl.value !== fileSort) sortEl.value = fileSort;
  if (sizeEl && Number(sizeEl.value) !== filePageSize) sizeEl.value = String(filePageSize);
  if (searchEl && searchEl.value !== fileSearch) searchEl.value = fileSearch;
}

function saveExplorerViewState() {
  const snap = explorerSnapshot();
  if (fileHistory[fileHistoryPos]) fileHistory[fileHistoryPos] = snap;
  folderViewMemory.set(folderViewKey(snap.path, snap.sort, snap.pageSize, snap.search, snap.drive), snap.page);
  return snap;
}

function syncBrowserExplorerPos(push = false) {
  if (!window.history) return;
  const nextState = { ...(history.state || {}), zdlFilePos: fileHistoryPos };
  if (push && history.pushState) history.pushState(nextState, '');
  else if (history.replaceState) history.replaceState(nextState, '');
}

function applyHistoryEntry(entry, fromPopstate = false, triggerEl = null) {
  const snap = typeof entry === 'string'
    ? { drive: 'primary', path: entry, page: 1, sort: fileSort, pageSize: filePageSize, search: '' }
    : entry;
  currentDrive = snap.drive || 'primary';
  currentFolder = snap.path || '';
  filePage = Math.max(1, Number(snap.page) || 1);
  fileSort = snap.sort || 'date-desc';
  filePageSize = Number(snap.pageSize) || 24;
  fileSearch = snap.search || '';
  selectedFiles.clear();
  syncExplorerControls();
  renderFileDriveBar();
  if (!fromPopstate) syncBrowserExplorerPos(false);
  loadFiles(true, triggerEl);
}

function navigateDrive(driveId, triggerEl = null) {
  const targetDrive = driveId || 'primary';
  if (targetDrive === currentDrive && currentFolder === '') {
    loadFiles(true, triggerEl);
    return;
  }
  saveExplorerViewState();
  currentDrive = targetDrive;
  currentFolder = '';
  fileSearch = '';
  filePage = Math.max(1, Number(folderViewMemory.get(folderViewKey('', fileSort, filePageSize, '', targetDrive))) || 1);
  selectedFiles.clear();
  syncExplorerControls();
  fileHistory.splice(fileHistoryPos + 1);
  fileHistory.push(explorerSnapshot());
  fileHistoryPos = fileHistory.length - 1;
  syncBrowserExplorerPos(true);
  renderFileDriveBar();
  loadFiles(true, triggerEl);
}

function navigateFolder(path, pushHistory = true, opts = {}) {
  const target = path || '';
  const mode = opts.mode || 'open';
  const triggerEl = opts.triggerEl || null;
  saveExplorerViewState();
  if (target === currentFolder && mode !== 'force') {
    loadFiles(true, triggerEl);
    return;
  }
  const restoreParentView = mode === 'up' || mode === 'breadcrumb';
  fileSearch = '';
  currentFolder = target;
  if (restoreParentView) {
    const savedPage = folderViewMemory.get(folderViewKey(target, fileSort, filePageSize, '', currentDrive));
    filePage = Math.max(1, Number(savedPage) || 1);
  } else {
    filePage = 1;
  }
  selectedFiles.clear();
  syncExplorerControls();
  if (pushHistory && (fileHistory[fileHistoryPos]?.path !== currentFolder || fileHistory[fileHistoryPos]?.drive !== currentDrive)) {
    fileHistory.splice(fileHistoryPos + 1);
    fileHistory.push(explorerSnapshot());
    fileHistoryPos = fileHistory.length - 1;
    syncBrowserExplorerPos(true);
  } else {
    saveExplorerViewState();
  }
  loadFiles(true, triggerEl);
}

function renderBreadcrumbs() {
  const parts = currentFolder ? currentFolder.split('/') : [];
  let acc = '';
  const rootTitle = (state.drives?.drives?.length || 1) > 1 ? driveLabelById(currentDrive) : 'External Storage';
  const items = [`<button type="button" class="crumb-btn" data-file-folder="">${E(rootTitle)}</button>`];
  for (const p of parts) {
    acc = acc ? acc + '/' + p : p;
    items.push(`<span class="muted">/</span><button type="button" class="crumb-btn" data-file-folder="${E(acc)}">${E(p)}</button>`);
  }
  $('#filePath').innerHTML = items.join('');
  $('#deleteFolder').hidden = !currentFolder;
  $('#filesBack').disabled = fileHistoryPos <= 0;
  $('#filesForward').disabled = fileHistoryPos >= fileHistory.length - 1;
  $('#filesUp').disabled = !currentFolder;
}

function entryRelPath(name) {
  return currentFolder ? `${currentFolder}/${name}` : name;
}

function entryIcon(e) {
  if (e.directory) return svgIcon('folder', 26);
  if (e.preview === 'video') return svgIcon('video', 24);
  if (e.preview === 'image') return svgIcon('image', 24);
  return svgIcon('file', 24);
}

function renderFiles(data) {
  lastFilesData = data;
  currentEntries = data.entries || [];
  $$('[data-file-view]').forEach(x => x.classList.toggle('selected', x.dataset.fileView === fileView));
  renderBreadcrumbs();
  $('#filesCount').textContent = `${data.total ?? currentEntries.length} items`;

  const container = $('#fileList');
  container.className = fileView === 'list' ? 'file-list-view' : 'file-grid';
  if (!currentEntries.length) {
    container.innerHTML = '<div class="sub-card muted">This folder is empty.</div>';
  } else if (fileView === 'list') {
    const dq = driveParam(currentDrive);
    container.innerHTML = currentEntries.map(e => {
      const rel = entryRelPath(e.name);
      const thumbSrc = e.directory
        ? (e.thumbnail ? `/api/thumbnail?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(e.thumbnail_version || '')}${dq}` : '')
        : e.preview === 'image' ? `/api/preview?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(e.stamp || '')}${dq}`
        : e.thumbnail ? `/api/thumbnail?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(e.thumbnail_version || '')}${dq}` : '';
      return `
        <div class="file-row">
          ${e.directory ? '<span></span>' : `<input type="checkbox" data-select-file="${E(e.name)}" ${selectedFiles.has(e.name) ? 'checked' : ''}>`}
          <button type="button" class="file-row-main" ${e.directory ? `data-file-folder="${E(rel)}"` : `data-preview-file="${E(e.name)}"`}>
            <span class="file-row-thumb">${thumbSrc ? `<img src="${E(thumbSrc)}" alt="" loading="lazy">` : entryIcon(e)}</span>
            <span class="file-row-name">${E(e.name)}</span>
          </button>
          <span class="file-row-size">${e.directory ? (e.size_scanned ? bytes(e.size) : 'Folder') : bytes(e.size)}</span>
          <span class="file-row-date">${E(appDateShort(e.date))}</span>
          <div class="row-actions">
            ${e.directory
              ? `<button type="button" class="icon-btn act-neutral" data-rename-folder="${E(rel)}" data-stamp="${E(e.stamp)}" title="Rename Folder" aria-label="Rename Folder">${svgIcon('edit', 14)}</button>`
              : `${currentFolder && e.preview === 'image' ? `<button type="button" class="icon-btn act-info" data-set-cover="${E(e.name)}" title="Set Cover" aria-label="Set Cover">${svgIcon('image', 14)}</button>` : ''}<button type="button" class="icon-btn act-neutral" data-manage-file="rename" data-name="${E(e.name)}" data-stamp="${E(e.stamp)}" title="Rename" aria-label="Rename">${svgIcon('edit', 14)}</button>
                 <a class="btn-like icon-btn act-ok" href="/api/file?path=${encodeURIComponent(rel)}${dq}" download title="Download" aria-label="Download">${svgIcon('download', 14)}</a>`}
          </div>
        </div>
      `;
    }).join('');
  } else {
    const dq = driveParam(currentDrive);
    container.innerHTML = currentEntries.map(e => {
      const rel = entryRelPath(e.name);
      const thumbSrc = e.directory
        ? (e.thumbnail ? `/api/thumbnail?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(e.thumbnail_version || '')}${dq}` : '')
        : e.preview === 'image' ? `/api/preview?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(e.stamp || '')}${dq}`
        : e.thumbnail ? `/api/thumbnail?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(e.thumbnail_version || '')}${dq}` : '';
      return `
        <article class="file-card">
          ${e.directory ? '' : `<input type="checkbox" class="file-card-check" data-select-file="${E(e.name)}" ${selectedFiles.has(e.name) ? 'checked' : ''}>`}
          <button type="button" class="file-card-open" ${e.directory ? `data-file-folder="${E(rel)}"` : `data-preview-file="${E(e.name)}"`}>
            <div class="file-thumb ${thumbSrc ? '' : 'placeholder'}">
              ${thumbSrc ? `<img src="${E(thumbSrc)}" alt="" loading="lazy">` : `<span>${entryIcon(e)}</span>`}
            </div>
            <span class="file-name">${E(e.name)}</span>
            <span class="file-meta">${e.directory ? (e.size_scanned ? bytes(e.size) : 'Folder') : `${bytes(e.size)} · ${appDateShort(e.date)}`}</span>
          </button>
          <div class="file-card-actions">
            ${e.directory
              ? `<button type="button" class="icon-btn act-neutral" data-rename-folder="${E(rel)}" data-stamp="${E(e.stamp)}" title="Rename Folder" aria-label="Rename Folder">${svgIcon('edit', 14)}</button>`
              : `${currentFolder && e.preview === 'image' ? `<button type="button" class="icon-btn act-info" data-set-cover="${E(e.name)}" title="Set Cover" aria-label="Set Cover">${svgIcon('image', 14)}</button>` : ''}<button type="button" class="icon-btn act-neutral" data-manage-file="rename" data-name="${E(e.name)}" data-stamp="${E(e.stamp)}" title="Rename" aria-label="Rename">${svgIcon('edit', 14)}</button>
                 <a class="btn-like icon-btn act-ok" href="/api/file?path=${encodeURIComponent(rel)}${dq}" download title="Download" aria-label="Download">${svgIcon('download', 14)}</a>`}
          </div>
        </article>
      `;
    }).join('');
  }

  const fileRows = currentEntries.filter(e => !e.directory);
  $('#fileSelectBar').hidden = fileRows.length === 0;
  $('#selectAllFiles').checked = fileRows.length > 0 && fileRows.every(e => selectedFiles.has(e.name));
  $('#fileSelectionCount').textContent = `${selectedFiles.size} selected`;
  $('#selectedFileActions').hidden = selectedFiles.size === 0;

  const totalPages = Math.max(1, Math.ceil((data.total || 0) / filePageSize));
  const reelsFiles = $('#openReelsFiles');
  if (reelsFiles) reelsFiles.href = currentFolder ? `/reels?folder=${encodeURIComponent(currentFolder)}` : '/reels';
  $('#filesPager').hidden = totalPages <= 1;
  $('#filesPageInfo').textContent = `Page ${filePage} of ${totalPages}`;
  $('#filesPrev').disabled = filePage <= 1;
  $('#filesNext').disabled = filePage >= totalPages;

  const pendingVideos = currentEntries.filter(e => !e.directory && e.preview === 'video' && e.thumbnail_state === 'pending');
  if (pendingVideos.length) pollVideoThumbnails(pendingVideos.map(e => e.name));
}

function patchVideoThumbnailsInPlace(items, folderAtCall, driveAtCall) {
  const dq = driveParam(driveAtCall);
  for (const item of items) {
    const rel = folderAtCall ? `${folderAtCall}/${item.name}` : item.name;
    const src = `/api/thumbnail?path=${encodeURIComponent(rel)}&v=${encodeURIComponent(item.thumbnail_version || '')}${dq}`;
    const btn = $$(`#fileList [data-preview-file]`).find(b => b.dataset.previewFile === item.name);
    if (!btn) continue;
    const gridThumb = btn.querySelector('.file-thumb');
    if (gridThumb) {
      gridThumb.classList.remove('placeholder');
      gridThumb.innerHTML = `<img src="${E(src)}" alt="" loading="lazy">`;
    }
    const rowThumb = btn.querySelector('.file-row-thumb');
    if (rowThumb) {
      rowThumb.innerHTML = `<img src="${E(src)}" alt="" loading="lazy">`;
    }
  }
}

async function pollVideoThumbnails(names) {
  const folderAtCall = currentFolder;
  const driveAtCall = currentDrive;
  try {
    const qs = names.slice(0, 40).map(n => 'name=' + encodeURIComponent(n)).join('&');
    const r = await api(`thumbnails?path=${encodeURIComponent(folderAtCall)}&${qs}${driveParam(driveAtCall)}`);
    if (currentFolder !== folderAtCall || currentDrive !== driveAtCall || currentPage !== 'files') return;
    const readyItems = [];
    for (const item of r.entries || []) {
      const target = currentEntries.find(e => e.name === item.name);
      if (target && item.thumbnail && !target.thumbnail) {
        target.thumbnail = true;
        target.thumbnail_state = 'ready';
        target.thumbnail_version = item.thumbnail_version;
        readyItems.push(item);
      }
    }
    if (readyItems.length) patchVideoThumbnailsInPlace(readyItems, folderAtCall, driveAtCall);
    if ((r.entries || []).some(x => x.thumbnail_state === 'pending')) {
      setTimeout(() => { if (currentPage === 'files' && currentFolder === folderAtCall && currentDrive === driveAtCall) pollVideoThumbnails(names); }, 1800);
    }
  } catch {}
}

let activeFileTrigger = null;

function setExplorerBusy(triggerEl, loading) {
  const list = $('#fileList');
  if (list) list.classList.toggle('is-loading', !!loading);
  if (activeFileTrigger && activeFileTrigger !== triggerEl) {
    activeFileTrigger.removeAttribute('aria-busy');
    activeFileTrigger.classList.remove('is-busy');
    activeFileTrigger = null;
  }
  if (loading && triggerEl instanceof Element) {
    activeFileTrigger = triggerEl;
    triggerEl.setAttribute('aria-busy', 'true');
    triggerEl.classList.add('is-busy');
  } else if (!loading && triggerEl instanceof Element) {
    triggerEl.removeAttribute('aria-busy');
    triggerEl.classList.remove('is-busy');
    if (activeFileTrigger === triggerEl) activeFileTrigger = null;
  }
}

async function loadFiles(clampRetry = true, triggerEl = null) {
  if (!state.authenticated) return;
  clearTimeout(filesSearchTimer);
  filesSearchTimer = null;
  if (filesAbortCtrl) {
    try { filesAbortCtrl.abort(); } catch {}
  }
  filesAbortCtrl = new AbortController();
  const signal = filesAbortCtrl.signal;
  const seq = ++filesSeq;
  filesInFlight = true;
  lastFilesData = null;
  setExplorerBusy(triggerEl, true);
  const [sort, order] = fileSort.split('-');
  const offset = (filePage - 1) * filePageSize;
  try {
    const res = await api(
      `folders?path=${encodeURIComponent(currentFolder)}&offset=${offset}&limit=${filePageSize}&sort=${sort}&order=${order}&search=${encodeURIComponent(fileSearch)}${driveParam(currentDrive)}`,
      null,
      { signal },
    );
    if (seq !== filesSeq) return;
    const totalPages = Math.max(1, Math.ceil((res.total || 0) / filePageSize));
    if (clampRetry && filePage > totalPages) {
      filePage = totalPages;
      saveExplorerViewState();
      return loadFiles(false, triggerEl);
    }
    filesInFlight = false;
    setExplorerBusy(triggerEl, false);
    renderFiles(res);
  } catch (err) {
    if (err?.aborted) return;
    if (seq === filesSeq) {
      filesInFlight = false;
      setExplorerBusy(triggerEl, false);
      $('#fileList').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    }
  }
}

$('#fileSearch').addEventListener('input', e => {
  fileSearch = e.target.value;
  filePage = 1;
  saveExplorerViewState();
  clearTimeout(filesSearchTimer);
  filesSearchTimer = setTimeout(() => loadFiles(true, null), 180);
});
$('#fileSort').onchange = e => {
  fileSort = e.target.value;
  filePage = 1;
  saveExplorerViewState();
  loadFiles(true, e.currentTarget);
};
$('#filePageSize').onchange = e => {
  filePageSize = Number(e.target.value) || 24;
  filePage = 1;
  saveExplorerViewState();
  loadFiles(true, e.currentTarget);
};
$('#filesPrev').onclick = e => {
  if (filePage > 1) {
    filePage--;
    saveExplorerViewState();
    loadFiles(true, e.currentTarget);
  }
};
$('#filesNext').onclick = e => {
  filePage++;
  saveExplorerViewState();
  loadFiles(true, e.currentTarget);
};
$('#filesBack').onclick = e => {
  if (fileHistoryPos <= 0) return;
  saveExplorerViewState();
  fileHistoryPos--;
  applyHistoryEntry(fileHistory[fileHistoryPos], false, e.currentTarget);
};
$('#filesForward').onclick = e => {
  if (fileHistoryPos >= fileHistory.length - 1) return;
  saveExplorerViewState();
  fileHistoryPos++;
  applyHistoryEntry(fileHistory[fileHistoryPos], false, e.currentTarget);
};
$('#filesUp').onclick = e => {
  if (!currentFolder) return;
  const parts = currentFolder.split('/'); parts.pop();
  navigateFolder(parts.join('/'), true, { mode: 'up', triggerEl: e.currentTarget });
};
window.addEventListener('popstate', e => {
  const pos = e.state && typeof e.state.zdlFilePos === 'number' ? e.state.zdlFilePos : null;
  if (pos === null || !state.authenticated || !fileHistory[pos]) return;
  saveExplorerViewState();
  fileHistoryPos = pos;
  if (currentPage !== 'files') showPage('files', { skipLoad: true });
  applyHistoryEntry(fileHistory[fileHistoryPos], true);
});
$('#refreshFiles').onclick = e => loadFiles(true, e.currentTarget);

$$('[data-file-view]').forEach(b => b.onclick = () => {
  fileView = b.dataset.fileView;
  localStorage.setItem('zdl_file_view', fileView);
  $$('[data-file-view]').forEach(x => x.classList.toggle('selected', x === b));
  if (lastFilesData && !filesInFlight) renderFiles(lastFilesData);
  else loadFiles(true, b);
});

$('#newFolder').onclick = () => openDialog('folderDialog');
$('#folderForm').onsubmit = async ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  const name = String(new FormData(form).get('name') || '').trim();
  if (!name) return;
  const rel = currentFolder ? `${currentFolder}/${name}` : name;
  await action(async () => {
    await api('folders', { path: rel, drive: currentDrive });
    closeDialog($('#folderDialog'));
    form.reset();
    toast('Folder created.', 'success');
    await loadFiles();
  }, { trigger: ev.submitter || form.querySelector('button[type="submit"]'), busyText: 'Creating…' });
};

$('#deleteFolder').onclick = e => action(async () => {
  if (!currentFolder) return;
  const inv = await api('folders/inspect', { path: currentFolder, drive: currentDrive });
  if (!await uiMessage(`Delete "${currentFolder}" and all ${inv.files} file(s) (${bytes(inv.bytes)})?`, { title: 'Delete Folder', accept: 'Delete Permanently', danger: true })) return;
  await api('folders/delete', { path: currentFolder, drive: currentDrive, stamp: inv.stamp, confirm: true });
  toast('Folder deleted.', 'success');
  const up = currentFolder.split('/'); up.pop();
  navigateFolder(up.join('/'), true, { mode: 'up' });
}, e.currentTarget);

$('#filesPage').addEventListener('click', e => {
  const driveBtn = e.target.closest('[data-file-drive]');
  if (driveBtn) {
    navigateDrive(driveBtn.dataset.fileDrive, driveBtn);
    return;
  }
  const folderBtn = e.target.closest('[data-file-folder]');
  if (folderBtn && !e.target.closest('[data-rename-folder]')) {
    const mode = folderBtn.closest('#filePath') ? 'breadcrumb' : 'open';
    navigateFolder(folderBtn.dataset.fileFolder, true, { mode, triggerEl: folderBtn });
    return;
  }
  const renameFolderBtn = e.target.closest('[data-rename-folder]');
  if (renameFolderBtn) {
    openOrganize('rename-folder', [{ path: renameFolderBtn.dataset.renameFolder, stamp: renameFolderBtn.dataset.stamp }]);
    return;
  }
  const manageBtn = e.target.closest('[data-manage-file]');
  if (manageBtn) {
    openOrganize('rename', [{ path: entryRelPath(manageBtn.dataset.name), stamp: manageBtn.dataset.stamp }], manageBtn.dataset.name);
    return;
  }
  const coverBtn = e.target.closest('[data-set-cover]');
  if (coverBtn && currentFolder) {
    action(async () => {
      await api('folders/cover', { path: currentFolder, name: coverBtn.dataset.setCover, drive: currentDrive });
      toast('Folder cover updated.', 'success');
      await loadFiles();
    }, coverBtn);
    return;
  }
  const previewBtn = e.target.closest('[data-preview-file]');
  if (previewBtn) {
    openExplorerPreview(previewBtn.dataset.previewFile);
  }
});

$('#fileList').addEventListener('change', e => {
  const box = e.target.closest('[data-select-file]');
  if (!box) return;
  if (box.checked) selectedFiles.add(box.dataset.selectFile);
  else selectedFiles.delete(box.dataset.selectFile);
  const all = $$('#fileList [data-select-file]');
  $('#selectAllFiles').checked = all.length > 0 && all.every(b => b.checked);
  $('#fileSelectionCount').textContent = `${selectedFiles.size} selected`;
  $('#selectedFileActions').hidden = selectedFiles.size === 0;
});

$('#selectAllFiles').onchange = e => {
  const on = e.target.checked;
  $$('#fileList [data-select-file]').forEach(b => {
    b.checked = on;
    if (on) selectedFiles.add(b.dataset.selectFile);
    else selectedFiles.delete(b.dataset.selectFile);
  });
  $('#fileSelectionCount').textContent = `${selectedFiles.size} selected`;
  $('#selectedFileActions').hidden = selectedFiles.size === 0;
};

let organizeCtx = null;
function openOrganize(mode, items, initialName = '') {
  organizeCtx = { mode, items, sourceDrive: currentDrive };
  const rename = mode === 'rename' || mode === 'rename-folder';
  $('#organizeTitle').textContent = mode === 'rename-folder' ? 'Rename Folder' : mode === 'rename' ? 'Rename File' : mode === 'move' ? `Move ${items.length} File(s)` : `Copy ${items.length} File(s)`;
  $('#organizeNameWrap').hidden = !rename;
  $('#organizeFolderWrap').hidden = rename;
  if (!rename) {
    populateDriveSelect($('#organizeDrive'), $('#organizeDriveWrap'), false);
    if ($('#organizeDrive') && [...$('#organizeDrive').options].some(o => o.value === currentDrive)) {
      $('#organizeDrive').value = currentDrive;
    }
  }
  $('#organizeForm [name=name]').value = rename ? (mode === 'rename-folder' ? items[0].path.split('/').pop() : initialName) : '';
  $('#organizeForm [name=folder]').value = '';
  openDialog('organizeDialog');
}

$('#organizeForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    if (!organizeCtx) return;
    const { mode, items, sourceDrive } = organizeCtx;
    if (mode === 'rename-folder') {
      await api('folders/rename', { path: items[0].path, stamp: items[0].stamp, name: $('#organizeForm [name=name]').value.trim(), drive: sourceDrive });
      toast('Folder renamed.', 'success');
    } else if (mode === 'rename') {
      await api('file/manage', { action: 'rename', path: items[0].path, stamp: items[0].stamp, name: $('#organizeForm [name=name]').value.trim(), drive: sourceDrive });
      toast('File renamed.', 'success');
    } else {
      const folder = $('#organizeForm [name=folder]').value.trim();
      const targetDrive = $('#organizeDriveWrap').hidden ? sourceDrive : ($('#organizeDrive').value || sourceDrive);
      const res = await api('files/manage', { action: mode, folder, files: items, drive: sourceDrive, target_drive: targetDrive });
      if (res.error) throw new Error(res.error);
      selectedFiles.clear();
      toast(`${res.results.length} file(s) updated.`, 'success');
    }
    closeDialog($('#organizeDialog'));
    await loadFiles();
  }, { trigger: ev.submitter || $('#organizeSubmit'), busyText: 'Saving…' });
};

function selectedFileItems() {
  return [...selectedFiles].map(name => {
    const e = currentEntries.find(x => x.name === name);
    return e ? { path: entryRelPath(name), stamp: e.stamp, drive: currentDrive } : null;
  }).filter(Boolean);
}

$('#moveSelected').onclick = () => { const items = selectedFileItems(); if (items.length) openOrganize('move', items); };
$('#copySelected').onclick = () => { const items = selectedFileItems(); if (items.length) openOrganize('copy', items); };
$('#deleteSelected').onclick = e => action(async () => {
  const files = selectedFileItems();
  if (!files.length) return;
  if (!await uiMessage(`Permanently delete ${files.length} selected file(s)?`, { title: 'Delete Files', accept: 'Delete', danger: true })) return;
  await api('files/delete', { files, confirm: true, drive: currentDrive });
  selectedFiles.clear();
  toast(`Deleted ${files.length} file(s).`, 'success');
  await loadFiles();
}, { trigger: e.currentTarget, busyText: 'Deleting…' });

$('#uploadFiles').onchange = async e => {
  const input = e.target;
  const uploadBtnLabel = input.closest('.upload-btn, label');
  const list = [...(input.files || [])];
  if (!list.length) return;
  const box = $('#uploadProgress');
  box.hidden = false;
  box.innerHTML = '';
  input.disabled = true;
  if (uploadBtnLabel) {
    uploadBtnLabel.setAttribute('aria-busy', 'true');
    uploadBtnLabel.classList.add('is-busy');
  }
  try {
    for (const file of list) {
      const row = document.createElement('div');
      row.className = 'upload-row';
      row.innerHTML = `<strong>${E(file.name)}</strong><span>Starting…</span>`;
      box.appendChild(row);
      const statusSpan = row.querySelector('span');
      try {
        const started = await api('files/upload', { action: 'start', folder: currentFolder, drive: currentDrive, name: file.name, size: file.size });
        const chunkBytes = started.chunk_bytes || (4 * 1024 * 1024);
        const t0 = performance.now();
        let offset = 0;
        while (offset < file.size) {
          const slice = file.slice(offset, offset + chunkBytes);
          const resp = await fetch('/api/files/upload', {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
              'Content-Type': 'application/octet-stream',
              'X-Zedair-CSRF': state.csrf,
              'X-Zedair-Upload': started.id,
              'X-Zedair-Offset': String(offset),
            },
            body: slice,
          });
          const body = await resp.json();
          if (!resp.ok) throw new Error(body.error || 'Upload chunk failed');
          offset = body.offset;
          statusSpan.textContent = `${Math.round(100 * offset / file.size)}%`;
        }
        await api('files/upload', { action: 'finish', id: started.id });
        const secs = Math.max(0.05, (performance.now() - t0) / 1000);
        statusSpan.textContent = file.size > 0 ? `Uploaded · ${rate(file.size / secs)} average` : 'Uploaded';
      } catch (err) {
        statusSpan.textContent = err.message || 'Failed';
      }
    }
    await loadFiles();
  } finally {
    input.value = '';
    input.disabled = false;
    if (uploadBtnLabel) {
      uploadBtnLabel.removeAttribute('aria-busy');
      uploadBtnLabel.classList.remove('is-busy');
    }
  }
};

/* Unified Preview Theater */
function renderPreviewItem() {
  const item = previewList[previewIndex];
  if (!item) return;
  $('#previewTitle').textContent = item.title || item.name || 'Preview';
  $('#previewMeta').textContent = item.meta || '';
  $('#previewCounter').textContent = previewList.length > 1 ? `${previewIndex + 1} of ${previewList.length}` : '1 of 1';
  $('#previewPrev').disabled = previewIndex <= 0;
  $('#previewNext').disabled = previewIndex >= previewList.length - 1;
  const dl = $('#previewDownload');
  if (item.downloadUrl) { dl.hidden = false; dl.href = item.downloadUrl; }
  else dl.hidden = true;

  const stage = $('#previewStage');
  stage.innerHTML = '';
  if (item.kind === 'video') {
    const vid = document.createElement('video');
    vid.controls = true;
    vid.autoplay = true;
    vid.playsInline = true;
    vid.src = item.src;
    stage.appendChild(vid);
  } else if (item.kind === 'text') {
    const pre = document.createElement('pre');
    pre.className = 'preview-code';
    pre.textContent = 'Loading…';
    stage.appendChild(pre);
    fetch(item.src, { credentials: 'same-origin' })
      .then(r => r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(txt => { pre.textContent = txt; })
      .catch(err => { pre.textContent = err.message; });
  } else {
    const img = document.createElement('img');
    img.alt = item.title || '';
    img.src = item.src;
    stage.appendChild(img);
  }
}

function openExplorerPreview(name) {
  const dq = driveParam(currentDrive);
  const media = currentEntries.filter(e => !e.directory && e.preview);
  const idx = media.findIndex(e => e.name === name);
  if (idx < 0) {
    window.location.href = `/api/file?path=${encodeURIComponent(entryRelPath(name))}${dq}`;
    return;
  }
  previewList = media.map(e => {
    const rel = entryRelPath(e.name);
    return {
      name: e.name,
      title: e.name,
      meta: `${bytes(e.size)} · ${appDateShort(e.date)}`,
      kind: e.preview === 'video' ? 'video' : 'image',
      src: `/api/preview?path=${encodeURIComponent(rel)}${dq}`,
      downloadUrl: `/api/file?path=${encodeURIComponent(rel)}${dq}`,
    };
  });
  previewIndex = idx;
  renderPreviewItem();
  openDialog('previewDialog');
}

window.openExternalPreview = function (items, startIndex = 0) {
  if (!items || !items.length) return;
  previewList = items;
  previewIndex = Math.max(0, Math.min(startIndex, items.length - 1));
  renderPreviewItem();
  openDialog('previewDialog');
};

$('#previewPrev').onclick = () => { if (previewIndex > 0) { previewIndex--; renderPreviewItem(); } };
$('#previewNext').onclick = () => { if (previewIndex < previewList.length - 1) { previewIndex++; renderPreviewItem(); } };
$('#previewDialog').addEventListener('close', () => { $('#previewStage').innerHTML = ''; });
document.addEventListener('keydown', e => {
  if (!$('#previewDialog').open) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); $('#previewPrev').click(); }
  if (e.key === 'ArrowRight') { e.preventDefault(); $('#previewNext').click(); }
});

/* Speed Test */
function renderSpeed() {
  const sp = state.speedtest || {};
  const running = sp.status === 'running';
  const latest = (sp.history || []).find(r => r.status === 'done') || {};
  const dlVal = running && sp.phase === 'download' && sp.live_mbps != null ? sp.live_mbps : (sp.download_mbps ?? latest.download_mbps);
  const ulVal = running && sp.phase === 'upload' && sp.live_mbps != null ? sp.live_mbps : (sp.upload_mbps ?? latest.upload_mbps);
  const pingVal = sp.latency_ms ?? sp.ping_ms ?? latest.ping_ms;
  const jitterVal = sp.jitter_ms ?? latest.jitter_ms;
  const serverName = sp.server || sp.server_name || latest.server || latest.server_name || latest.isp || '';

  $('#speedLivePanel').innerHTML = `
    <div class="speed-panel-grid">
      <div class="speed-hero-top">
        <div>
          <h3>${E(running ? `Testing (${sp.phase || 'starting'})…` : sp.installed ? 'Connection Telemetry' : 'Speedtest Engine Missing')}</h3>
          <p class="muted">${E(sp.detail || (sp.installed ? 'Direct Ookla CLI throughput check' : ''))}</p>
        </div>
        <div class="row-actions">
          ${running
            ? `<button type="button" id="speedCancelBtn" class="danger-outline">Stop Test</button>`
            : `<button type="button" id="speedStartBtn" class="primary" ${sp.installed ? '' : 'disabled'}>Run Speed Test</button>`}
        </div>
      </div>
      ${running ? `<div class="progress-bar"><span style="width:${Math.round(Number(sp.progress) || 0)}%"></span></div>` : ''}
      ${!sp.consent ? `<label class="switch-row"><input id="speedConsentCheck" type="checkbox"><span>I accept Ookla’s Speedtest CLI license, EULA, and privacy policy before running a test.</span></label>` : ''}
      <div class="speed-duo">
        <div class="speed-duo-cell">
          <span class="speed-duo-label is-dl">↓ Download</span>
          <div class="speed-duo-val"><strong>${dlVal != null ? Number(dlVal).toFixed(1) : '—'}</strong><span>Mbps</span></div>
        </div>
        <div class="speed-duo-cell">
          <span class="speed-duo-label is-ul">↑ Upload</span>
          <div class="speed-duo-val"><strong>${ulVal != null ? Number(ulVal).toFixed(1) : '—'}</strong><span>Mbps</span></div>
        </div>
      </div>
      <div class="speed-meta-strip">
        <span class="speed-meta-item">Ping <strong>${pingVal != null ? `${Number(pingVal).toFixed(1)} ms` : '—'}</strong></span>
        <span class="speed-meta-item">Jitter <strong>${jitterVal != null ? `${Number(jitterVal).toFixed(1)} ms` : '—'}</strong></span>
        ${serverName ? `<span class="speed-meta-item">Server <strong>${E(serverName)}</strong></span>` : ''}
      </div>
      ${!sp.installed ? `<div class="inline-alert warn">Install the official engine on the host: <code>sudo bash /opt/zedair/install-speedtest.sh</code></div>` : ''}
    </div>
  `;

  $('#speedStartBtn')?.addEventListener('click', e => action(async () => {
    const consent = !!sp.consent || !!$('#speedConsentCheck')?.checked;
    await api('speedtest', { action: 'start', accept_terms: consent });
    state.speedtest = { ...(state.speedtest || {}), status: 'running', phase: 'starting', consent: true };
    toast('Speed test started.', 'info');
    renderSpeed();
    refreshLater(180);
  }, { trigger: e.currentTarget, busyText: 'Starting…' }));
  $('#speedCancelBtn')?.addEventListener('click', e => action(async () => {
    await api('speedtest', { action: 'cancel' });
    toast('Stopping speed test…', 'info');
    refreshLater(140);
  }, { trigger: e.currentTarget, busyText: 'Stopping…' }));

  const hist = sp.history || [];
  const doneHist = hist.filter(h => h.status === 'done' && h.download_mbps != null);
  const avgDl = doneHist.length ? doneHist.reduce((a, b) => a + b.download_mbps, 0) / doneHist.length : null;
  const peakDl = doneHist.length ? Math.max(...doneHist.map(h => h.download_mbps)) : null;
  const avgUl = doneHist.length ? doneHist.reduce((a, b) => a + (b.upload_mbps || 0), 0) / doneHist.length : null;
  const avgPing = doneHist.length ? doneHist.reduce((a, b) => a + (b.ping_ms || 0), 0) / doneHist.length : null;

  $('#speedSummaryStats').innerHTML = `
    <div class="speed-summary-cell"><span>Avg ↓</span><strong>${avgDl != null ? avgDl.toFixed(1) : '—'}</strong><small>Mbps (${doneHist.length} runs)</small></div>
    <div class="speed-summary-cell"><span>Peak ↓</span><strong>${peakDl != null ? peakDl.toFixed(1) : '—'}</strong><small>Mbps</small></div>
    <div class="speed-summary-cell"><span>Avg ↑</span><strong>${avgUl != null ? avgUl.toFixed(1) : '—'}</strong><small>Mbps</small></div>
    <div class="speed-summary-cell"><span>Avg Ping</span><strong>${avgPing != null ? avgPing.toFixed(1) : '—'}</strong><small>ms</small></div>
  `;

  const rows = hist.filter(h => speedFilter === 'all' ? true : speedFilter === 'done' ? h.status === 'done' : h.status !== 'done');
  const totalPages = Math.max(1, Math.ceil(rows.length / speedPageSize));
  if (speedPage > totalPages) speedPage = totalPages;
  const slice = rows.slice((speedPage - 1) * speedPageSize, speedPage * speedPageSize);

  const histEl = $('#speedHistory');
  if (!slice.length) {
    histEl.innerHTML = '<div class="sub-card muted">No speed test history for this filter.</div>';
  } else {
    histEl.innerHTML = `
      <div class="table-wrap speed-history-desktop">
        <table class="data-table">
          <thead><tr><th>Date</th><th>Download</th><th>Upload</th><th>Ping</th><th>Server / Engine</th><th>Status</th></tr></thead>
          <tbody>
            ${slice.map(h => `
              <tr>
                <td>${E(appDate(h.finished || h.started))}</td>
                <td><strong>${h.download_mbps != null ? `${Number(h.download_mbps).toFixed(1)} Mbps` : '—'}</strong></td>
                <td>${h.upload_mbps != null ? `${Number(h.upload_mbps).toFixed(1)} Mbps` : '—'}</td>
                <td>${h.ping_ms != null ? `${Number(h.ping_ms).toFixed(1)} ms` : '—'}</td>
                <td>${E(h.server || h.server_name || h.isp || h.engine || 'ookla')}${h.vpn_active ? ` <span class="badge accent">${E('VPN' + (h.vpn_location ? ' · ' + h.vpn_location : ''))}</span>` : ''}</td>
                <td><span class="badge ${h.status === 'done' ? 'ok' : h.status === 'error' ? 'err' : ''}">${E(h.status || 'done')}</span></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
      <div class="speed-history-mobile">
        ${slice.map(h => `
          <div class="speed-mob-card">
            <div class="speed-mob-top">
              <span>${E(appDate(h.finished || h.started))}</span>
              <span class="badge ${h.status === 'done' ? 'ok' : h.status === 'error' ? 'err' : ''}">${E(h.status || 'done')}</span>
            </div>
            <div class="speed-mob-vals">
              <span>↓ <strong>${h.download_mbps != null ? `${Number(h.download_mbps).toFixed(1)} Mbps` : '—'}</strong></span>
              <span>↑ <strong>${h.upload_mbps != null ? `${Number(h.upload_mbps).toFixed(1)} Mbps` : '—'}</strong></span>
              <span>${h.ping_ms != null ? `${Number(h.ping_ms).toFixed(1)} ms` : '—'}</span>
            </div>
            <div class="muted" style="font-size:12px">${E(h.server || h.server_name || h.isp || h.engine || 'ookla')}${h.vpn_active ? ` · <span class="badge accent">${E('VPN' + (h.vpn_location ? ' · ' + h.vpn_location : ''))}</span>` : ''}</div>
          </div>
        `).join('')}
      </div>
    `;
  }
  $('#speedPager').hidden = totalPages <= 1;
  $('#speedPageInfo').textContent = `Page ${speedPage} of ${totalPages}`;
  $('#speedPrev').disabled = speedPage <= 1;
  $('#speedNext').disabled = speedPage >= totalPages;
}

$('#speedHoldBtn').onclick = e => toggleHoldQueue(e.currentTarget);
$$('[data-speed-filter]').forEach(b => b.onclick = () => {
  speedFilter = b.dataset.speedFilter;
  speedPage = 1;
  $$('[data-speed-filter]').forEach(x => x.classList.toggle('selected', x === b));
  renderSpeed();
});
$('#speedPrev').onclick = () => { if (speedPage > 1) { speedPage--; renderSpeed(); } };
$('#speedNext').onclick = () => { speedPage++; renderSpeed(); };

/* Tools */
function renderTools() {
  const fbReady = !!state.tools?.facebook_browser;
  const plat = $('#profilePlatform').value;
  $('#fbToolWarning').hidden = !(plat === 'facebook' && !fbReady);
  if (plat === 'facebook' && !fbReady) {
    $('#fbToolWarning').textContent = 'Facebook profile browser collector not installed. Run sudo bash /opt/zedair/install-facebook.sh on the host.';
  }
  const profileJobs = (state.jobs || []).filter(j => !!j.profile_mode);
  $('#profileJobsSummary').textContent = `${profileJobs.filter(j => j.status === 'running').length} active · ${profileJobs.length} total`;
  $('#profileJobs').innerHTML = profileJobs.length ? profileJobs.slice(0, 20).map(j => `
    <div class="job-row">
      <div class="job-main">
        <div class="job-title-line">${jobStatusBadge(j)}<span class="job-title">${E(j.name || j.url)}</span></div>
        <div class="job-meta"><span>Mode: ${E(j.profile_mode)}</span><span>${j.items || 0} saved</span><span>${E(j.detail || '')}</span></div>
      </div>
      <div class="job-controls">
        ${['paused', 'error', 'blocked'].includes(j.status) && j.profile_username ? `<button type="button" class="icon-btn act-primary" data-prof-retry="${E(j.id)}" data-limit="${j.scroll_limit || 2000}" title="Retry Depth" aria-label="Retry Depth">${svgIcon('refresh', 15)}</button>` : ''}
        <button type="button" class="icon-btn act-neutral" data-prof-detail="${E(j.id)}" title="Details" aria-label="Details">${svgIcon('info', 15)}</button>
      </div>
    </div>
  `).join('') : '<div class="sub-card muted">No profile collection jobs yet.</div>';
}

$('#profilePlatform').onchange = () => renderTools();
$('#profileForm').onsubmit = ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  return action(async () => {
    const fd = new FormData(form);
    const res = await api('profiles', {
      platform: fd.get('platform'),
      profile: String(fd.get('profile') || '').trim(),
      mode: fd.get('mode'),
      scroll_limit: Number(fd.get('scroll_limit') || 2000),
      folder: String(fd.get('folder') || '').trim(),
    });
    if (res.job) state.jobs.push(res.job);
    form.reset();
    toast(`Profile queued → ${res.destination}.`, 'success');
    renderTools();
    renderJobs(false);
    refreshLater(140);
  }, { trigger: ev.submitter || form.querySelector('button[type="submit"]'), busyText: 'Queuing…' });
};

$('#storiesForm').onsubmit = ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  return action(async () => {
    const fd = new FormData(form);
    const res = await api('instagram/stories', {
      mode: fd.get('mode'),
      profile: String(fd.get('profile') || '').trim(),
      folder: String(fd.get('folder') || '').trim(),
    });
    if (res.job) state.jobs.push(res.job);
    form.reset();
    toast(`Collection queued → ${res.destination}.`, 'success');
    renderTools();
    renderJobs(false);
    refreshLater(140);
  }, { trigger: ev.submitter || form.querySelector('button[type="submit"]'), busyText: 'Queuing…' });
};

$('#profileJobs').addEventListener('click', e => {
  const rBtn = e.target.closest('[data-prof-retry]');
  if (rBtn) {
    action(async () => {
      const val = await uiMessage('Scroll limit (10–10000) for retrying this profile feed:', {
        title: 'Retry Profile Depth', prompt: true, defaultValue: rBtn.dataset.limit || '2000', accept: 'Retry Profile',
      });
      if (val === null) return;
      await api('profiles/retry', { id: rBtn.dataset.profRetry, scroll_limit: Number(val) });
      toast('Profile queued to continue.', 'success');
      refreshLater(120);
    }, rBtn);
    return;
  }
  const dBtn = e.target.closest('[data-prof-detail]');
  if (dBtn) showDetail(dBtn.dataset.profDetail, dBtn);
});

/* Settings -> General */
function settingGroups() {
  return [
    {
      title: 'Concurrency & Bandwidth',
      items: [
        ['simultaneous_downloads', 'Simultaneous media downloads', ''],
        ['media_kib', 'Media speed cap (0 = unlimited)', ' KiB/s', true],
        ['torrent_down_kib', 'Torrent download cap (0 = unlimited)', ' KiB/s', true],
        ['torrent_up_kib', 'Torrent upload cap', ' KiB/s', true],
        ['seed_ratio', 'Target torrent seed ratio (0 = seed indefinitely)', '', true],
      ],
    },
    {
      title: 'Storage & Retry Policy',
      items: [
        ['reserve_gib', 'External Storage reserve headroom', ' GiB', true],
        ['playlist_limit', 'Max playlist items per URL', ' items', true],
        ['retry_count', 'Automatic transient retries', ' attempts', true],
        ['http_timeout', 'HTTP connection timeout', 's'],
      ],
    },
    {
      title: 'Social Pacing & Cooldowns',
      items: [
        ['instagram_gap_min', 'Instagram delay min', 's'],
        ['instagram_gap_max', 'Instagram delay max', 's'],
        ['instagram_media_min', 'Instagram post gap min', 's'],
        ['instagram_media_max', 'Instagram post gap max', 's'],
        ['instagram_cooldown_minutes', 'Instagram rate-limit wait', ' min'],
        ['threads_gap_min', 'Threads delay min', 's'],
        ['threads_gap_max', 'Threads delay max', 's'],
        ['threads_cooldown_minutes', 'Threads rate-limit wait', ' min'],
      ],
    },
    {
      title: 'Browser Extractor & Torrents',
      items: [
        ['torrent_concurrency', 'Max active torrents', ''],
        ['torrent_memory_mib', 'Transmission RAM ceiling', ' MiB'],
        ['torrent_peers_global', 'Global torrent peer limit', ' peers'],
        ['torrent_peers_per_torrent', 'Peers per torrent', ' peers'],
        ['browser_timeout', 'Browser extractor timeout', 's'],
        ['browser_settle', 'Browser media settle wait', 's'],
        ['browser_min_memory_mib', 'Min free RAM for browser launch', ' MiB'],
        ['browser_memory_wait', 'Browser memory wait timeout', 's'],
        ['browser_max_frames', 'Max inspected frames', ''],
        ['browser_candidates', 'Max network candidates', ''],
        ['refresh_attempts', 'URL refresh retry count', ''],
      ],
    },
  ];
}

function buildRangeRow(key, label, unit = '') {
  const meta = state.settings_schema?.[key] || { min: 0, max: 100, step: 1 };
  const val = state.settings?.[key] ?? meta.min;
  return `
    <div class="range-row">
      <div class="range-head">
        <label for="set-${E(key)}">${E(label)}</label>
        <div class="row-actions">
          <strong id="value-${E(key)}">${E(val)}${E(unit)}</strong>
          <button type="button" class="small-btn touch-adjust" data-adjust-range="set-${E(key)}">Adjust</button>
        </div>
      </div>
      <input id="set-${E(key)}" name="${E(key)}" type="range" min="${meta.min}" max="${meta.max}" step="${meta.step || 1}" value="${E(val)}" data-unit="${E(unit)}">
    </div>
  `;
}

function buildGeneralFormOnce() {
  if (settingsLoaded || !Object.keys(state.settings_schema || {}).length) return;
  settingsLoaded = true;
  const groupsHtml = settingGroups().map(g => `
    <div class="card panel-card stack">
      <h3>${E(g.title)}</h3>
      ${g.items.map(([k, label, unit]) => buildRangeRow(k, label, unit)).join('')}
    </div>
  `).join('');

  $('#generalSettingGroups').innerHTML = groupsHtml + `
    <div class="card panel-card stack" style="grid-column:1/-1">
      <h3>Extractor Privacy &amp; Ad Filtering</h3>
      <div class="switch-grid">
        <label class="switch-row"><input type="checkbox" name="auto_cookies"><span>Auto-attach domain cookies</span></label>
        <label class="switch-row"><input type="checkbox" name="block_trackers"><span>Block ad/tracker hosts during browser fallback</span></label>
      </div>
      <div>
        <label for="set-tracker_domains">Blocked Ad / Tracker Hostnames (comma-separated)</label>
        <input id="set-tracker_domains" name="tracker_domains" value="${E(state.settings?.tracker_domains || '')}">
      </div>
    </div>
  `;

  $('#telegramAlertRanges').innerHTML = [
    ['alert_cpu_percent', 'Critical CPU alert threshold', '%'],
    ['alert_ram_percent', 'Critical RAM alert threshold', '%'],
    ['alert_disk_percent', 'System disk usage threshold', '%'],
    ['alert_temperature_c', 'CPU temperature threshold', '°C'],
    ['alert_sustain_seconds', 'Sustain duration before firing alert', 's'],
    ['alert_cooldown_minutes', 'Alert repeat cooldown', ' min'],
  ].map(([k, l, u]) => buildRangeRow(k, l, u)).join('');

  const form = $('#settingsForm');
  form.addEventListener('change', async e => {
    const t = e.target;
    if (!t.name) return;
    if (['telegram_bot_token', 'telegram_chat_id', 'telegram_admin_id'].includes(t.name)) return;
    const val = t.type === 'checkbox' ? t.checked : t.type === 'range' ? (Number.isInteger(Number(t.step || 1)) ? parseInt(t.value, 10) : parseFloat(t.value)) : t.value;
    $('#settingsSaveStatus').innerHTML = '<span class="zdl-spin-inline" aria-hidden="true"></span> Saving…';
    if (t.type === 'checkbox') t.disabled = true;
    try {
      await api('settings', { [t.name]: val });
      state.settings = { ...(state.settings || {}), [t.name]: val };
      $('#settingsSaveStatus').textContent = 'Saved automatically';
      refreshLater(250);
    } catch (err) {
      $('#settingsSaveStatus').textContent = err.message || 'Error saving';
      toast(err.message, 'error');
    } finally {
      if (t.type === 'checkbox') t.disabled = false;
    }
  });
  form.addEventListener('input', e => {
    const t = e.target;
    if (t.type === 'range' && t.name) {
      const disp = $('#value-' + t.name);
      if (disp) disp.textContent = `${t.value}${t.dataset.unit || ''}`;
    }
  });
}

function syncGeneralSettingsValues() {
  buildGeneralFormOnce();
  const s = state.settings || {};
  $$('#settingsForm input[name]').forEach(inp => {
    if (['telegram_bot_token', 'telegram_chat_id', 'telegram_admin_id'].includes(inp.name)) {
      if (document.activeElement !== inp) inp.value = inp.name === 'telegram_bot_token' ? '' : (s[inp.name] || '');
      return;
    }
    if (document.activeElement === inp) return;
    if (inp.type === 'checkbox') inp.checked = !!s[inp.name];
    else if (s[inp.name] !== undefined) inp.value = s[inp.name];
    const disp = $('#value-' + inp.name);
    if (disp && s[inp.name] !== undefined) disp.textContent = `${s[inp.name]}${inp.dataset.unit || ''}`;
  });
  $('#telegramTokenState').textContent = s.telegram_token_set ? 'Bot token stored safely (leave blank to keep existing).' : 'No bot token stored yet.';
  const last = state.telegram_result || {};
  const box = $('#telegramStatusBox');
  if (last.errors?.length || last.warnings?.length || last.delivered?.length) {
    box.hidden = false;
    box.className = 'inline-alert ' + (last.errors?.length ? 'error' : 'ok');
    box.textContent = last.errors?.length ? last.errors.join(' · ') : `Delivered to ${last.delivered.join(', ')}${last.warnings?.length ? ' (' + last.warnings.join('; ') + ')' : ''}`;
  } else {
    box.hidden = true;
  }
  if (currentPage === 'settings' && settingsTab === 'general') loadTimezones();
}

async function loadTimezones() {
  if (timezonesLoaded || !state.authenticated) return;
  try {
    const r = await api('timezones');
    timezonesLoaded = true;
    $('#globalTimezone').innerHTML = (r.timezones || ['Asia/Kolkata', 'UTC']).map(z => `<option value="${E(z)}">${E(z)}</option>`).join('');
    $('#globalTimezone').value = appTz();
  } catch {}
}

$('#globalTimezone').onchange = e => {
  const el = e.currentTarget;
  return action(async () => {
    const tz = el.value;
    await api('settings', { timezone: tz });
    state.settings = { ...(state.settings || {}), timezone: tz };
    toast('Timezone updated.', 'success');
    refreshLater(150);
  }, el);
};

function gatherTelegramConnectionPayload() {
  return {
    telegram_bot_token: $('#telegramToken').value.trim(),
    telegram_chat_id: $('#telegramChatId').value.trim(),
    telegram_admin_id: $('#telegramAdminId').value.trim(),
  };
}

$('#settingsForm').onsubmit = ev => {
  ev.preventDefault();
  const payload = gatherTelegramConnectionPayload();
  return action(async () => {
    await api('settings', payload);
    state.settings = { ...(state.settings || {}), telegram_chat_id: payload.telegram_chat_id, telegram_admin_id: payload.telegram_admin_id, telegram_token_set: state.settings?.telegram_token_set || !!payload.telegram_bot_token };
    $('#telegramToken').value = '';
    syncGeneralSettingsValues();
    toast('Connection settings saved.', 'success');
    refreshLater(150);
  }, { trigger: ev.submitter || $('#settingsForm button[type="submit"]'), busyText: 'Saving…' });
};

$('#telegramTest').onclick = e => action(async () => {
  const payload = gatherTelegramConnectionPayload();
  await api('settings', payload);
  $('#telegramToken').value = '';
  await api('telegram/test', {});
  toast('Connection saved; test queued.', 'success');
  refreshLater(180);
}, { trigger: e.currentTarget, busyText: 'Sending…' });

$('#telegramClearToken').onclick = e => action(async () => {
  if (!await uiMessage('Clear saved Telegram bot token?', { title: 'Clear Telegram Token', accept: 'Clear Token', danger: true })) return;
  await api('settings', { clear_telegram_token: true });
  state.settings = { ...(state.settings || {}), telegram_token_set: false };
  syncGeneralSettingsValues();
  toast('Telegram bot token removed.', 'success');
  refreshLater(150);
}, { trigger: e.currentTarget, busyText: 'Clearing…' });

/* Settings -> Platforms & Cookies */
function renderPlatform() {
  $$('[data-platform]').forEach(b => b.classList.toggle('selected', b.dataset.platform === currentPlatform));
  const p = state.platforms?.[currentPlatform] || {};
  const pf = $('#platformForm');
  pf.elements.enabled.checked = p.enabled !== false;
  pf.elements.require_cookies.checked = !!p.require_cookies;
  pf.elements.videos.value = p.videos || 'best';
  pf.elements.container.value = p.container || 'mp4';
  pf.elements.folder.value = p.folder || '';

  const cStat = state.cookie_status?.[currentPlatform] || {};
  const cBadge = $('#cookieStatusBadge');
  cBadge.textContent = cStat.usable ? 'Active Session' : cStat.exists ? 'Needs Refresh' : 'No Session';
  cBadge.className = 'badge ' + (cStat.usable ? 'ok' : cStat.exists ? 'warn' : '');
  $('#sessionTokenWrap').hidden = !['instagram', 'reddit'].includes(currentPlatform);
  $('#cookieSessionLabel').innerHTML = currentPlatform === 'reddit' ? 'Reddit Session (<code>reddit_session</code>)' : 'Instagram Session (<code>sessionid</code>)';
  $('#cookieSessionId').value = '';
  $('#cookieText').value = '';

  const rapidCard = $('#rapidApiCard');
  rapidCard.hidden = currentPlatform !== 'instagram';
  const s = state.settings || {};
  const prov = s.instagram_rapidapi_provider;
  $('#rapidMode').value = s.instagram_rapidapi_mode || 'off';
  $('#rapidProvider').value = typeof prov === 'object' && prov ? (prov.endpoint || '') : (prov || '');
  $('#rapidSaveThumb').checked = !!s.instagram_rapidapi_save_thumb;
  $('#rapidApiSavedCount').textContent = `${s.instagram_rapidapi_key_count || 0} keys`;
  $('#rapidKeysSaved').textContent = (s.instagram_rapidapi_saved_keys || []).length ? 'Saved: ' + s.instagram_rapidapi_saved_keys.join(', ') : 'No RapidAPI keys saved.';
  if (typeof renderDomainRules === 'function') renderDomainRules();
}

$$('[data-platform]').forEach(b => b.onclick = () => { currentPlatform = b.dataset.platform; renderPlatform(); });

$('#platformForm').onsubmit = ev => {
  ev.preventDefault();
  const fd = new FormData(ev.currentTarget);
  const values = {
    enabled: !!fd.get('enabled'),
    require_cookies: !!fd.get('require_cookies'),
    videos: fd.get('videos'),
    container: fd.get('container'),
    folder: String(fd.get('folder') || '').trim(),
  };
  return action(async () => {
    await api('platforms', { platform: currentPlatform, values });
    state.platforms = { ...(state.platforms || {}), [currentPlatform]: values };
    renderPlatform();
    toast('Platform defaults saved.', 'success');
    refreshLater(150);
  }, { trigger: ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'), busyText: 'Saving…' });
};

$('#cookieFileInput').onchange = async e => {
  const f = e.target.files?.[0];
  if (!f) return;
  $('#cookieText').value = await f.text();
  e.target.value = '';
};

$('#sessionForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    const txt = $('#cookieText').value.trim();
    const sid = $('#cookieSessionId').value.trim();
    if (!txt && !sid) { toast('Paste cookies.txt or enter a session token.', 'warning'); return; }
    const payload = { slot: currentPlatform };
    if (txt) payload.cookies_txt = txt;
    if (sid) payload.fields = currentPlatform === 'reddit' ? { reddit_session: sid } : { sessionid: sid };
    await api('cookies', payload);
    state.cookie_status = { ...(state.cookie_status || {}), [currentPlatform]: { usable: true, exists: true } };
    renderPlatform();
    toast(`Saved ${currentPlatform} cookies.`, 'success');
    refreshLater(150);
  }, { trigger: ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'), busyText: 'Saving…' });
};

$('#deleteCookieBtn').onclick = e => action(async () => {
  if (!await uiMessage(`Clear saved cookies for ${currentPlatform}?`, { title: 'Clear Cookies', accept: 'Clear', danger: true })) return;
  await api('cookies', { slot: currentPlatform, delete: true });
  state.cookie_status = { ...(state.cookie_status || {}), [currentPlatform]: { usable: false, exists: false } };
  renderPlatform();
  toast(`Cleared ${currentPlatform} cookies.`, 'success');
  refreshLater(150);
}, { trigger: e.currentTarget, busyText: 'Clearing…' });

$('#saveRapidApiBtn').onclick = e => action(async () => {
  const rawProv = $('#rapidProvider').value.trim();
  const prevProv = state.settings?.instagram_rapidapi_provider;
  let provPayload;
  if (!rawProv) {
    provPayload = {};
  } else if (rawProv.startsWith('{')) {
    provPayload = JSON.parse(rawProv);
  } else {
    const base = (typeof prevProv === 'object' && prevProv) ? { ...prevProv } : {};
    base.endpoint = rawProv.startsWith('https://') ? rawProv : `https://${rawProv}`;
    provPayload = base;
  }
  await api('settings', {
    instagram_rapidapi_mode: $('#rapidMode').value,
    instagram_rapidapi_provider: provPayload,
    instagram_rapidapi_save_thumb: $('#rapidSaveThumb').checked,
    instagram_rapidapi_keys: $('#rapidKeys').value,
  });
  $('#rapidKeys').value = '';
  toast('Instagram RapidAPI configuration saved.', 'success');
  refreshLater(140);
}, { trigger: e.currentTarget, busyText: 'Saving…' });

$('#clearRapidApiBtn').onclick = e => action(async () => {
  if (!await uiMessage('Remove all stored RapidAPI keys?', { title: 'Clear API Keys', accept: 'Clear Keys', danger: true })) return;
  await api('settings', { clear_rapidapi_keys: true });
  state.settings = { ...(state.settings || {}), instagram_rapidapi_key_count: 0, instagram_rapidapi_saved_keys: [] };
  renderPlatform();
  toast('RapidAPI keys cleared.', 'success');
  refreshLater(140);
}, { trigger: e.currentTarget, busyText: 'Clearing…' });

/* Settings -> Storage, Account, About */
let detectedDisks = [];

async function loadDrivesData() {
  try {
    const res = await api('drives');
    state.drives = res;
    detectedDisks = res.detected || [];
    renderMultiDrivePanel();
  } catch (err) {
    toast(err.message || 'Could not inspect drives', 'error');
  }
}

function renderMultiDrivePanel() {
  const info = state.drives || { drives: [], default_drive: 'primary', drive_failover: true, drive_priority: [] };
  const list = info.drives || [];
  const policyEl = $('#drivePolicyPanel');
  const cardsEl = $('#configuredDrivesList');
  if (policyEl && list.length) {
    policyEl.innerHTML = `
      <div>
        <label for="defaultDriveSelect">Default Write Drive</label>
        <select id="defaultDriveSelect" class="control">
          ${list.map(d => `<option value="${E(d.id)}" ${d.id === info.default_drive ? 'selected' : ''}>${E(d.label)}${d.ready ? ` (${bytes(d.free)} free)` : ' (Offline)'}</option>`).join('')}
        </select>
      </div>
      <div>
        <label class="switch-row"><input id="driveFailoverCheck" type="checkbox" ${info.drive_failover ? 'checked' : ''}><span>Auto-failover to next drive when full or offline</span></label>
      </div>
      <div>
        <button id="saveDrivePolicyBtn" type="button" class="primary">Save Policy</button>
      </div>
    `;
  }
  if (cardsEl) {
    cardsEl.innerHTML = list.length ? list.map((d, idx) => {
      const usedPct = d.total ? Math.min(100, Math.round((d.used / d.total) * 100)) : 0;
      const badgeCls = !d.ready ? 'err' : !d.enabled ? '' : d.full ? 'warn' : 'ok';
      const badgeText = !d.ready ? 'Offline' : !d.enabled ? 'Disabled' : d.full ? 'Full (Overflow)' : d.is_default ? 'Default · Ready' : 'Ready';
      return `
        <div class="drive-card" data-drive-card="${E(d.id)}">
          <div class="drive-card-head">
            <div class="drive-card-title">
              <strong>#${idx + 1} ${E(d.label)}</strong>
              <span class="badge ${badgeCls}">${E(badgeText)}</span>
            </div>
            <div class="drive-card-actions">
              ${!d.is_default ? `<button type="button" class="small-btn" data-drive-default="${E(d.id)}">Set Default</button>` : ''}
              ${list.length > 1 ? `<button type="button" class="small-btn" data-drive-up="${E(d.id)}" ${idx === 0 ? 'disabled' : ''}>↑</button><button type="button" class="small-btn" data-drive-down="${E(d.id)}" ${idx === list.length - 1 ? 'disabled' : ''}>↓</button>` : ''}
              ${!d.is_default ? `<button type="button" class="small-btn" data-drive-toggle="${E(d.id)}" data-enabled="${d.enabled ? '1' : '0'}">${d.enabled ? 'Disable' : 'Enable'}</button>` : ''}
              <button type="button" class="small-btn" data-drive-rename="${E(d.id)}" data-label="${E(d.label)}">Rename</button>
            </div>
          </div>
          <div class="disk-track"><i style="width:${usedPct}%"></i></div>
          <div class="drive-card-meta">
            <span>${d.ready ? `${bytes(d.free)} free of ${bytes(d.total)} (${usedPct}% used)` : (d.reason || 'Not mounted')}</span>
            <span>Mount: <code>${E(d.mount)}</code></span>
            ${d.uuid ? `<span>UUID: <code>${E(d.uuid)}</code></span>` : ''}
          </div>
        </div>
      `;
    }).join('') : '<div class="muted">No drives registered.</div>';
  }
  const detEl = $('#detectedDrivesList');
  $('#detectedDrivesCount').textContent = String(detectedDisks.length);
  if (detEl) {
    detEl.innerHTML = detectedDisks.length ? detectedDisks.map(dev => {
      const cmd = `sudo /opt/zedair/manage-drives.sh add --uuid "${dev.uuid}" --fstype "${dev.fstype}" --label "${(dev.label || dev.model || 'Extra Drive').replace(/"/g, '')}"`;
      return `
        <div class="sub-card stack">
          <div class="drive-card-head">
            <strong>${E(dev.name)} · ${E(bytes(dev.size))} (${E(dev.fstype.toUpperCase())})</strong>
            <span class="badge ${dev.already_managed ? 'ok' : ''}">${dev.already_managed ? `Managed (${E(dev.configured_id || 'active')})` : 'Available to Add'}</span>
          </div>
          <div class="drive-card-meta">
            <span>UUID: <code>${E(dev.uuid)}</code></span>
            ${dev.label ? `<span>Label: ${E(dev.label)}</span>` : ''}
            ${dev.model ? `<span>Model: ${E(dev.model)}</span>` : ''}
          </div>
          ${!dev.already_managed ? `<div class="stream-url-row"><code class="copyable" data-copy-text="${E(cmd)}" data-copy-label="Mount command copied.">${E(cmd)}</code></div>` : ''}
        </div>
      `;
    }).join('') : '<div class="muted">No external disks reported by lsblk. Connect an exFAT or ext4 drive and click Scan Connected Disks.</div>';
  }
}

$('#refreshDrivesBtn')?.addEventListener('click', e => withBusy({ trigger: e.currentTarget, busyText: 'Scanning…' }, () => loadDrivesData()));
$('#multiDriveCard')?.addEventListener('click', e => {
  const policyBtn = e.target.closest('#saveDrivePolicyBtn');
  if (policyBtn) {
    action(async () => {
      const dd = $('#defaultDriveSelect').value;
      const fo = $('#driveFailoverCheck').checked;
      state.drives = await api('drives/settings', { default_drive: dd, drive_failover: fo });
      renderOverview();
      renderStoragePanel();
      refreshLater(150);
      toast('Drive policy saved.', 'success');
    }, { trigger: policyBtn, busyText: 'Saving…' });
    return;
  }
  const defBtn = e.target.closest('[data-drive-default]');
  if (defBtn) {
    action(async () => {
      state.drives = await api('drives/settings', { default_drive: defBtn.dataset.driveDefault });
      renderOverview();
      renderStoragePanel();
      refreshLater(150);
      toast('Default write drive updated.', 'success');
    }, defBtn);
    return;
  }
  const moveBtn = e.target.closest('[data-drive-up],[data-drive-down]');
  if (moveBtn) {
    action(async () => {
      const prio = [...(state.drives?.drive_priority || (state.drives?.drives || []).map(d => d.id))];
      const id = moveBtn.dataset.driveUp || moveBtn.dataset.driveDown;
      const idx = prio.indexOf(id);
      const swapIdx = moveBtn.dataset.driveUp ? idx - 1 : idx + 1;
      if (idx < 0 || swapIdx < 0 || swapIdx >= prio.length) return;
      [prio[idx], prio[swapIdx]] = [prio[swapIdx], prio[idx]];
      state.drives = await api('drives/settings', { drive_priority: prio });
      renderMultiDrivePanel();
      toast('Failover priority updated.', 'success');
    }, moveBtn);
    return;
  }
  const togBtn = e.target.closest('[data-drive-toggle]');
  if (togBtn) {
    action(async () => {
      const id = togBtn.dataset.driveToggle;
      const next = togBtn.dataset.enabled !== '1';
      state.drives = await api('drives/settings', { drive_prefs: { [id]: { enabled: next } } });
      renderOverview();
      renderStoragePanel();
      refreshLater(150);
      toast(next ? 'Drive enabled.' : 'Drive disabled.', 'success');
    }, togBtn);
    return;
  }
  const renBtn = e.target.closest('[data-drive-rename]');
  if (renBtn) {
    action(async () => {
      const nextLabel = await uiMessage('Enter a display name for this drive:', { title: 'Rename Drive', accept: 'Save', prompt: true, defaultValue: renBtn.dataset.label || '' });
      if (typeof nextLabel !== 'string' || !nextLabel.trim()) return;
      state.drives = await api('drives/settings', { drive_prefs: { [renBtn.dataset.driveRename]: { label: nextLabel.trim() } } });
      renderOverview();
      renderStoragePanel();
      refreshLater(150);
      toast('Drive label updated.', 'success');
    }, renBtn);
  }
});

function renderStoragePanel() {
  const s = state.storage || {};
  const pct = s.total ? Math.round(100 * (s.total - s.free) / s.total) : 0;
  $('#storageDetailCard').innerHTML = `
    <div class="tools-grid">
      <div class="about-kv"><span>Status</span><strong class="${s.ready ? 'ok' : ''}">${E(s.ready ? (s.failover_active ? 'Failover Active' : 'Mounted & Ready') : (s.reason || 'Unavailable'))}</strong></div>
      <div class="about-kv"><span>Capacity</span><strong>${s.total ? `${bytes(s.free)} free of ${bytes(s.total)} (${pct}% used)` : '—'}</strong></div>
      <div class="about-kv copyable" data-copy-text="${E(s.mount || '')}" data-copy-label="Mount point copied." title="Tap to copy"><span>Primary Mount Point</span><strong>${E(s.mount || '—')}</strong></div>
      <div class="about-kv copyable" data-copy-text="${E(s.root || '')}" data-copy-label="Media root copied." title="Tap to copy"><span>Active Media Root</span><strong>${E(s.root || '—')}</strong></div>
    </div>
  `;
  renderMultiDrivePanel();
}

function renderAbout() {
  const a = state.about || {};
  const ver = state.version || a.version || '3.4.1';
  $('#appVersion').textContent = 'v' + ver;
  const engines = Object.entries(state.engine_versions || {}).map(([k, v]) => `${k} ${v}`).join(' · ');
  $('#aboutGrid').innerHTML = `
    <div class="about-kv"><span>Application</span><strong>ZDL (v${E(ver)})</strong></div>
    <div class="about-kv"><span>Semantic Version</span><strong>Major ${a.semver?.major ?? 3} · Minor ${a.semver?.minor ?? 4} · Patch ${a.semver?.patch ?? 1}</strong></div>
    <div class="about-kv"><span>Service Uptime</span><strong>${eta(state.uptime)}</strong></div>
    <div class="about-kv"><span>Python Runtime</span><strong>${E(a.python || '—')}</strong></div>
    <div class="about-kv copyable" data-copy-text="${E(a.app_dir || '/opt/zedair')}" title="Tap to copy"><span>App Directory</span><strong>${E(a.app_dir || '/opt/zedair')}</strong></div>
    <div class="about-kv copyable" data-copy-text="${E(a.state_dir || '/var/lib/zedair')}" title="Tap to copy"><span>State Directory</span><strong>${E(a.state_dir || '/var/lib/zedair')}</strong></div>
    <div class="about-kv copyable" data-copy-text="${E(a.storage_root || state.storage?.root || '')}" title="Tap to copy"><span>External Storage Root</span><strong>${E(a.storage_root || state.storage?.root || '—')}</strong></div>
    <div class="about-kv"><span>Core Engines</span><strong>${E(engines || '—')}</strong></div>
  `;
}

$('#passwordForm').onsubmit = ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  return action(async () => {
    const fd = new FormData(form);
    const old = String(fd.get('old') || '');
    const password = String(fd.get('password') || '');
    const confirm = String(fd.get('confirm') || '');
    if (password !== confirm) { toast('New passwords do not match.', 'warning'); return; }
    await api('password', { old, password });
    form.reset();
    state.authenticated = false;
    initialStateReady = false;
    initialLoadFailed = false;
    initRetryAttempt = 0;
    clearTimeout(retryInitTimer);
    retryInitTimer = null;
    setConnectionStatus(true);
    updateAuthScreen();
    toast('Password changed. Sign in with your new password.', 'success');
  }, { trigger: ev.submitter || form.querySelector('button[type="submit"]'), busyText: 'Updating…' });
};

/* State & Fast Progress Loops */
function refreshIntervalMs() {
  if (document.hidden) return 15000;
  const activeJobs = (state.jobs || []).some(j => j.status === 'running' || j.status === 'queued' || j.status === 'retry');
  if (activeJobs || currentPage === 'queue' || currentPage === 'torrents') return 2500;
  return 5000;
}

function scheduleNextRefresh() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    await refresh();
    scheduleNextRefresh();
  }, refreshIntervalMs());
}

function scheduleNextFast() {
  clearTimeout(fastTimer);
  fastTimer = setTimeout(async () => {
    await pollFastProgress();
    scheduleNextFast();
  }, 900);
}

function refreshLater(delayMs = 150) {
  clearTimeout(refreshLaterTimer);
  refreshLaterTimer = setTimeout(() => {
    refresh({ force: true }).finally(() => scheduleNextRefresh());
  }, Math.max(20, Number(delayMs) || 120));
}

window.refreshLater = refreshLater;

async function refresh(opts = {}) {
  if (!state.authenticated) return;
  if (refreshPromise) {
    if (opts.force) {
      if (!forceRefreshPromise) {
        forceRefreshPromise = refreshPromise.catch(() => {}).then(() => {
          forceRefreshPromise = null;
          return refresh();
        });
      }
      return forceRefreshPromise;
    }
    return refreshPromise;
  }
  refreshPromise = (async () => {
    try {
      const snap = await api('state');
      pollFails = 0;
      initRetryAttempt = 0;
      lastRefreshOkAt = Date.now();
      clearTimeout(retryInitTimer);
      retryInitTimer = null;
      setConnectionStatus(true);
      Object.assign(state, snap);
      const firstReady = !initialStateReady;
      const clearedFailure = initialLoadFailed;
      if (firstReady || clearedFailure) {
        initialStateReady = true;
        initialLoadFailed = false;
        updateAuthScreen();
      }
      renderOverview();
      renderJobs(false);
      if (currentPage === 'torrents' || firstReady) renderTorrents();
      if ((currentPage === 'settings' && settingsTab === 'general') || !settingsLoaded) syncGeneralSettingsValues();
      if (currentPage === 'speed') renderSpeed();
      if (currentPage === 'tools') renderTools();
      if (currentPage === 'settings' && settingsTab === 'storage') renderStoragePanel();
      if (currentPage === 'settings' && settingsTab === 'platforms' && typeof renderDomainRules === 'function') renderDomainRules();
      if (currentPage === 'settings' && settingsTab === 'engines' && typeof updateEnginePluginBadges === 'function') updateEnginePluginBadges();
      if (currentPage === 'settings' && settingsTab === 'vpn' && typeof pollVpnView === 'function') pollVpnView();
      if (currentPage === 'settings' && settingsTab === 'about') renderAbout();
      if (typeof pollTasks === 'function') pollTasks();
    } catch (err) {
      pollFails++;
      const detail = err?.message || 'Unable to reach server.';
      if (!initialStateReady && state.authenticated) {
        const firstFailure = !initialLoadFailed;
        initialLoadFailed = true;
        updateAuthScreen();
        setConnectionStatus(false, detail);
        renderOverview();
        renderJobs(false);
        if (firstFailure) toast(`Cannot load ZDL state: ${detail}. Controls remain available.`, 'error');
        if (!retryInitTimer) {
          initRetryAttempt = Math.min(5, initRetryAttempt + 1);
          const delayMs = Math.min(12000, 1000 * Math.pow(2, initRetryAttempt - 1));
          retryInitTimer = setTimeout(() => { retryInitTimer = null; refresh(); }, delayMs);
        }
      } else if (pollFails >= 2) {
        setConnectionStatus(false, detail);
      }
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

async function pollFastProgress() {
  if (!state.authenticated || document.hidden || fastInFlight) return;
  const hasRunning = (state.jobs || []).some(j => j.status === 'running');
  if (!hasRunning) return;
  fastInFlight = true;
  try {
    const res = await api('progress');
    for (const live of res.jobs || []) {
      const target = state.jobs.find(j => j.id === live.id);
      if (target) Object.assign(target, live);
    }
    renderJobs(true);
    renderOverview();
  } catch {}
  finally {
    fastInFlight = false;
  }
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && state.authenticated && Date.now() - lastRefreshOkAt > 2500) {
    refresh().then(scheduleNextRefresh);
  }
});

async function boot() {
  hydrateIcons();
  applyTheme(darkMode);
  syncBrowserExplorerPos(false);
  attachFolderCombo($('#dlFolder'), $('#folderSuggestionsMenu'), { getDrive: () => $('#dlDrive')?.value || '' });
  attachFolderCombo($('#ruleFolder'), $('#ruleFolderMenu'), { getDrive: () => $('#ruleDrive')?.value || '' });
  attachFolderCombo($('#torrentFolder'), $('#torrentForm .folder-menu'), { getDrive: () => $('#torrentDrive')?.value || '' });
  attachFolderCombo($('#organizeFolder'), $('#organizeForm .folder-menu'), { getDrive: () => ($('#organizeDriveWrap')?.hidden ? currentDrive : $('#organizeDrive')?.value) || currentDrive });
  attachFolderCombo($('#profileFolder'), $('#profileForm .folder-menu'));
  attachFolderCombo($('#storiesFolder'), $('#storiesForm .folder-menu'));

  const tryAuth = async () => {
    try {
      const a = await api('auth');
      pollFails = 0;
      setConnectionStatus(true);
      state.setup = !!a.setup;
      state.authenticated = !!a.authenticated;
      state.csrf = a.csrf || '';
      updateAuthScreen();
      if (state.authenticated) await refresh();
    } catch (err) {
      toast(err.message || 'Connecting to server…', 'warning');
      setTimeout(tryAuth, 2000);
    }
  };
  await tryAuth();
  scheduleNextRefresh();
  scheduleNextFast();
}

boot();
