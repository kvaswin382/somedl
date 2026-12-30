'use strict';

let remotesList = [];
let remotesPending = [];
let remotesSeq = 0;
let providersCache = [];
let streamingState = { running: false, urls: {}, addresses: ['0.0.0.0'], settings: {} };
let cloudBrowsePath = '';
let remotePickerCtx = null;
let wizardState = { name: '', resuming: false };
let showThumbTasks = false;
let activityBefore = null;
let activityCat = 'all';
let procScope = 'all';
let processesCache = [];
let pluginInputMode = 'file';
let engineTab = 'engines';
let pluginFilter = 'all';
let pluginSearchTerm = '';
let pluginsCache = [];
let domainRuleEditId = '';

function cronValue(prefix) {
  const repeat = $(`#${prefix}Repeat`)?.value || 'daily';
  if (repeat === 'custom') return ($(`#${prefix}Cron`)?.value || '').trim();
  const [hh, mm] = ($(`#${prefix}Time`)?.value || '03:00').split(':').map(n => parseInt(n, 10) || 0);
  if (repeat === 'weekly') return `${mm} ${hh} * * ${$(`#${prefix}Weekday`)?.value || '0'}`;
  if (repeat === 'monthly') return `${mm} ${hh} ${$(`#${prefix}Monthday`)?.value || '1'} * *`;
  return `${mm} ${hh} * * *`;
}

function hydrateScheduleForm(prefix, sched) {
  const form = $(`#${prefix}Form`);
  if (!form || !sched) return;
  if (form.elements.enabled) form.elements.enabled.checked = !!sched.enabled;
  if (sched.cron) {
    $(`#${prefix}Cron`).value = sched.cron;
    const parts = sched.cron.trim().split(/\s+/);
    if (parts.length === 5 && /^\d+$/.test(parts[0]) && /^\d+$/.test(parts[1])) {
      const hh = String(Number(parts[1])).padStart(2, '0');
      const mm = String(Number(parts[0])).padStart(2, '0');
      $(`#${prefix}Time`).value = `${hh}:${mm}`;
      if (parts[2] === '*' && parts[3] === '*' && parts[4] === '*') $(`#${prefix}Repeat`).value = 'daily';
      else if (parts[2] === '*' && parts[3] === '*' && /^\d$/.test(parts[4])) {
        $(`#${prefix}Repeat`).value = 'weekly';
        $(`#${prefix}Weekday`).value = parts[4];
      } else if (/^\d+$/.test(parts[2]) && parts[3] === '*' && parts[4] === '*') {
        $(`#${prefix}Repeat`).value = 'monthly';
        $(`#${prefix}Monthday`).value = parts[2];
      } else {
        $(`#${prefix}Repeat`).value = 'custom';
      }
    } else {
      $(`#${prefix}Repeat`).value = 'custom';
    }
  }
  syncScheduleFields(prefix);
}

function syncScheduleFields(prefix) {
  const repeat = $(`#${prefix}Repeat`)?.value || 'daily';
  const wk = $(`#${prefix}WeekdayWrap`), dy = $(`#${prefix}DayWrap`), tm = $(`#${prefix}TimeWrap`), cr = $(`#${prefix}CronWrap`);
  if (wk) wk.hidden = repeat !== 'weekly';
  if (dy) dy.hidden = repeat !== 'monthly';
  if (tm) tm.hidden = repeat === 'custom';
  if (cr) cr.hidden = repeat !== 'custom';
}

/* Rclone & Backups */
function showCloudTab(tab) {
  $$('[data-cloud-tab]').forEach(b => b.classList.toggle('selected', b.dataset.cloudTab === tab));
  $$('[data-cloud-panel]').forEach(p => { p.hidden = p.dataset.cloudPanel !== tab; });
  if (tab === 'files') loadCloudFiles();
  if (tab === 'streaming') loadStreaming();
}

$$('[data-cloud-tab]').forEach(b => b.onclick = () => showCloudTab(b.dataset.cloudTab));

function populateRemoteSelects() {
  const opts = remotesList.length
    ? remotesList.map(r => `<option value="${E(r)}">${E(r)}</option>`).join('')
    : '<option value="">No remotes configured</option>';
  ['#backupRemote', '#remoteDlSelect', '#cloudBrowseRemote', '#streamRemote', '#cloudTargetRemote'].forEach(sel => {
    const el = $(sel);
    if (!el) return;
    const prev = el.value;
    el.innerHTML = opts;
    if (prev && remotesList.includes(prev)) el.value = prev;
    else if (remotesList.length) el.value = remotesList[0];
  });
  const noRemotes = remotesList.length === 0;
  $('#remoteDownloadEmpty').hidden = !noRemotes;
  $('#remoteDownloadForm button[type=submit]').disabled = noRemotes;
  $('#backupNow').disabled = noRemotes;
  $('#saveBackupSchedule').disabled = noRemotes;
}

function renderRemotesList() {
  const box = $('#remoteList');
  if (!remotesList.length) {
    box.innerHTML = '<div class="sub-card muted">No rclone remotes configured yet. Add or import an rclone.conf file above.</div>';
    return;
  }
  box.innerHTML = remotesList.map(name => {
    const pending = remotesPending.includes(name);
    return `
      <div class="job-row">
        <div class="job-main">
          <div class="job-title-line">
            <span class="badge ${pending ? 'warn' : 'ok'}">${pending ? 'Incomplete' : 'Ready'}</span>
            <strong>${E(name)}</strong>
          </div>
        </div>
        <div class="job-controls">
          ${pending ? `<button type="button" class="small-btn primary" data-resume-remote="${E(name)}">Resume Setup</button>` : ''}
          <button type="button" class="small-btn" data-explore-remote="${E(name)}">Browse</button>
          <button type="button" class="small-btn danger-outline" data-del-remote="${E(name)}">Remove</button>
        </div>
      </div>
    `;
  }).join('');
}

async function loadCloud() {
  if (!state.authenticated) return;
  const seq = ++remotesSeq;
  try {
    const r = await api('remotes');
    if (seq !== remotesSeq) return;
    remotesList = r.remotes || [];
    remotesPending = r.pending || [];
    populateRemoteSelects();
    renderRemotesList();
  } catch (err) {
    if (seq === remotesSeq) $('#remoteList').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
  }
  loadSchedulesAndHistory();
}

async function loadSchedulesAndHistory() {
  try {
    const [scheds, bhist] = await Promise.all([api('schedules'), api('backups')]);
    if (scheds.backup) {
      const b = scheds.backup;
      const bf = $('#backupForm');
      if (b.remote && remotesList.includes(b.remote)) bf.elements.remote.value = b.remote;
      if (b.path !== undefined) bf.elements.path.value = b.path;
      if (b.scope) bf.elements.scope.value = b.scope;
      if (b.archive_format) bf.elements.archive_format.value = b.archive_format;
      if (b.compression_level) bf.elements.compression_level.value = b.compression_level;
      if (b.days) bf.elements.days.value = b.days;
      hydrateScheduleForm('backup', b);
      syncBackupFormUi();
    }
    if (scheds.reboot) hydrateScheduleForm('reboot', scheds.reboot);

    const bh = bhist.backups || [];
    $('#backupHistory').innerHTML = bh.length ? bh.map(row => `
      <div class="job-row">
        <div class="job-main">
          <strong>${E(row.remote)}:${E(row.path)}</strong>
          <span class="muted">${E(appDate(row.created))}</span>
        </div>
      </div>
    `).join('') : '<div class="sub-card muted">No completed backups recorded yet.</div>';
  } catch {}
}

function syncBackupFormUi() {
  const mode = $('#backupMode').value;
  const scope = $('#backupScope').value;
  const fmt = $('#backupFormat').value;
  $('#backupSchedule').hidden = mode !== 'scheduled';
  $('#backupNow').hidden = mode === 'scheduled';
  $('#backupSelectedBox').hidden = scope !== 'selected';
  $('#backupPasswordFields').hidden = fmt !== '7z';
  $('#backupCompression').disabled = fmt === 'tar';
}

$('#backupMode').onchange = syncBackupFormUi;
$('#backupScope').onchange = syncBackupFormUi;
$('#backupFormat').onchange = syncBackupFormUi;
$('#backupRepeat').onchange = () => syncScheduleFields('backup');
$('#rebootRepeat').onchange = () => syncScheduleFields('reboot');

$('#backupPickBtn').onclick = e => action(async () => {
  const res = await api('folders?path=');
  const picker = $('#backupPicker');
  const entries = res.entries || [];
  picker.innerHTML = entries.length ? entries.map(ent => `
    <label class="check-label"><input type="checkbox" name="backup_selected" value="${E(ent.name)}"><span>${E(ent.directory ? '📁 ' : '')}${E(ent.name)}</span></label>
  `).join('') : '<div class="muted">External Storage root is empty.</div>';
}, { trigger: e.currentTarget, busyText: 'Loading…' });

