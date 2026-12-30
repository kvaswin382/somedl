'use strict';

let downloadStep = 0;
let folderEdited = false;

function renderQueuePolicies() {
  const tp = state.threads_policy || {};
  const ip = state.instagram_policy || {};
  for (const [lane, p] of [['instagram', ip], ['threads', tp]]) {
    const notice = $('#' + lane + 'QueueNotice');
    const limited = (Number(p.cooldown_until) || 0) > Date.now() / 1000;
    notice.hidden = queueLane !== lane || (!p.review && !limited);
    notice.textContent = p.review
      ? `${lane === 'instagram' ? 'Instagram' : 'Threads'}: account verification required.`
      : limited
        ? `${lane === 'instagram' ? 'Instagram' : 'Threads'}: rate limited until ${appDate(p.cooldown_until)}.`
        : '';
  }
  $('#instagramResume').hidden = queueLane !== 'instagram' || !ip.review;
  $('#threadsResume').hidden = queueLane !== 'threads' || !tp.review;
}

$('#pauseWaiting').onclick = e => action(async () => {
  const r = await api('jobs/pause-waiting', { lane: queueLane });
  for (const j of state.jobs || []) {
    if ((j.queue_lane || 'base') === queueLane && (j.status === 'queued' || j.status === 'blocked') && !j.attempts) j.status = 'paused';
  }
  toast(`${r.count} fresh downloads paused.`, 'info');
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, e.currentTarget);

$('#clearWaiting').onclick = e => action(async () => {
  if (!await uiMessage('Clear all waiting entries in this lane? Files stay untouched on External Storage.', { title: 'Clear waiting downloads', accept: 'Clear Waiting', danger: true })) return;
  const r = await api('jobs/clear-waiting', { lane: queueLane, confirm: true });
  state.jobs = (state.jobs || []).filter(j => !((j.queue_lane || 'base') === queueLane && (j.status === 'queued' || j.status === 'blocked') && !j.attempts));
  toast(`${r.count} waiting item(s) cleared. Files kept.`, 'success');
  renderJobs(false);
  renderOverview();
  refreshLater(140);
}, e.currentTarget);

$('#pauseRetrying').onclick = e => tabAction('pause', e.currentTarget);
$('#clearTab').onclick = e => tabAction('remove', e.currentTarget);

function tabAction(operation, triggerEl = null) {
  action(async () => {
    const tab = filter;
    if (operation === 'remove' && !await uiMessage(`Clear all entries in ${tab === 'done' ? 'Finished' : tab === 'error' ? 'Attention' : tab}, in this queue across all pages? Files stay untouched on External Storage.`, { title: 'Clear queue entries', accept: 'Clear All', danger: true })) return;
    const r = await api('jobs/tab-action', { tab, lane: queueLane, action: operation, confirm: operation === 'remove' });
    if (operation === 'remove') {
      state.jobs = (state.jobs || []).filter(j => !((j.queue_lane || 'base') === queueLane && matchesFilter(j, tab)));
    } else if (operation === 'pause') {
      for (const j of state.jobs || []) {
        if ((j.queue_lane || 'base') === queueLane && matchesFilter(j, tab)) j.status = 'paused';
      }
    }
    toast(`${r.count} entries updated. Files kept.`, 'success');
    renderJobs(false);
    renderOverview();
    refreshLater(140);
  }, triggerEl);
}

$('#instagramResume').onclick = e => action(async () => {
  if (!await uiMessage('Resume after verifying your Instagram account? Rate-limit delays remain.', { title: 'Resume Instagram', accept: 'Account verified' })) return;
  await api('instagram/resume', { confirm: true });
  state.instagram_policy = { ...(state.instagram_policy || {}), review: false };
  toast('Instagram hold cleared.', 'success');
  renderQueuePolicies();
  refreshLater(120);
}, e.currentTarget);

$('#threadsResume').onclick = e => action(async () => {
  if (!await uiMessage('Resume after verifying your Threads account? Rate-limit delays remain.', { title: 'Resume Threads', accept: 'Account verified' })) return;
  await api('threads/resume', { confirm: true });
  state.threads_policy = { ...(state.threads_policy || {}), review: false };
  toast('Threads hold cleared.', 'success');
  renderQueuePolicies();
  refreshLater(120);
}, e.currentTarget);

function setDownloadStep(step) {
  if (step === 1 && !cleanLinks($('#downloadForm [name=urls]').value).length) {
    toast('Add at least one valid URL first.', 'warning');
    return;
  }
  downloadStep = step;
  $$('[data-download-panel]').forEach(e => { e.hidden = Number(e.dataset.downloadPanel) !== step; });
  $$('[data-download-step]').forEach(e => e.classList.toggle('selected', Number(e.dataset.downloadStep) === step));
  $('#downloadBack').hidden = step === 0;
  syncDownloadFooterActions();
}

function platformKeyForHost(host) {
  const h = String(host || '').toLowerCase().replace(/^www\./, '');
  const map = [
    ['youtube', ['youtube.com', 'youtu.be']],
    ['instagram', ['instagram.com']],
    ['facebook', ['facebook.com', 'fb.watch']],
    ['reddit', ['reddit.com', 'redd.it']],
    ['x', ['x.com', 'twitter.com']],
    ['threads', ['threads.net', 'threads.com']],
  ];
  for (const [key, domains] of map) {
    if (domains.some(d => h === d || h.endsWith('.' + d))) return key;
  }
  return 'other';
}

function suggestedPlatform(url) {
  const host = new URL(url).hostname.toLowerCase().replace(/^www\./, '');
  const names = {
    'instagram.com': 'Instagram', 'youtube.com': 'YouTube', 'youtu.be': 'YouTube',
    'facebook.com': 'Facebook', 'fb.watch': 'Facebook', 'threads.net': 'Threads',
    'threads.com': 'Threads', 'reddit.com': 'Reddit', 'redd.it': 'Reddit',
    'x.com': 'X', 'twitter.com': 'X', 'tiktok.com': 'TikTok',
  };
  for (const [domain, name] of Object.entries(names)) {
    if (host === domain || host.endsWith('.' + domain)) return name;
  }
  const parts = host.split('.');
  const label = parts.at(-2) === 'co' || parts.at(-2) === 'com' ? parts.at(-3) : parts.at(-2) || parts[0];
  return (label || 'Other').replace(/^./, s => s.toUpperCase());
}

function matchPresetForUrl(url) {
  let host = '';
  try { host = new URL(url).hostname.toLowerCase().replace(/^www\./, ''); } catch { return { hasPreset: false, folder: '', drive: '', matched: '', source: 'none' }; }
  const rules = state.folder_rules || [];
  let bestRule = null;
  let bestDom = '';
  for (const r of rules) {
    for (const d of r.domains || []) {
      if ((host === d || host.endsWith('.' + d)) && d.length > bestDom.length) {
        bestRule = r;
        bestDom = d;
      }
    }
  }
  if (bestRule) {
    return {
      hasPreset: true,
      folder: bestRule.folder,
      drive: bestRule.drive || '',
      matched: bestDom,
      source: 'rule',
      label: bestRule.name || bestRule.folder,
    };
  }
  const platKey = platformKeyForHost(host);
  const platFolder = String(state.platforms?.[platKey]?.folder || '').trim();
  if (platFolder) {
    return {
      hasPreset: true,
      folder: platFolder,
      drive: '',
      matched: platKey,
      source: 'platform',
      label: platKey.charAt(0).toUpperCase() + platKey.slice(1),
    };
  }
  return {
    hasPreset: false,
    folder: '',
    drive: '',
    matched: host,
    source: 'none',
    suggestion: suggestedPlatform(url),
  };
}

let downloadAllPresets = false;

function canQueueFromStepZero() {
  const links = cleanLinks($('#downloadForm [name=urls]').value);
  return links.length > 0 && (downloadAllPresets || folderEdited);
}

function syncDownloadFooterActions() {
  const nextBtn = $('#downloadNext');
  const submitBtn = $('#downloadSubmit');
  if (!nextBtn || !submitBtn) return;
  if (downloadStep === 1) {
    nextBtn.hidden = true;
    submitBtn.hidden = false;
    return;
  }
  const links = cleanLinks($('#downloadForm [name=urls]').value);
  const readyStepZero = links.length > 0 && (downloadAllPresets || folderEdited);
  submitBtn.hidden = !readyStepZero;
  nextBtn.hidden = false;
  if (readyStepZero) {
    nextBtn.textContent = 'Folder & Options';
    nextBtn.classList.remove('primary');
  } else {
    nextBtn.textContent = links.length ? 'Select Folder →' : 'Next';
    nextBtn.classList.add('primary');
  }
}

function evaluateDownloadRouting() {
  const links = cleanLinks($('#downloadForm [name=urls]').value);
  const banner = $('#dlRoutingBanner');
  if (!banner) return;
  if (!links.length) {
    downloadAllPresets = false;
    banner.hidden = true;
    if (!folderEdited) $('#downloadForm [name=folder]').value = '';
    syncDownloadFooterActions();
    return;
  }
  const results = links.map(matchPresetForUrl);
  downloadAllPresets = results.every(r => r.hasPreset);
  const uniqueFolders = [...new Set(results.map(r => r.folder).filter(Boolean))];
  const uniqueDrives = [...new Set(results.map(r => r.drive).filter(Boolean))];
  const missingHosts = [...new Set(results.filter(r => !r.hasPreset).map(r => r.matched).filter(Boolean))];

  if (!folderEdited) {
    if (downloadAllPresets) {
      $('#downloadForm [name=folder]').value = uniqueFolders.length === 1 ? uniqueFolders[0] : '';
      if ($('#dlDrive')) {
        $('#dlDrive').value = uniqueDrives.length === 1 ? uniqueDrives[0] : '';
      }
    } else {
      const suggestions = new Set(links.map(suggestedPlatform));
      $('#downloadForm [name=folder]').value = suggestions.size === 1 ? [...suggestions][0] : '';
    }
  }

  banner.hidden = false;
  if (downloadAllPresets) {
    banner.className = 'routing-banner is-preset stack';
    $('#dlRoutingBadge').className = 'badge ok';
    $('#dlRoutingBadge').textContent = 'Preset Ready';
    if (uniqueFolders.length === 1) {
      const firstRule = results.find(r => r.source === 'rule');
      const srcNote = firstRule
        ? `Domain preset (${results.map(r => r.matched).filter((v, i, a) => a.indexOf(v) === i).join(', ')})`
        : `Platform default (${results[0].label})`;
      const drvNote = uniqueDrives.length === 1 && typeof driveLabelById === 'function' ? ` · Drive: ${driveLabelById(uniqueDrives[0])}` : '';
      $('#dlRoutingTitle').textContent = `Folder: ${uniqueFolders[0]}`;
      $('#dlRoutingSub').textContent = `${srcNote}${drvNote} — ready to queue directly from Step 1.`;
    } else {
      $('#dlRoutingTitle').textContent = `Auto-routed to ${uniqueFolders.length} preset folders`;
      $('#dlRoutingSub').textContent = `${uniqueFolders.join(', ')} — ready to queue directly from Step 1.`;
    }
    $('#dlOptInBtn').textContent = 'Customize';
  } else {
    banner.className = 'routing-banner is-missing stack';
    $('#dlRoutingBadge').className = 'badge warn';
    $('#dlRoutingBadge').textContent = 'Step 2 Needed';
    const hostList = missingHosts.slice(0, 2).join(', ') + (missingHosts.length > 2 ? ` +${missingHosts.length - 2}` : '');
    $('#dlRoutingTitle').textContent = `No preset folder for ${hostList || 'this domain'}`;
    $('#dlRoutingSub').textContent = 'Click Next / Select Folder to choose destination folder & options (or add a rule in Settings → Platforms).';
    $('#dlOptInBtn').textContent = 'Select Folder →';
  }
  syncDownloadFooterActions();
}

$$('[data-download-step]').forEach(b => b.onclick = () => setDownloadStep(Number(b.dataset.downloadStep)));
$('#downloadNext').onclick = () => setDownloadStep(1);
$('#dlOptInBtn')?.addEventListener('click', () => setDownloadStep(1));
$('#downloadBack').onclick = () => setDownloadStep(0);

$('#downloadForm').addEventListener('submit', event => {
  if (downloadStep === 0 && !canQueueFromStepZero()) {
    event.preventDefault();
    event.stopImmediatePropagation();
    setDownloadStep(1);
  }
}, true);

$('#downloadForm [name=urls]').addEventListener('input', evaluateDownloadRouting);

$('#downloadForm [name=folder]').addEventListener('input', e => {
  if (e.isTrusted) {
    folderEdited = true;
    syncDownloadFooterActions();
  }
});

$('#downloadForm').addEventListener('reset', () => {
  folderEdited = false;
  downloadAllPresets = false;
  setDownloadStep(0);
  evaluateDownloadRouting();
});

// Require explicit Adjust mode before touch dragging a slider so page scrolling never alters settings.
let lastPointerType = 'mouse';
document.addEventListener('pointerdown', event => {
  lastPointerType = event.pointerType;
  const field = event.target;
  if (field.type !== 'range' || event.pointerType !== 'touch') return;
  field._touchBefore = field.value;
  if (!field.dataset.adjusting) event.preventDefault();
}, true);

for (const type of ['input', 'change']) {
  document.addEventListener(type, event => {
    const field = event.target;
    if (field.type === 'range' && lastPointerType === 'touch' && !field.dataset.adjusting) {
      if (field._touchBefore !== undefined) field.value = field._touchBefore;
      event.stopImmediatePropagation();
      event.preventDefault();
    }
  }, true);
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-adjust-range]');
  if (!button) return;
  const field = document.getElementById(button.dataset.adjustRange);
  if (!field) return;
  if (field.dataset.adjusting) {
    delete field.dataset.adjusting;
    button.textContent = 'Adjust';
  } else {
    field.dataset.adjusting = '1';
    button.textContent = 'Done';
    field.focus();
  }
});

document.addEventListener('click', event => {
  const button = event.target.closest('[data-torrent-tab]');
  if (!button) return;
  const trackers = button.dataset.torrentTab === 'trackers';
  const filesForm = $('#torrentFilesForm');
  const trackersPane = $('.torrent-trackers');
  if (filesForm) filesForm.hidden = trackers;
  if (trackersPane) trackersPane.hidden = !trackers;
  $$('[data-torrent-tab]').forEach(b => b.classList.toggle('selected', b === button));
});
