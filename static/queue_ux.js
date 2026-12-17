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

$('#pauseWaiting').onclick = () => action(async () => {
  const r = await api('jobs/pause-waiting', { lane: queueLane });
  toast(`${r.count} fresh downloads paused.`, 'info');
  await refresh();
});

$('#clearWaiting').onclick = () => action(async () => {
  if (!await uiMessage('Clear all waiting entries in this lane? Files stay untouched on External Storage.', { title: 'Clear waiting downloads', accept: 'Clear Waiting', danger: true })) return;
  const r = await api('jobs/clear-waiting', { lane: queueLane, confirm: true });
  toast(`${r.count} waiting item(s) cleared. Files kept.`, 'success');
  await refresh();
});

$('#pauseRetrying').onclick = () => tabAction('pause');
$('#clearTab').onclick = () => tabAction('remove');

function tabAction(operation) {
  action(async () => {
    const tab = filter;
    if (operation === 'remove' && !await uiMessage(`Clear all entries in ${tab === 'done' ? 'Finished' : tab === 'error' ? 'Attention' : tab}, in this queue across all pages? Files stay untouched on External Storage.`, { title: 'Clear queue entries', accept: 'Clear All', danger: true })) return;
    const r = await api('jobs/tab-action', { tab, lane: queueLane, action: operation, confirm: operation === 'remove' });
    toast(`${r.count} entries updated. Files kept.`, 'success');
    await refresh();
  });
}

$('#instagramResume').onclick = () => action(async () => {
  if (!await uiMessage('Resume after verifying your Instagram account? Rate-limit delays remain.', { title: 'Resume Instagram', accept: 'Account verified' })) return;
  await api('instagram/resume', { confirm: true });
  toast('Instagram hold cleared.', 'success');
  await refresh();
});

$('#threadsResume').onclick = () => action(async () => {
  if (!await uiMessage('Resume after verifying your Threads account? Rate-limit delays remain.', { title: 'Resume Threads', accept: 'Account verified' })) return;
  await api('threads/resume', { confirm: true });
  toast('Threads hold cleared.', 'success');
  await refresh();
});

function setDownloadStep(step) {
  if (step === 1 && !cleanLinks($('#downloadForm [name=urls]').value).length) {
    toast('Add at least one valid URL first.', 'warning');
    return;
  }
  downloadStep = step;
  $$('[data-download-panel]').forEach(e => { e.hidden = Number(e.dataset.downloadPanel) !== step; });
  $$('[data-download-step]').forEach(e => e.classList.toggle('selected', Number(e.dataset.downloadStep) === step));
  $('#downloadNext').hidden = step === 1;
  $('#downloadBack').hidden = step === 0;
  $('#downloadSubmit').hidden = step === 0;
}

$$('[data-download-step]').forEach(b => b.onclick = () => setDownloadStep(Number(b.dataset.downloadStep)));
$('#downloadNext').onclick = () => setDownloadStep(1);
$('#downloadBack').onclick = () => setDownloadStep(0);

$('#downloadForm').addEventListener('submit', event => {
  if (downloadStep === 0) {
    event.preventDefault();
    event.stopImmediatePropagation();
    setDownloadStep(1);
  }
}, true);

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

$('#downloadForm [name=urls]').addEventListener('input', () => {
  if (folderEdited) return;
  const links = cleanLinks($('#downloadForm [name=urls]').value);
  const names = new Set(links.map(suggestedPlatform));
  $('#downloadForm [name=folder]').value = names.size === 1 ? [...names][0] : '';
});

$('#downloadForm [name=folder]').addEventListener('input', e => {
  if (e.isTrusted) folderEdited = true;
});

$('#downloadForm').addEventListener('reset', () => {
  folderEdited = false;
  setDownloadStep(0);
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