function gatherBackupPayload() {
  const bf = $('#backupForm');
  const fmt = bf.elements.archive_format.value;
  const scope = bf.elements.scope.value;
  const p1 = bf.elements.archive_password.value;
  const p2 = bf.elements.archive_password_confirm.value;
  if (fmt === '7z' && p1 && p1 !== p2) throw new Error('Backup passwords do not match');
  const selected = $$('#backupPicker [name=backup_selected]:checked').map(c => c.value);
  return {
    remote: bf.elements.remote.value,
    path: bf.elements.path.value.trim(),
    scope,
    selected: scope === 'selected' ? selected : [],
    days: Number(bf.elements.days.value || 30),
    archive_format: fmt,
    compression_level: Number(bf.elements.compression_level.value || 1),
    password: fmt === '7z' ? p1 : '',
  };
}

$('#backupNow').onclick = e => action(async () => {
  const payload = gatherBackupPayload();
  const r = await api('backups/start', payload);
  $('#backupForm [name=archive_password]').value = '';
  $('#backupForm [name=archive_password_confirm]').value = '';
  toast('One-time backup queued.', 'success');
  await pollTasks();
  return r;
}, { trigger: e.currentTarget, busyText: 'Starting…' });

$('#backupForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    const payload = gatherBackupPayload();
    await api('schedules', {
      kind: 'backup',
      enabled: !!$('#backupForm [name=enabled]').checked,
      cron: cronValue('backup'),
      ...payload,
    });
    $('#backupForm [name=archive_password]').value = '';
    $('#backupForm [name=archive_password_confirm]').value = '';
    toast('Backup schedule saved.', 'success');
  }, { trigger: ev.submitter || $('#saveBackupSchedule'), busyText: 'Saving…' });
};

$('#backupTasks')?.addEventListener('click', e => {
  const stopBtn = e.target.closest('[data-stop-task]');
  if (!stopBtn) return;
  action(async () => {
    await api('tasks/stop', { id: stopBtn.dataset.stopTask, kind: 'backup' });
    toast('Backup stop requested.', 'info');
    await pollTasks();
  }, { trigger: stopBtn, busyText: 'Stopping…' });
});

/* Task Polling Across Backups, Storage, Thumbnails */
async function pollTasks() {
  if (!state.authenticated) return;
  try {
    const r = await api('tasks');
    const tasks = r.tasks || [];
    const backupTasks = tasks.filter(t => t.kind === 'backup');
    const thumbTasks = tasks.filter(t => t.kind === 'thumbnails');
    const storageTasks = tasks.filter(t => ['duplicate-delete', 'cleaner-delete'].includes(t.kind));

    const bt = $('#backupTasks');
    if (bt) {
      bt.innerHTML = backupTasks.map(t => `
        <div class="sub-card stack">
          <div class="section-head">
            <strong>Backup · ${E(t.status === 'running' ? 'Running' : t.status)}</strong>
            ${t.status === 'running' || t.status === 'queued' ? `<button type="button" class="small-btn danger-outline" data-stop-task="${E(t.id)}">Stop</button>` : ''}
          </div>
          ${t.progress != null ? `<div class="progress-bar" role="progressbar" aria-valuenow="${Math.max(0, Math.min(100, Math.round(t.progress)))}" aria-valuemin="0" aria-valuemax="100"><span style="width:${Math.max(0, Math.min(100, Math.round(t.progress)))}%"></span></div>` : ''}
          <div class="muted">${E(t.detail || '')}${t.bytes ? ` · ${bytes(t.bytes)}` : ''}${t.speed ? ` · ${rate(t.speed)}` : ''}</div>
        </div>
      `).join('');
    }

    const tt = $('#thumbnailTasks');
    if (tt) {
      tt.hidden = !showThumbTasks;
      tt.innerHTML = thumbTasks.length ? thumbTasks.map(t => `
        <div class="sub-card"><strong>Thumbnails · ${E(t.status)}</strong> <span class="muted">${E(t.detail || '')}</span></div>
      `).join('') : '<div class="sub-card muted">No active thumbnail tasks.</div>';
    }

    const st = $('#storageTasks');
    if (st) {
      st.innerHTML = storageTasks.map(t => `
        <div class="sub-card stack">
          <div class="section-head"><strong>Cleanup · ${E(t.status)}</strong></div>
          <div class="progress-bar" role="progressbar" aria-valuenow="${t.status === 'done' ? 100 : Math.max(0, Math.min(100, Math.round(Number(t.progress) || 0)))}" aria-valuemin="0" aria-valuemax="100"><span style="width:${t.status === 'done' ? 100 : Math.max(0, Math.min(100, Math.round(Number(t.progress) || 0)))}%"></span></div>
          <div class="muted">${E(t.detail || '')}${t.result?.removed != null ? ` (${t.result.removed} removed)` : ''}</div>
        </div>
      `).join('');
    }
  } catch {}
}

$('#thumbnailQueueLabel')?.addEventListener('click', () => {
  showThumbTasks = !showThumbTasks;
  $('#thumbnailTasks').hidden = !showThumbTasks;
  pollTasks();
});

$('#thumbnailScan')?.addEventListener('click', e => action(async () => {
  await api('thumbnails/scan', {});
  toast('Thumbnail scan queued.', 'info');
  await pollTasks();
}, { trigger: e.currentTarget, busyText: 'Scanning…' }));

/* Remote Wizard & Manager */
async function ensureProviders(filterTerm = '') {
  if (!providersCache.length) {
    const r = await api('remotes/providers');
    providersCache = r.providers || [];
  }
  const sel = $('#remoteProvider');
  const prev = sel.value;
  const term = filterTerm.trim().toLowerCase();
  const list = term
    ? providersCache.filter(p => p.name.toLowerCase().includes(term) || p.description.toLowerCase().includes(term))
    : providersCache;
  sel.innerHTML = list.map(p => `<option value="${E(p.name)}">${E(p.name)} — ${E(p.description)}</option>`).join('');
  if (prev && list.some(p => p.name === prev)) sel.value = prev;
}

$('#remoteProviderSearch').addEventListener('input', e => ensureProviders(e.target.value));

async function startRemoteWizard(defaultProvider = '') {
  wizardState = { name: '', resuming: false };
  $('#remoteWizardTitle').textContent = defaultProvider === 'crypt' ? 'Add encrypted remote' : 'Add rclone remote';
  $('#remoteSetupStart').hidden = false;
  $('#remoteQuestionBox').hidden = true;
  $('#remoteQuestionBox').innerHTML = '';
  $('#remoteSetupName').value = '';
  $('#remoteProviderSearch').value = '';
  if (!providersCache.length) {
    $('#remoteProvider').innerHTML = '<option value="">Loading providers…</option>';
  }
  openDialog('remoteConfigDialog');
  await ensureProviders('');
  if (defaultProvider && providersCache.some(p => p.name === defaultProvider)) $('#remoteProvider').value = defaultProvider;
}

$('#newRemote').onclick = e => action(() => startRemoteWizard(''), e.currentTarget);
$('#newCryptRemote').onclick = e => action(() => startRemoteWizard('crypt'), e.currentTarget);
$('#refreshRemotes').onclick = e => withBusy({ trigger: e.currentTarget, busyText: 'Refreshing…' }, () => loadCloud());
$('#importRemote').onclick = () => openDialog('remoteImportDialog');

$('#remoteImportForm').onsubmit = ev => {
  ev.preventDefault();
  const form = ev.currentTarget;
  return action(async () => {
    const file = $('#importFile').files?.[0];
    if (!file) { toast('Select an rclone config file first.', 'warning'); return; }
    const content = await file.text();
    const password = $('#importPass').value;
    const r = await api('remotes/import', { content, password });
    form.reset();
    closeDialog($('#remoteImportDialog'));
    toast(`Imported ${r.added?.length || 0} remote(s).`, 'success');
    await loadCloud();
  }, { trigger: ev.submitter || form.querySelector('button[type="submit"]'), busyText: 'Importing…' });
};

function renderWizardStep(res) {
  if (res.done) {
    closeDialog($('#remoteConfigDialog'));
    toast(`Remote "${res.name}" configured.`, 'success');
    loadCloud();
    return;
  }
  $('#remoteSetupStart').hidden = true;
  const box = $('#remoteQuestionBox');
  box.hidden = false;
  const opt = res.option || {};
  const examples = opt.Examples || [];
  box.innerHTML = `
    <p><strong>${E(opt.Name || 'Option')}</strong></p>
    <p class="muted">${E(opt.Help || '')}</p>
    ${res.error ? `<div class="inline-alert error">${E(res.error)}</div>` : ''}
    <div>
      <label for="wizardAnswer">Value</label>
      <input id="wizardAnswer" name="answer" type="${opt.IsPassword ? 'password' : 'text'}" value="${E(opt.DefaultStr || '')}" autocomplete="off">
    </div>
    ${examples.length ? `<div class="row-actions">${examples.slice(0, 6).map(ex => `<button type="button" class="small-btn" data-wiz-ex="${E(ex.Value)}">${E(ex.Help || ex.Value)}</button>`).join('')}</div>` : ''}
  `;
  $$('[data-wiz-ex]', box).forEach(b => b.onclick = () => { $('#wizardAnswer').value = b.dataset.wizEx; });
}

$('#remoteConfigForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    if (!$('#remoteSetupStart').hidden) {
      wizardState.name = $('#remoteSetupName').value.trim();
      const res = await api('remotes/configure', { action: 'start', name: wizardState.name, provider: $('#remoteProvider').value });
      renderWizardStep(res);
    } else {
      const answer = $('#wizardAnswer')?.value || '';
      const res = await api('remotes/configure', { action: 'answer', name: wizardState.name, answer });
      renderWizardStep(res);
    }
  }, { trigger: ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'), busyText: 'Submitting…' });
};

$('#remoteList').addEventListener('click', e => {
  const resBtn = e.target.closest('[data-resume-remote]');
  if (resBtn) {
    action(async () => {
      wizardState.name = resBtn.dataset.resumeRemote;
      const r = await api('remotes/configure', { action: 'resume', name: wizardState.name });
      $('#remoteWizardTitle').textContent = `Resume ${wizardState.name}`;
      renderWizardStep(r);
      openDialog('remoteConfigDialog');
    }, resBtn);
    return;
  }
  const expBtn = e.target.closest('[data-explore-remote]');
  if (expBtn) {
    $('#cloudBrowseRemote').value = expBtn.dataset.exploreRemote;
    cloudBrowsePath = '';
    showCloudTab('files');
    return;
  }
  const delBtn = e.target.closest('[data-del-remote]');
  if (delBtn) {
    const name = delBtn.dataset.delRemote;
    action(async () => {
      if (!await uiMessage(`Remove remote "${name}" from ZDL rclone configuration? Cloud files remain untouched.`, { title: 'Remove Remote', accept: 'Remove', danger: true })) return;
      await api('remotes/delete', { remote: name, confirm: true });
      toast(`Removed remote "${name}".`, 'success');
      await loadCloud();
    }, { trigger: delBtn, busyText: 'Removing…' });
  }
});

/* Remote Folder Picker Modal */
async function openRemotePicker(remote, startPath, onSelect) {
  remotePickerCtx = { remote, path: startPath || '', onSelect };
  openDialog('remoteDialog');
  await refreshRemotePicker();
}

async function refreshRemotePicker() {
  if (!remotePickerCtx) return;
  const { remote, path } = remotePickerCtx;
  $('#remoteLocation').textContent = `${remote}:/${path}`;
  $('#remoteFolders').innerHTML = '<div class="muted">Loading folders…</div>';
  try {
    const r = await api(`remotes/browse?remote=${encodeURIComponent(remote)}&path=${encodeURIComponent(path)}`);
    const folders = r.folders || [];
    $('#remoteFolders').innerHTML = folders.length
      ? folders.map(f => `<button type="button" class="folder-opt" data-remote-folder="${E(f)}">${svgIcon('folder', 15)}<span>${E(f)}</span></button>`).join('')
      : '<div class="sub-card muted">No subfolders inside this directory.</div>';
  } catch (err) {
    $('#remoteFolders').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
  }
}

$('#remoteFolders').addEventListener('click', e => {
  const btn = e.target.closest('[data-remote-folder]');
  if (!btn || !remotePickerCtx) return;
  const sub = btn.dataset.remoteFolder;
  remotePickerCtx.path = remotePickerCtx.path ? `${remotePickerCtx.path}/${sub}` : sub;
  refreshRemotePicker();
});

$('#remoteUp').onclick = e => withBusy(e.currentTarget, () => {
  if (!remotePickerCtx || !remotePickerCtx.path) return;
  const parts = remotePickerCtx.path.split('/');
  parts.pop();
  remotePickerCtx.path = parts.join('/');
  return refreshRemotePicker();
});

$('#remoteMkdir').onclick = e => action(async () => {
  if (!remotePickerCtx) return;
  const name = await uiMessage('New remote folder name:', { title: 'Create Remote Folder', prompt: true, accept: 'Create' });
  if (!name || !name.trim()) return;
  const full = remotePickerCtx.path ? `${remotePickerCtx.path}/${name.trim()}` : name.trim();
  await api('remotes/mkdir', { remote: remotePickerCtx.remote, path: full });
  await refreshRemotePicker();
}, { trigger: e.currentTarget, busyText: 'Creating…' });

$('#remoteChoose').onclick = () => {
  if (!remotePickerCtx) return;
  const cb = remotePickerCtx.onSelect;
  const chosen = remotePickerCtx.path;
  closeDialog($('#remoteDialog'));
  if (cb) cb(chosen);
};

$('#backupBrowse').onclick = () => openRemotePicker($('#backupRemote').value, $('#backupPath').value, p => { $('#backupPath').value = p; });
$('#remoteDownloadBrowse').onclick = () => openRemotePicker($('#remoteDlSelect').value, $('#remoteDlPath').value, p => { $('#remoteDlPath').value = p; });
$('#cloudCopyBrowse').onclick = () => openRemotePicker($('#cloudTargetRemote').value, '', p => {
  const srcName = ($('#cloudCopySource').textContent.split(':').pop() || '').split('/').pop();
  $('#cloudTargetPath').value = p ? `${p}/${srcName}` : srcName;
});

/* Cloud File Browser & Copy */
let cloudFilesCache = [];
let cloudAbortCtrl = null;
async function loadCloudFiles(triggerEl = null) {
  const remote = $('#cloudBrowseRemote').value;
  if (!remote) { $('#cloudFiles').innerHTML = '<div class="sub-card muted">Add a remote first.</div>'; return; }
  if (cloudAbortCtrl) { try { cloudAbortCtrl.abort(); } catch {} }
  cloudAbortCtrl = new AbortController();
  $('#cloudPathBadge').textContent = `${remote}:/${cloudBrowsePath}`;
  $('#cloudFiles').classList.add('is-loading');
  return withBusy(triggerEl, async () => {
    try {
      const [r, st] = await Promise.all([
        api(`remotes/files?remote=${encodeURIComponent(remote)}&path=${encodeURIComponent(cloudBrowsePath)}`, null, { signal: cloudAbortCtrl.signal }),
        api('remotes/serve', null, { signal: cloudAbortCtrl.signal }).catch(() => streamingState),
      ]);
      streamingState = st || streamingState;
      cloudFilesCache = r.entries || [];
      renderCloudFiles();
    } catch (err) {
      if (!err?.aborted) $('#cloudFiles').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    } finally {
      $('#cloudFiles').classList.remove('is-loading');
    }
  });
}

function renderCloudFiles() {
  const remote = $('#cloudBrowseRemote').value;
  const term = ($('#cloudSearch').value || '').trim().toLowerCase();
  const entries = cloudFilesCache.filter(e => !term || e.name.toLowerCase().includes(term));
  const box = $('#cloudFiles');
  if (!entries.length) {
    box.innerHTML = `<div class="sub-card muted">${term ? 'No matching remote files.' : 'This remote folder is empty.'}</div>`;
    return;
  }
  const httpBase = streamingState?.running && streamingState?.settings?.remote === remote && streamingState?.urls?.http ? streamingState.urls.http.replace(/\/$/, '') : '';
  box.innerHTML = entries.map(e => {
    const fullPath = cloudBrowsePath ? `${cloudBrowsePath}/${e.name}` : e.name;
    const streamHref = !e.directory && httpBase ? `${httpBase}/${fullPath.split('/').map(encodeURIComponent).join('/')}` : '';
    return `
      <div class="job-row">
        <div class="job-main">
          <div class="job-title-line">
            <span>${svgIcon(e.directory ? 'folder' : 'file', 16)}</span>
            ${e.directory
              ? `<button type="button" class="crumb-btn" data-cloud-enter="${E(fullPath)}"><strong>${E(e.name)}</strong></button>`
              : streamHref
                ? `<a href="${E(streamHref)}" target="_blank" rel="noopener"><strong>${E(e.name)}</strong></a>`
                : `<strong>${E(e.name)}</strong>`}
          </div>
          <span class="muted">${e.directory ? 'Folder' : bytes(e.size)}</span>
        </div>
        <div class="job-controls">
          <button type="button" class="small-btn" data-cloud-copy="${E(fullPath)}" data-dir="${e.directory ? '1' : '0'}">Copy To…</button>
        </div>
      </div>
    `;
  }).join('');
}

$('#cloudBrowseRemote').onchange = e => { cloudBrowsePath = ''; loadCloudFiles(e.currentTarget); };
$('#cloudRefresh').onclick = e => loadCloudFiles(e.currentTarget);
$('#cloudSearch').addEventListener('input', renderCloudFiles);
$('#cloudUp').onclick = e => {
  if (!cloudBrowsePath) return;
  const parts = cloudBrowsePath.split('/'); parts.pop();
  cloudBrowsePath = parts.join('/');
  loadCloudFiles(e.currentTarget);
};
$('#cloudMkdir').onclick = e => action(async () => {
  const remote = $('#cloudBrowseRemote').value;
  if (!remote) return;
  const name = await uiMessage('New folder name:', { title: 'Create Remote Folder', prompt: true, accept: 'Create' });
  if (!name || !name.trim()) return;
  const path = cloudBrowsePath ? `${cloudBrowsePath}/${name.trim()}` : name.trim();
  await api('remotes/mkdir', { remote, path });
  await loadCloudFiles();
}, { trigger: e.currentTarget, busyText: 'Creating…' });

$('#cloudFiles').addEventListener('click', e => {
  const enter = e.target.closest('[data-cloud-enter]');
  if (enter) { cloudBrowsePath = enter.dataset.cloudEnter; loadCloudFiles(enter); return; }
  const copy = e.target.closest('[data-cloud-copy]');
  if (copy) {
    const remote = $('#cloudBrowseRemote').value;
    const p = copy.dataset.cloudCopy;
    $('#cloudCopySource').textContent = `${remote}:${p}`;
    $('#cloudTargetRemote').value = remote;
    $('#cloudTargetPath').value = p;
    $('#cloudCopyForm').dataset.srcRemote = remote;
    $('#cloudCopyForm').dataset.srcPath = p;
    $('#cloudCopyForm').dataset.srcDir = copy.dataset.dir;
    openDialog('cloudCopyDialog');
  }
});

$('#cloudCopyForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    const f = ev.currentTarget;
    await api('remotes/copy', {
      remote: f.dataset.srcRemote,
      path: f.dataset.srcPath,
      directory: f.dataset.srcDir === '1',
      target_remote: $('#cloudTargetRemote').value,
      target_path: $('#cloudTargetPath').value.trim(),
    });
    closeDialog($('#cloudCopyDialog'));
    toast('Server-side remote copy queued.', 'success');
  }, { trigger: ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'), busyText: 'Queuing…' });
};

/* Cloud Downloads */
$('#remoteDlUrls').addEventListener('input', e => {
  const links = cleanLinks(e.target.value);
  $('#remoteLinkCount').textContent = `${links.length} link${links.length === 1 ? '' : 's'}`;
});

$('#remoteDownloadForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    const fd = new FormData(ev.currentTarget);
    const urls = cleanLinks(fd.get('urls'));
    if (!urls.length) { toast('Paste at least one valid URL.', 'warning'); return; }
    const r = await api('jobs', {
      urls,
      remote: fd.get('remote'),
      remote_path: String(fd.get('remote_path') || '').trim(),
      quality: fd.get('quality'),
      container: fd.get('container'),
    });
    if (Array.isArray(r.jobs) && r.jobs.length) {
      const existingIds = new Set((state.jobs || []).map(j => j.id));
      for (const job of r.jobs) {
        if (!existingIds.has(job.id)) state.jobs.push(job);
      }
      renderJobs(false);
      renderOverview();
    }
    $('#remoteDownloadResult').textContent = `${r.ids.length} cloud download(s) queued.`;
    $('#remoteDlUrls').value = '';
    $('#remoteLinkCount').textContent = '0 links';
    refreshLater(140);
  }, { trigger: ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'), busyText: 'Queuing…' });
};

/* Streaming Server */
function syncStreamPortFields() {
  const proto = $('#streamProto').value;
  $('#streamHttpPort').disabled = !['http', 'both', 'all'].includes(proto);
  $('#streamWebdavPort').disabled = !['webdav', 'both', 'all'].includes(proto);
  $('#streamFtpPort').disabled = !['ftp', 'all'].includes(proto);
}

$('#streamProto').onchange = syncStreamPortFields;
$('#streamBuffer').addEventListener('input', e => { $('#streamBufferLabel').textContent = `${e.target.value} MiB`; });

function renderStreamingState(r) {
  streamingState = r;
  const addrSel = $('#streamAddress');
  const prevAddr = addrSel.value;
  addrSel.innerHTML = (r.addresses || ['0.0.0.0']).map(a => `<option value="${E(a)}">${E(a)}</option>`).join('');
  if (prevAddr && (r.addresses || []).includes(prevAddr)) addrSel.value = prevAddr;
  else addrSel.value = '0.0.0.0';

  const saved = r.settings || {};
  if (saved.remote && remotesList.includes(saved.remote)) $('#streamRemote').value = saved.remote;
  if (saved.path !== undefined) $('#streamPath').value = saved.path;
  if (saved.protocol) $('#streamProto').value = saved.protocol;
  if (saved.http_port) $('#streamHttpPort').value = saved.http_port;
  if (saved.webdav_port) $('#streamWebdavPort').value = saved.webdav_port;
  if (saved.ftp_port) $('#streamFtpPort').value = saved.ftp_port;
  if (saved.username) $('#streamUsername').value = saved.username;
  if (saved.buffer_mib) {
    $('#streamBuffer').value = saved.buffer_mib;
    $('#streamBufferLabel').textContent = `${saved.buffer_mib} MiB`;
  }
  syncStreamPortFields();

  const status = $('#streamStatus');
  if (!r.running) {
    status.innerHTML = `<strong>Stopped</strong> ${r.error ? `<span class="inline-alert error">${E(r.error)}</span>` : '<span class="muted">LAN read-only HTTP/WebDAV/FTP streaming server</span>'}`;
    return;
  }
  const proto = saved.protocol || 'both';
  const ports = [];
  if (['http', 'both', 'all'].includes(proto)) ports.push(`HTTP ${saved.http_port || 8090}`);
  if (['webdav', 'both', 'all'].includes(proto)) ports.push(`WebDAV ${saved.webdav_port || 8091}`);
  if (['ftp', 'all'].includes(proto)) ports.push(`FTP ${saved.ftp_port || 2121} · Passive FTP 8110–8129`);
  const labels = { http: 'HTTP', webdav: 'WebDAV', ftp: 'FTP' };
  const urls = Object.entries(r.urls || {}).map(([k, v]) => `<div class="stream-url-row"><strong>${E(labels[k] || k.toUpperCase())}</strong> <code class="copyable" data-copy-text="${E(v)}" data-copy-label="Stream URL copied." title="Tap to copy URL">${E(v)}</code> <button type="button" class="icon-btn act-neutral" data-copy-text="${E(v)}" data-copy-label="Stream URL copied." title="Copy URL" aria-label="Copy URL">${svgIcon('copy', 14)}</button></div>`).join('');
  status.innerHTML = `
    <div class="stack">
      <div class="section-head"><strong class="badge ok">Running</strong><span class="muted">User: ${E(saved.username || '')} · ${E(ports.join(' · ') || 'Passive FTP 8110–8129')}</span></div>
      ${urls}
      <div class="muted">Open HTTP or WebDAV links in VLC Media Player, Kodi, or your browser.</div>
    </div>
  `;
}

async function loadStreaming() {
  try {
    const r = await api('remotes/serve');
    renderStreamingState(r);
  } catch (err) {
    $('#streamStatus').textContent = err.message;
  }
}

$('#startRemoteServer').onclick = e => action(async () => {
  const f = $('#streamForm');
  const payload = {
    action: 'start',
    remote: f.elements.remote.value,
    path: f.elements.path.value.trim(),
    address: f.elements.address.value,
    protocol: f.elements.protocol.value,
    http_port: Number(f.elements.http_port.value || 8090),
    webdav_port: Number(f.elements.webdav_port.value || 8091),
    ftp_port: Number(f.elements.ftp_port.value || 2121),
    buffer_mib: Number(f.elements.buffer_mib.value || 64),
    username: f.elements.username.value.trim(),
    password: f.elements.password.value,
  };
  const r = await api('remotes/serve', payload);
  f.elements.password.value = '';
  renderStreamingState(r);
  toast('Streaming server started.', 'success');
}, { trigger: e.currentTarget, busyText: 'Starting…' });

$('#stopRemoteServer').onclick = e => action(async () => {
  const r = await api('remotes/serve', { action: 'stop' });
  renderStreamingState(r);
  toast('Streaming server stopped.', 'info');
}, { trigger: e.currentTarget, busyText: 'Stopping…' });

/* Usage Analytics */
async function loadUsage(triggerEl = null, userTriggered = false) {
  const period = $('#usagePeriod').value;
  $('#usageRange').hidden = period !== 'custom';
  let q = `usage?period=${encodeURIComponent(period)}`;
  if (period === 'custom') {
    const s = $('#usageStart').value, e = $('#usageEnd').value;
    if (!s || !e) {
      if (userTriggered) toast('Choose both start and end dates.', 'warning');
      return;
    }
    q += `&start=${encodeURIComponent(s)}&end=${encodeURIComponent(e)}`;
  }
  await withBusy(triggerEl, async () => {
    try {
      const u = await api(q);
      renderUsage(u);
    } catch (err) {
      $('#usageReport').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    }
  });
}

function renderUsage(u) {
  const series = u.series || [];
  const maxVal = Math.max(1, ...series.map(p => (p.bytes || 0) + (p.uploaded || 0)));
  const w = 720, h = 190, pad = 28;
  const plotW = w - pad * 2, plotH = h - pad * 2;
  const barW = Math.max(4, Math.min(28, plotW / Math.max(1, series.length) - 4));
  const bars = series.map((pt, idx) => {
    const x = pad + idx * (plotW / Math.max(1, series.length)) + 2;
    const dlH = Math.round(((pt.bytes || 0) / maxVal) * plotH);
    const ulH = Math.round(((pt.uploaded || 0) / maxVal) * plotH);
    const dlY = pad + plotH - dlH;
    const ulY = dlY - ulH;
    return `<g><rect x="${x.toFixed(1)}" y="${dlY}" width="${barW.toFixed(1)}" height="${dlH}" fill="#425eac" rx="2"></rect><rect x="${x.toFixed(1)}" y="${Math.max(pad, ulY)}" width="${barW.toFixed(1)}" height="${ulH}" fill="#1f7a4c" rx="2"></rect></g>`;
  }).join('');

  $('#usageReport').innerHTML = `
    <div class="usage-metrics">
      <div class="usage-metric-cell"><span>Downloaded</span><strong>${bytes(u.total || 0)}</strong></div>
      <div class="usage-metric-cell"><span>Uploaded</span><strong>${bytes(u.uploaded || 0)}</strong></div>
      <div class="usage-metric-cell is-window"><span>Window (${E(u.timezone)})</span><strong>${E(u.since)} – ${E(u.until)}</strong></div>
    </div>
    <div class="usage-chart-wrap sub-card">
      <svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Bandwidth usage bar chart">
        <line x1="${pad}" y1="${pad + plotH}" x2="${w - pad}" y2="${pad + plotH}" stroke="var(--line)" stroke-width="1"></line>
        ${bars}
      </svg>
    </div>
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th>Source / Domain</th><th>Downloaded</th><th>Uploaded</th></tr></thead>
        <tbody>
          ${(u.domains || []).length ? u.domains.map(d => `<tr><td>${E(d.domain)}</td><td>${bytes(d.bytes)}</td><td>${bytes(d.uploaded)}</td></tr>`).join('') : '<tr><td colspan="3" class="muted">No data transferred in this range.</td></tr>'}
        </tbody>
      </table>
    </div>
    <p class="muted" style="font-size:12px">${E(u.note || '')}</p>
  `;
}

$('#usagePeriod').onchange = e => loadUsage(e.currentTarget, false);
$('#usageApplyBtn').onclick = e => loadUsage({ trigger: e.currentTarget, busyText: 'Applying…' }, true);

/* System Stats & Process Monitor */
function usageRing(title, pct, level, subtitle, extra = '', centerLabel = null) {
  const r = 24, c = 2 * Math.PI * r;
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const offset = c * (1 - clamped / 100);
  const center = centerLabel !== null ? centerLabel : (pct != null ? `${Math.round(clamped)}%` : '—');
  return `
    <div class="gauge-card">
      <div class="gauge-ring-wrap">
        <svg class="usage-ring" data-level="${E(level)}" viewBox="0 0 60 60">
          <circle class="ring-bg" cx="30" cy="30" r="${r}"></circle>
          <circle class="ring-fg" cx="30" cy="30" r="${r}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"></circle>
        </svg>
        <span class="ring-value">${E(center)}</span>
      </div>
      <div class="gauge-info">
        <strong>${E(title)}</strong>
        <span>${E(subtitle)}</span>
        ${extra ? `<span>${E(extra)}</span>` : ''}
      </div>
    </div>
  `;
}

async function renderSystemTab() {
  try {
    const [sys, ctrl] = await Promise.all([api('system'), api('system/control').catch(() => ({}))]);
    $('#systemUptimeLine').textContent = sys.uptime_seconds != null
      ? `Uptime: ${eta(sys.uptime_seconds)} · Load: ${(sys.load || []).map(x => Number(x).toFixed(2)).join(', ')}`
      : 'Host metrics active';

    const cpuLvl = (sys.cpu_percent || 0) >= 90 ? 'critical' : (sys.cpu_percent || 0) >= 80 ? 'warning' : 'normal';
    const ram = sys.memory || {};
    const ramLvl = (ram.percent || 0) >= 90 ? 'critical' : (ram.percent || 0) >= 80 ? 'warning' : 'normal';
    const disk = sys.system_disk || {};
    const diskLvl = (disk.percent || 0) >= 90 ? 'critical' : (disk.percent || 0) >= 80 ? 'warning' : 'normal';
    const cards = [
      usageRing('CPU', sys.cpu_percent, cpuLvl, `${sys.cores || 1} core(s)`),
      usageRing('Memory', ram.percent, ramLvl, `${bytes(ram.used || 0)} used / ${bytes(ram.total || 0)}`, `${bytes(ram.available ?? ram.free ?? 0)} free`),
      usageRing('System Disk', disk.percent, diskLvl, `${bytes(disk.available || 0)} free of ${bytes(disk.total || 0)}`),
    ];
    const drives = Array.isArray(sys.drives) ? sys.drives : [];
    if (drives.length > 1) {
      for (const drv of drives) {
        if (drv.ready) {
          const dLvl = (drv.percent || 0) >= 90 ? 'critical' : (drv.percent || 0) >= 80 ? 'warning' : 'normal';
          const title = drv.is_default ? `${drv.label} (Default)` : drv.label;
          cards.push(usageRing(title, drv.percent, dLvl, `${bytes(drv.available || 0)} free of ${bytes(drv.total || 0)}`, drv.full ? 'Below reserve' : drv.mount));
        } else {
          cards.push(usageRing(drv.label || drv.id, 0, 'warning', 'Not mounted', drv.mount || 'Offline', 'Offline'));
        }
      }
    } else if (sys.ssd) {
      const ssdLvl = (sys.ssd.percent || 0) >= 90 ? 'critical' : (sys.ssd.percent || 0) >= 80 ? 'warning' : 'normal';
      cards.push(usageRing('External Storage', sys.ssd.percent, ssdLvl, `${bytes(sys.ssd.available || 0)} free of ${bytes(sys.ssd.total || 0)}`));
    }
    if (sys.temperature_c != null) {
      const t = Number(sys.temperature_c);
      const tLvl = t >= 92 ? 'critical' : t >= 78 ? 'warning' : 'normal';
      cards.push(usageRing('CPU Temp', Math.min(100, t), tLvl, `${t.toFixed(1)} °C`, t >= 78 ? 'Elevated thermal load' : 'Normal', `${Math.round(t)}°C`));
    }
    $('#systemGauges').innerHTML = cards.join('');
    $('#systemControlInfo').textContent = ctrl.status ? `System control helper: ${ctrl.status}` : '';
  } catch (err) {
    $('#systemGauges').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
  }
  loadSchedulesAndHistory();
  if ($('#showProcesses').checked) loadProcesses();
}

function renderProcessTable() {
  const term = ($('#procSearch').value || '').trim().toLowerCase();
  const rows = processesCache.filter(p => {
    if (procScope === 'zdl' && !p.worker) return false;
    if (procScope === 'system' && p.worker) return false;
    if (term && !p.name.toLowerCase().includes(term) && !String(p.kind || '').toLowerCase().includes(term)) return false;
    return true;
  });
  const stoppable = new Set(['backup', 'thumbnails', 'cleaner-duplicates', 'cleaner-large', 'cleaner-delete', 'remote-copy', 'folder-sizes']);
  $('#processList').innerHTML = `
    <table class="data-table">
      <thead><tr><th>PID</th><th>Process</th><th>CPU %</th><th>RAM</th><th>Owner</th></tr></thead>
      <tbody>
        ${rows.length ? rows.map(p => `
          <tr>
            <td>${p.pid}</td>
            <td><strong>${E(p.name)}</strong></td>
            <td>${Number(p.cpu || 0).toFixed(1)}%</td>
            <td>${bytes(p.ram || 0)}</td>
            <td>${p.worker ? `${E(p.kind)} <small class="muted">(${E(p.worker.slice(0, 8))})</small>` : '<span class="muted">Host</span>'} ${p.worker && stoppable.has(p.kind) ? `<button type="button" class="small-btn danger-outline" data-stop-task="${E(p.worker)}" data-kind="${E(p.kind)}">Stop</button>` : ''}</td>
          </tr>
        `).join('') : '<tr><td colspan="5" class="muted">No matching processes.</td></tr>'}
      </tbody>
    </table>
  `;
}

async function loadProcesses(triggerEl = null) {
  await withBusy(triggerEl, async () => {
    try {
      const r = await api('processes');
      processesCache = r.processes || [];
      renderProcessTable();
    } catch (err) {
      $('#processList').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    }
  });
}

$('#showProcesses').onchange = e => {
  $('#processDrawer').hidden = !e.target.checked;
  if (e.target.checked) loadProcesses();
};
$('#refreshProcesses').onclick = e => loadProcesses({ trigger: e.currentTarget, busyText: 'Refreshing…' });
$('#procSearch').addEventListener('input', renderProcessTable);
$$('[data-proc-scope]').forEach(b => b.onclick = () => {
  procScope = b.dataset.procScope;
  $$('[data-proc-scope]').forEach(x => x.classList.toggle('selected', x === b));
  renderProcessTable();
});
$('#processList').addEventListener('click', e => {
  const stopBtn = e.target.closest('[data-stop-task]');
  if (!stopBtn) return;
  action(async () => {
    await api('tasks/stop', { id: stopBtn.dataset.stopTask, kind: stopBtn.dataset.kind });
    toast('Stop requested.', 'info');
    loadProcesses();
  }, { trigger: stopBtn, busyText: 'Stopping…' });
});

$('#rebootForm').onsubmit = ev => {
  ev.preventDefault();
  return action(async () => {
    await api('schedules', {
      kind: 'reboot',
      enabled: !!$('#rebootForm [name=enabled]').checked,
      cron: cronValue('reboot'),
    });
    toast('Scheduled reboot policy saved.', 'success');
  }, { trigger: ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'), busyText: 'Saving…' });
};

/* Activity Log */
async function loadActivity(reset = true, triggerEl = null) {
  if (reset) activityBefore = null;
  const q = $('#activityQuery').value.trim();
  const qs = `activity?category=${encodeURIComponent(activityCat)}&q=${encodeURIComponent(q)}` + (activityBefore ? `&before=${activityBefore}` : '');
  await withBusy(triggerEl, async () => {
    try {
      const r = await api(qs);
      const entries = r.entries || [];
      const list = $('#activityList');
      if (reset) list.innerHTML = '';
      if (!entries.length && reset) {
        list.innerHTML = '<div class="sub-card muted">No matching activity entries.</div>';
        $('#loadMoreActivity').hidden = true;
        return;
      }
      const html = entries.map(e => {
        const [firstLine, ...rest] = String(e.detail || '').split('\n');
        const title = firstLine ? `${e.event}: ${firstLine}` : e.event;
        const body = [firstLine, ...rest].filter(Boolean).join('\n');
        return `
          <details class="activity-entry">
            <summary>
              <div class="activity-head">
                <span class="badge">${E(e.category || 'system')}</span>
                <span class="activity-title">${E(title)}</span>
              </div>
              <span class="activity-time">${E(appDate(e.time))}</span>
            </summary>
            ${e.job ? `<div><a class="diagnostic-log-link" href="/api/job/log?id=${encodeURIComponent(e.job)}" download="download-${E(e.job)}.log">Download diagnostic log</a></div>` : ''}
            <pre class="copyable" data-copy-text="${E(body || 'No additional detail.')}" data-copy-label="Activity details copied." title="Tap to copy">${E(body || 'No additional detail.')}</pre>
          </details>
        `;
      }).join('');
      list.insertAdjacentHTML('beforeend', html);
      if (entries.length) activityBefore = entries.at(-1).id;
      $('#loadMoreActivity').hidden = entries.length < 30;
    } catch (err) {
      $('#activityList').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    }
  });
}

$('#activitySearch').onsubmit = ev => {
  ev.preventDefault();
  loadActivity(true, ev.submitter || ev.currentTarget.querySelector('button[type="submit"]'));
};
$('#refreshActivity').onclick = e => loadActivity(true, { trigger: e.currentTarget, busyText: 'Refreshing…' });
$('#loadMoreActivity').onclick = e => loadActivity(false, { trigger: e.currentTarget, busyText: 'Loading…' });
$$('[data-activity-cat]').forEach(b => b.onclick = () => {
  activityCat = b.dataset.activityCat;
  $$('[data-activity-cat]').forEach(x => x.classList.toggle('selected', x === b));
  loadActivity(true, b);
});
$('#clearActivity').onclick = e => action(async () => {
  if (!await uiMessage('Clear the entire activity journal?', { title: 'Clear Activity Log', accept: 'Clear Journal', danger: true })) return;
  await api('activity/clear', { confirm: true });
  toast('Activity journal cleared.', 'success');
  await loadActivity(true);
}, { trigger: e.currentTarget, busyText: 'Clearing…' });

/* Engines & Plugin Manager */
function updateEnginePluginBadges() {
  const ps = state.plugin_stats || {};
  const total = pluginsCache.length || ps.total || 0;
  const enabled = pluginsCache.length ? pluginsCache.filter(p => p.enabled).length : (ps.enabled || 0);
  if ($('#pluginNavCount')) $('#pluginNavCount').textContent = String(total);
  if ($('#pluginStatusSummary')) $('#pluginStatusSummary').textContent = `${enabled} enabled · ${total} total`;
  if ($('#enginePluginSummary')) {
    $('#enginePluginSummary').textContent = total
      ? `${enabled} enabled of ${total} custom extractor plugin${total === 1 ? '' : 's'} installed.`
      : 'No custom extractor plugins installed yet.';
  }
}

function showEngineTab(tab) {
  engineTab = tab === 'plugins' ? 'plugins' : 'engines';
  $$('[data-engine-tab]').forEach(b => b.classList.toggle('selected', b.dataset.engineTab === engineTab));
  $$('[data-engine-panel]').forEach(p => { p.hidden = p.dataset.enginePanel !== engineTab; });
  if ($('#loadPackages')) $('#loadPackages').hidden = engineTab !== 'engines';
  if ($('#openAddPluginBtn')) $('#openAddPluginBtn').hidden = engineTab !== 'plugins';
  if (engineTab === 'plugins') loadPluginsList();
}

$$('[data-engine-tab]').forEach(b => b.onclick = () => showEngineTab(b.dataset.engineTab));
$('#jumpToPluginsBtn')?.addEventListener('click', () => showEngineTab('plugins'));
$('#openAddPluginBtn')?.addEventListener('click', () => {
  const box = $('#pluginComposerCard');
  if (!box) return;
  delete box.dataset.userClosed;
  box.hidden = !box.hidden;
  if (box.hidden) box.dataset.userClosed = '1';
  if (!box.hidden) {
    box.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' });
    (pluginInputMode === 'paste' ? $('#pluginName') : $('#pluginFile'))?.focus();
  }
});
$('#closePluginComposer')?.addEventListener('click', () => {
  const box = $('#pluginComposerCard');
  if (box) {
    box.dataset.userClosed = '1';
    box.hidden = true;
  }
});

function renderInventory(inv) {
  const pkgs = inv.packages || [];
  const coreNames = ['yt-dlp', 'gallery-dl', 'playwright'];
  const core = coreNames.map(n => pkgs.find(p => p.name === n)).filter(Boolean);
  const missingCmds = core.filter(p => p.version === 'Not installed' && p.command);
  const updateCmds = core.filter(p => p.version !== 'Not installed' && p.has_update && p.command);

  let cmdHtml = '';
  if (missingCmds.length) {
    cmdHtml += `
      <details class="engine-command">
        <summary>Install commands</summary>
        ${missingCmds.map(p => `<pre class="copyable" data-copy-text="${E(p.command)}" data-copy-label="Install command copied." title="Tap to copy"><code>${E(p.command)}</code></pre><button type="button" class="small-btn" data-copy-engine="${E(p.command)}">${svgIcon('copy', 13)}<span>Copy ${E(p.name)} install command</span></button>`).join('')}
      </details>
    `;
  }
  if (inv.all_command) {
    cmdHtml += `
      <details class="engine-command">
        <summary>Update all three</summary>
        <pre class="copyable" data-copy-text="${E(inv.all_command)}" data-copy-label="Update command copied." title="Tap to copy"><code>${E(inv.all_command)}</code></pre>
        <button type="button" class="small-btn" data-copy-engine="${E(inv.all_command)}">${svgIcon('copy', 13)}<span>Copy Combined Command</span></button>
      </details>
    `;
  } else if (updateCmds.length) {
    const combined = updateCmds.map(p => p.command).join('\n');
    cmdHtml += `
      <details class="engine-command">
        <summary>Update commands</summary>
        <pre class="copyable" data-copy-text="${E(combined)}" data-copy-label="Update command copied." title="Tap to copy"><code>${E(combined)}</code></pre>
        <button type="button" class="small-btn" data-copy-engine="${E(combined)}">${svgIcon('copy', 13)}<span>Copy Update Command</span></button>
      </details>
    `;
  }

  $('#packageInventory').innerHTML = `
    <div class="engine-tools-strip">
      ${(inv.system_tools || []).map(t => `<span class="badge ${t.path ? 'ok' : 'err'}">${E(t.name)}: ${E(t.path ? 'Installed' : 'Missing')}</span>`).join('')}
      <span class="badge">Python ${E(inv.python || '')}</span>
    </div>
    <div class="table-wrap">
      <table class="engine-table">
        <thead><tr><th>Engine</th><th>Installed</th><th>Latest</th><th>Status</th></tr></thead>
        <tbody>
          ${core.map(p => {
            const statusText = p.version === 'Not installed' ? 'Missing' : p.has_update ? 'New release available' : 'Up to date';
            const badgeCls = p.version === 'Not installed' ? 'err' : p.has_update ? 'warn' : 'ok';
            return `
              <tr>
                <td><strong>${E(p.name)}</strong></td>
                <td data-label="Installed">${E(p.version)}</td>
                <td data-label="Latest">${E(p.latest_version || '—')}</td>
                <td><span class="badge ${badgeCls}">${E(statusText)}</span></td>
              </tr>
            `;
          }).join('')}
        </tbody>
      </table>
    </div>
    ${cmdHtml}
    <details class="top-gap">
      <summary style="cursor:pointer;font-size:13px;font-weight:600">All Installed Python Packages (${pkgs.length})</summary>
      <div class="stack top-gap">
        <input id="allPkgSearch" type="search" placeholder="Filter Python packages…">
        <div id="allPkgList" class="list compact-list">
          ${pkgs.map(p => `<div class="sub-card" data-pkg-row="${E(p.name.toLowerCase())}"><strong>${E(p.name)}</strong> <span class="muted">${E(p.version)}</span></div>`).join('')}
        </div>
      </div>
    </details>
  `;

  $('#allPkgSearch')?.addEventListener('input', e => {
    const q = e.target.value.trim().toLowerCase();
    $$('[data-pkg-row]', $('#packageInventory')).forEach(row => {
      row.hidden = !!q && !row.dataset.pkgRow.includes(q);
    });
  });
}

$('#packageInventory').addEventListener('click', e => {
  const btn = e.target.closest('[data-copy-engine]');
  if (!btn) return;
  copyText(btn.dataset.copyEngine, 'Update command copied to clipboard.');
});

function renderPluginsList() {
  updateEnginePluginBadges();
  const q = pluginSearchTerm.trim().toLowerCase();
  const filtered = pluginsCache.filter(p => {
    if (pluginFilter === 'enabled' && !p.enabled) return false;
    if (pluginFilter === 'disabled' && p.enabled) return false;
    if (q) {
      const domText = (p.domains || []).join(',').toLowerCase();
      if (!p.name.toLowerCase().includes(q) && !domText.includes(q)) return false;
    }
    return true;
  });

  if ($('#pluginComposerCard') && pluginsCache.length === 0 && !$('#pluginComposerCard').dataset.userClosed) {
    $('#pluginComposerCard').hidden = false;
  }

  $('#pluginList').innerHTML = filtered.length ? filtered.map(p => `
    <div class="plugin-item ${p.enabled ? 'is-enabled' : ''}">
      <div class="stack" style="gap:5px;min-width:0;flex:1">
        <div class="row-actions">
          <strong>${E(p.name)}</strong>
          <span class="badge ${p.enabled ? 'ok' : ''}">${p.enabled ? 'Enabled' : 'Disabled'}</span>
        </div>
        <div class="plugin-chips">
          ${p.domains?.length
            ? p.domains.map(d => `<span class="domain-chip">${E(d)}</span>`).join('')
            : '<span class="domain-chip">All domains</span>'}
        </div>
      </div>
      <div class="plugin-actions">
        <button type="button" class="icon-btn ${p.enabled ? 'act-warn' : 'act-ok'}" data-plugin-enabled="${p.enabled ? 'false' : 'true'}" data-plugin-name="${E(p.name)}" data-id="${E(p.id)}" title="${p.enabled ? 'Disable' : 'Enable'}" aria-label="${p.enabled ? 'Disable' : 'Enable'}">${svgIcon(p.enabled ? 'pause' : 'play', 14)}</button>
        <button type="button" class="icon-btn act-info" data-plugin-domains="${E(p.id)}" data-current="${E((p.domains || []).join(', '))}" title="Edit Domains" aria-label="Edit Domains">${svgIcon('globe', 14)}</button>
        <button type="button" class="icon-btn act-neutral" data-plugin-inspect="${E(p.id)}" title="Inspect Code" aria-label="Inspect Code">${svgIcon('eye', 14)}</button>
        <button type="button" class="icon-btn danger-outline" data-plugin-del="${E(p.id)}" title="Delete" aria-label="Delete">${svgIcon('trash', 14)}</button>
      </div>
    </div>
  `).join('') : `<div class="sub-card muted">${pluginsCache.length ? 'No plugins match the current search or filter.' : 'No custom yt-dlp extractor plugins uploaded yet. Add a .py extractor below.'}</div>`;
  if (typeof syncBusyState === 'function') syncBusyState($('#pluginList'));
}

async function loadPluginsList() {
  try {
    const r = await api('plugins', { action: 'list' });
    pluginsCache = r.plugins || [];
    renderPluginsList();
  } catch (err) {
    $('#pluginList').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
  }
}

$('#pluginSearch')?.addEventListener('input', e => {
  pluginSearchTerm = e.target.value;
  renderPluginsList();
});

$$('[data-plugin-filter]').forEach(b => b.onclick = () => {
  pluginFilter = b.dataset.pluginFilter;
  $$('[data-plugin-filter]').forEach(x => x.classList.toggle('selected', x === b));
  renderPluginsList();
});

async function loadEnginesView(check = false, triggerEl = null) {
  showEngineTab(engineTab);
  updateEnginePluginBadges();
  await withBusy(triggerEl, async () => {
    try {
      let inv = await api(check ? 'engines?check=1' : 'engines');
      renderInventory(inv);
      let tries = 0;
      while (check && inv?.checking && tries < 10) {
        tries++;
        await new Promise(r => setTimeout(r, 1200));
        if (currentPage !== 'settings' || settingsTab !== 'engines') break;
        inv = await api('engines');
        renderInventory(inv);
      }
    } catch (err) {
      $('#packageInventory').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    }
  });
  loadPluginsList();
}

$('#loadPackages').onclick = e => loadEnginesView(true, { trigger: e.currentTarget, busyText: 'Checking…' });

$$('[data-plugin-input]').forEach(b => b.onclick = () => {
  pluginInputMode = b.dataset.pluginInput;
  $$('[data-plugin-input]').forEach(x => x.classList.toggle('selected', x === b));
  $('#pluginFileWrap').hidden = pluginInputMode !== 'file';
  $('#pluginPasteWrap').hidden = pluginInputMode !== 'paste';
});

$('#uploadPlugin').onclick = e => action(async () => {
  let name = '';
  let source = '';
  if (pluginInputMode === 'paste') {
    name = $('#pluginName').value.trim();
    source = $('#pluginSourceInput').value;
  } else {
    const file = $('#pluginFile').files?.[0];
    if (!file) { toast('Choose a .py plugin file or switch to Paste Code.', 'warning'); return; }
    name = file.name;
    source = await file.text();
  }
  const domains = $('#pluginDomains').value.trim();
  await api('plugins', { action: 'upload', name, source, domains });
  $('#pluginFile').value = '';
  $('#pluginName').value = '';
  $('#pluginSourceInput').value = '';
  $('#pluginDomains').value = '';
  toast(`Plugin ${name} uploaded (disabled until enabled).`, 'success');
  await loadPluginsList();
  refreshLater(140);
}, { trigger: e.currentTarget, busyText: 'Uploading…' });

$('#pluginTestBtn').onclick = e => action(async () => {
  const url = $('#pluginTestUrl').value.trim();
  const r = await api('plugins', { action: 'match', url });
  const hits = r.matched || [];
  $('#pluginTestResult').innerHTML = hits.length
    ? hits.map(p => `<div class="sub-card"><strong>${E(p.name)}</strong> <span class="badge ${p.enabled ? 'ok' : 'warn'}">${p.enabled ? 'Will Run (Enabled)' : 'Matches Host (Disabled)'}</span> · ${E(p.all_hosts ? 'All domains' : (p.domains || []).join(', '))}</div>`).join('')
    : `<div class="sub-card muted">No plugin domain rule matches host "${E(r.host)}".</div>`;
}, { trigger: e.currentTarget, busyText: 'Testing…' });

$('#pluginList').addEventListener('click', e => {
  const toggle = e.target.closest('[data-plugin-enabled]');
  if (toggle) {
    const next = toggle.dataset.pluginEnabled === 'true';
    action(async () => {
      if (next && !await uiMessage('Enable this trusted extractor plugin? It will run inside isolated yt-dlp jobs matching its domains.', { title: 'Enable Plugin', accept: 'Enable Plugin' })) return;
      await api('plugins', { action: 'update', id: toggle.dataset.id, enabled: next });
      toast(next ? 'Plugin enabled.' : 'Plugin disabled.', 'success');
      await loadPluginsList();
    }, toggle);
    return;
  }
  const domBtn = e.target.closest('[data-plugin-domains]');
  if (domBtn) {
    action(async () => {
      const val = await uiMessage('Comma-separated allowed hostnames (blank = all domains):', {
        title: 'Edit Plugin Domains', prompt: true, defaultValue: domBtn.dataset.current || '', accept: 'Save Domains',
      });
      if (val === null) return;
      await api('plugins', { action: 'update', id: domBtn.dataset.pluginDomains, domains: val });
      toast('Plugin domains updated.', 'success');
      await loadPluginsList();
    }, domBtn);
    return;
  }
  const inspBtn = e.target.closest('[data-plugin-inspect]');
  if (inspBtn) {
    action(async () => {
      const r = await api('plugins', { action: 'inspect', id: inspBtn.dataset.pluginInspect });
      $('#pluginCodeTitle').textContent = r.plugin.name;
      $('#pluginCodeMeta').textContent = `${bytes(r.bytes)} · ${r.plugin.domains?.length ? r.plugin.domains.join(', ') : 'All domains'}`;
      $('#pluginCodeBody').textContent = r.source;
      openDialog('pluginCodeDialog');
    }, inspBtn);
    return;
  }
  const delBtn = e.target.closest('[data-plugin-del]');
  if (delBtn) {
    action(async () => {
      if (!await uiMessage('Delete this extractor plugin permanently?', { title: 'Delete Plugin', accept: 'Delete', danger: true })) return;
      await api('plugins', { action: 'delete', id: delBtn.dataset.pluginDel, confirm: true });
      pluginsCache = pluginsCache.filter(x => x.id !== delBtn.dataset.pluginDel);
      renderPluginsList();
      toast('Plugin deleted.', 'success');
      refreshLater(140);
    }, delBtn);
  }
});

/* Domain Folder Presets (Settings -> Platforms) */
function resetDomainRuleForm() {
  domainRuleEditId = '';
  $('#domainRuleForm')?.reset();
  if ($('#domainRuleFormHeading')) $('#domainRuleFormHeading').textContent = 'Add Domain Folder Preset';
  if ($('#ruleSaveBtn')) $('#ruleSaveBtn').textContent = 'Save Preset';
  if ($('#ruleCancelBtn')) $('#ruleCancelBtn').hidden = true;
  if ($('#domainRuleNewBtn')) $('#domainRuleNewBtn').hidden = true;
}

function renderDomainRules() {
  const listEl = $('#domainRulesList');
  if (!listEl) return;
  const rules = state.folder_rules || [];
  if ($('#domainRuleCount')) $('#domainRuleCount').textContent = `${rules.length} rule${rules.length === 1 ? '' : 's'}`;
  if (typeof populateDriveSelect === 'function') populateDriveSelect($('#ruleDrive'), $('#ruleDriveWrap'), true);

  if (!rules.length) {
    listEl.innerHTML = '<div class="sub-card muted">No custom domain folder presets yet. Add a rule below to route one or more domains into a predefined folder.</div>';
    return;
  }
  listEl.innerHTML = rules.map(r => {
    const driveTag = r.drive && typeof driveLabelById === 'function' ? driveLabelById(r.drive) : '';
    return `
      <div class="rule-item">
        <div class="stack" style="gap:5px;min-width:0;flex:1">
          <div class="row-actions">
            <strong>${E(r.folder)}</strong>
            ${r.name && r.name !== r.folder ? `<span class="badge">${E(r.name)}</span>` : ''}
            ${driveTag ? `<span class="badge accent">${E(driveTag)}</span>` : ''}
          </div>
          <div class="rule-chips">
            ${(r.domains || []).map(d => `<span class="domain-chip">${E(d)}</span>`).join('')}
          </div>
        </div>
        <div class="row-actions">
          <button type="button" class="small-btn" data-rule-edit="${E(r.id)}">Edit</button>
          <button type="button" class="small-btn danger-outline" data-rule-delete="${E(r.id)}">Delete</button>
        </div>
      </div>
    `;
  }).join('');
}

$('#domainRuleNewBtn')?.addEventListener('click', resetDomainRuleForm);
$('#ruleCancelBtn')?.addEventListener('click', resetDomainRuleForm);

$('#domainRuleForm')?.addEventListener('submit', ev => {
  ev.preventDefault();
  action(async () => {
    const payload = {
      action: 'save',
      id: domainRuleEditId,
      domains: $('#ruleDomains').value.trim(),
      folder: $('#ruleFolder').value.trim(),
      name: $('#ruleName').value.trim(),
      drive: $('#ruleDrive')?.value || '',
    };
    const res = await api('folder-rules', payload);
    state.folder_rules = res.rules || [];
    resetDomainRuleForm();
    renderDomainRules();
    if (typeof evaluateDownloadRouting === 'function') evaluateDownloadRouting();
    toast('Domain folder preset saved.', 'success');
    refreshLater(140);
  }, { trigger: ev.submitter || $('#ruleSaveBtn'), busyText: 'Saving…' });
});

$('#domainRulesList')?.addEventListener('click', e => {
  const editBtn = e.target.closest('[data-rule-edit]');
  if (editBtn) {
    const rule = (state.folder_rules || []).find(r => r.id === editBtn.dataset.ruleEdit);
    if (!rule) return;
    domainRuleEditId = rule.id;
    $('#ruleDomains').value = (rule.domains || []).join(', ');
    $('#ruleFolder').value = rule.folder || '';
    $('#ruleName').value = rule.name && rule.name !== rule.folder ? rule.name : '';
    if ($('#ruleDrive')) $('#ruleDrive').value = rule.drive || '';
    $('#domainRuleFormHeading').textContent = 'Edit Domain Folder Preset';
    $('#ruleSaveBtn').textContent = 'Update Preset';
    $('#ruleCancelBtn').hidden = false;
    $('#domainRuleNewBtn').hidden = false;
    $('#ruleDomains').focus();
    return;
  }
  const delBtn = e.target.closest('[data-rule-delete]');
  if (delBtn) {
    const rule = (state.folder_rules || []).find(r => r.id === delBtn.dataset.ruleDelete);
    action(async () => {
      if (!await uiMessage(`Delete folder preset "${rule?.folder || delBtn.dataset.ruleDelete}"?`, { title: 'Delete Domain Preset', accept: 'Delete', danger: true })) return;
      const res = await api('folder-rules', { action: 'delete', id: delBtn.dataset.ruleDelete });
      state.folder_rules = res.rules || [];
      if (domainRuleEditId === delBtn.dataset.ruleDelete) resetDomainRuleForm();
      renderDomainRules();
      if (typeof evaluateDownloadRouting === 'function') evaluateDownloadRouting();
      toast('Domain preset deleted.', 'info');
      refreshLater(140);
    }, { trigger: delBtn, busyText: 'Deleting…' });
  }
});

$('#ruleTestBtn')?.addEventListener('click', e => action(async () => {
  const url = $('#ruleTestUrl').value.trim();
  if (!url) { toast('Enter a URL or hostname to test.', 'warning'); return; }
  const r = await api('folder-rules', { action: 'match', url });
  if (r.has_preset) {
    const src = r.source === 'rule' ? `Domain rule (${r.matched_domain})` : `Platform default (${r.label})`;
    $('#ruleTestResult').innerHTML = `<span class="badge ok">Preset Matched</span> <strong>${E(r.folder)}</strong> · <span class="muted">${E(src)} · queues on Step 1 without moving to Step 2.</span>`;
  } else {
    $('#ruleTestResult').innerHTML = `<span class="badge warn">No Preset</span> <span class="muted">Host "${E(r.matched_domain)}" has no preset — Add Downloads will prompt Step 2 to pick a folder.</span>`;
  }
}, { trigger: e.currentTarget, busyText: 'Checking…' }));
