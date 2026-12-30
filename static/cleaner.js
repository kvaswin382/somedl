'use strict';

let cleanerMode = 'duplicates';
let cleanerView = localStorage.getItem('zdl_cleaner_view') || 'list';
let cleanerScanIds = { duplicates: '', large: '' };
let cleanerPollTimer = null;
let cleanerSearchTimer = null;
let cleanerAbortCtrl = null;
let cleanerOffset = 0;
let cleanerCurrentData = null;
const cleanerSelected = new Set();
let cacheData = null;
const cacheSelectedStages = new Set();

function syncCleanerModeUi() {
  $$('[data-cleaner-mode]').forEach(b => b.classList.toggle('selected', b.dataset.cleanerMode === cleanerMode));
  $$('[data-cleaner-view]').forEach(b => b.classList.toggle('selected', b.dataset.cleanerView === cleanerView));
  const isCache = cleanerMode === 'cache';
  $('#cleanerFileControls').hidden = isCache;
  $('#cleanerScan').hidden = isCache;
  $('#cleanerCachePanel').hidden = !isCache;
  $('#cleanerRefreshCache').hidden = !isCache;
  $('#cleanerThreshold').hidden = cleanerMode !== 'large';
  $('#cleanerKeepOldest').hidden = cleanerMode !== 'duplicates';
  $('#cleanerKeepNewest').hidden = cleanerMode !== 'duplicates';
}

function updateCleanerDeleteBtn() {
  const del = $('#cleanerDelete');
  if (!del) return;
  const label = cleanerSelected.size ? `Delete Selected (${cleanerSelected.size})` : 'Delete Selected';
  if (del.dataset.busy === '1') {
    del.dataset.origLabel = label;
    return;
  }
  del.disabled = cleanerSelected.size === 0;
  del.textContent = label;
}

function cleanerDriveParam(item) {
  return item?.drive && item.drive !== 'primary' ? `&drive=${encodeURIComponent(item.drive)}` : '';
}

function cleanerItemKey(item) {
  return `${item?.drive || 'primary'}::${item?.path || ''}`;
}

function cleanerThumbHtml(item) {
  const dq = cleanerDriveParam(item);
  if (item.preview === 'image') {
    return `<img src="/api/preview?path=${encodeURIComponent(item.path)}${dq}" alt="" loading="lazy">`;
  }
  if (item.preview === 'video' && item.thumbnail) {
    return `<img src="/api/thumbnail?path=${encodeURIComponent(item.path)}&v=${encodeURIComponent(item.stamp || '')}${dq}" alt="" loading="lazy">`;
  }
  return svgIcon(item.preview === 'video' ? 'video' : item.preview === 'image' ? 'image' : 'file', 20);
}

function cleanerItemCard(item) {
  const key = cleanerItemKey(item);
  const checked = cleanerSelected.has(key) ? 'checked' : '';
  const folderLabel = item.folder || 'Root';
  const multiDrive = (state.drives?.drives?.length || 1) > 1;
  const driveTag = multiDrive && item.drive_label ? `[${item.drive_label}] ` : '';
  const dateLabel = item.created_label || appDateShort(item.created || item.mtime);
  const canPreview = !!item.preview;
  const dq = cleanerDriveParam(item);
  return `
    <div class="cleaner-item">
      <input type="checkbox" data-cleaner-select="${E(key)}" data-group="${E(item.group || '')}" data-created="${Number(item.created || item.mtime || 0)}" ${checked}>
      <div class="cleaner-thumb">${cleanerThumbHtml(item)}</div>
      <div class="cleaner-meta">
        <div class="cleaner-name">${E(item.name || item.path.split('/').pop())}</div>
        <div class="cleaner-path">${E(driveTag + folderLabel)}</div>
        <div class="cleaner-facts">${bytes(item.size)} · ${E(dateLabel)}</div>
      </div>
      <div class="row-actions">
        ${canPreview ? `<button type="button" class="small-btn" data-cleaner-preview="${E(key)}">Preview</button>` : ''}
        <a class="btn-like small-btn" href="/api/file?path=${encodeURIComponent(item.path)}${dq}" download>Get</a>
      </div>
    </div>
  `;
}

function renderCleanerEntries(data) {
  cleanerCurrentData = data;
  const entries = data.entries || [];
  const summaryParts = [];
  if (data.files != null) summaryParts.push(`${data.files.toLocaleString()} scanned`);
  if (cleanerMode === 'duplicates') {
    summaryParts.push(`${entries.length} matches (${data.groups_total || 0} groups)`);
    if (data.recoverable_bytes) summaryParts.push(`${bytes(data.recoverable_bytes)} recoverable`);
  } else {
    summaryParts.push(`${data.total || 0} matches`);
    if (data.recoverable_bytes) summaryParts.push(`${bytes(data.recoverable_bytes)} total`);
  }
  if (data.scanned_at) summaryParts.push(`Scanned ${appDate(data.scanned_at)}`);
  $('#cleanerStatus').textContent = summaryParts.join(' · ') || 'Ready';

  const host = $('#cleanerResults');
  if (!entries.length) {
    host.className = 'cleaner-results';
    host.innerHTML = '<div class="sub-card muted">No matching files found for this scan and filter.</div>';
  } else if (cleanerMode === 'duplicates') {
    const groups = new Map();
    for (const item of entries) {
      const k = item.group || item.path;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(item);
    }
    let idx = 1;
    host.className = 'cleaner-results';
    host.innerHTML = [...groups.values()].map(items => {
      const head = `Group ${idx++} · ${items[0].group_count || items.length} copies · ${bytes(items[0].size)} each`;
      return `
        <div class="cleaner-group">
          <div class="cleaner-group-head"><span>${E(head)}</span></div>
          <div class="${cleanerView === 'grid' ? 'cleaner-grid' : 'cleaner-list'}">
            ${items.map(cleanerItemCard).join('')}
          </div>
        </div>
      `;
    }).join('');
  } else {
    host.className = cleanerView === 'grid' ? 'cleaner-grid' : 'cleaner-list';
    host.innerHTML = entries.map(cleanerItemCard).join('');
  }

  const totalPages = Math.max(1, Math.ceil((data.total || 0) / 60));
  const curPage = Math.floor(cleanerOffset / 60) + 1;
  $('#cleanerPager').hidden = totalPages <= 1;
  $('#cleanerPageInfo').textContent = `Page ${curPage} of ${totalPages}`;
  $('#cleanerPrev').disabled = curPage <= 1;
  $('#cleanerNext').disabled = curPage >= totalPages;
  updateCleanerDeleteBtn();
}

async function fetchCleanerResults(triggerEl = null) {
  if (cleanerMode === 'cache') return;
  clearTimeout(cleanerSearchTimer);
  cleanerSearchTimer = null;
  const id = cleanerScanIds[cleanerMode];
  if (!id) {
    $('#cleanerStatus').textContent = cleanerMode === 'duplicates'
      ? 'Scan External Storage to detect byte-identical duplicates across all folders.'
      : 'Scan External Storage to locate files larger than your selected threshold.';
    $('#cleanerResults').innerHTML = '';
    $('#cleanerPager').hidden = true;
    updateCleanerDeleteBtn();
    return;
  }
  if (cleanerAbortCtrl) { try { cleanerAbortCtrl.abort(); } catch {} }
  cleanerAbortCtrl = new AbortController();
  const signal = cleanerAbortCtrl.signal;
  await withBusy(triggerEl, async () => {
    try {
      const threshold = $('#cleanerThreshold').value || '100';
      const sort = $('#cleanerSort').value || 'size';
      const q = $('#cleanerSearch').value || '';
      const r = await api(
        `cleaner?id=${encodeURIComponent(id)}&threshold=${encodeURIComponent(threshold)}&offset=${cleanerOffset}&sort=${encodeURIComponent(sort)}&q=${encodeURIComponent(q)}`,
        null,
        { signal },
      );
      if (r.status === 'queued' || r.status === 'running') {
        $('#cleanerStatus').textContent = r.detail || 'Scanning External Storage…';
        clearTimeout(cleanerPollTimer);
        cleanerPollTimer = setTimeout(() => fetchCleanerResults(), 900);
        return;
      }
      if (r.status === 'error') {
        $('#cleanerStatus').textContent = r.detail || 'Scan failed';
        return;
      }
      renderCleanerEntries(r);
      if (r.previews_pending) {
        clearTimeout(cleanerPollTimer);
        cleanerPollTimer = setTimeout(() => fetchCleanerResults(), 2000);
      }
    } catch (err) {
      if (!err?.aborted) $('#cleanerStatus').textContent = err.message || 'Scan unavailable';
    }
  });
}

function renderCleaner() {
  syncCleanerModeUi();
  if (cleanerMode === 'cache') loadCacheInspector();
  else fetchCleanerResults();
}

$('#cleanerScan').onclick = e => action(async () => {
  if (cleanerMode === 'cache') return loadCacheInspector(e.currentTarget);
  cleanerOffset = 0;
  cleanerSelected.clear();
  updateCleanerDeleteBtn();
  const r = await api('cleaner/scan', { mode: cleanerMode });
  cleanerScanIds[cleanerMode] = r.id;
  $('#cleanerStatus').textContent = 'Scanning…';
  await fetchCleanerResults();
}, { trigger: e.currentTarget, busyText: 'Scanning…' });

$$('[data-cleaner-mode]').forEach(b => b.onclick = () => {
  cleanerMode = b.dataset.cleanerMode;
  cleanerOffset = 0;
  cleanerSelected.clear();
  renderCleaner();
});

$$('[data-cleaner-view]').forEach(b => b.onclick = () => {
  cleanerView = b.dataset.cleanerView;
  localStorage.setItem('zdl_cleaner_view', cleanerView);
  $$('[data-cleaner-view]').forEach(x => x.classList.toggle('selected', x === b));
  if (cleanerCurrentData && cleanerMode !== 'cache') renderCleanerEntries(cleanerCurrentData);
});

$('#cleanerThreshold').onchange = e => { cleanerOffset = 0; cleanerSelected.clear(); fetchCleanerResults(e.currentTarget); };
$('#cleanerSort').onchange = e => { cleanerOffset = 0; fetchCleanerResults(e.currentTarget); };
$('#cleanerSearch').addEventListener('input', () => {
  cleanerOffset = 0;
  clearTimeout(cleanerSearchTimer);
  cleanerSearchTimer = setTimeout(() => fetchCleanerResults(), 180);
});
$('#cleanerPrev').onclick = e => { if (cleanerOffset >= 60) { cleanerOffset -= 60; fetchCleanerResults(e.currentTarget); } };
$('#cleanerNext').onclick = e => { cleanerOffset += 60; fetchCleanerResults(e.currentTarget); };

$('#cleanerResults').addEventListener('change', e => {
  const box = e.target.closest('[data-cleaner-select]');
  if (!box) return;
  if (box.checked) cleanerSelected.add(box.dataset.cleanerSelect);
  else cleanerSelected.delete(box.dataset.cleanerSelect);
  updateCleanerDeleteBtn();
});

$('#cleanerResults').addEventListener('click', e => {
  const prevBtn = e.target.closest('[data-cleaner-preview]');
  if (!prevBtn || !cleanerCurrentData) return;
  const media = (cleanerCurrentData.entries || []).filter(x => x.preview);
  const idx = media.findIndex(x => cleanerItemKey(x) === prevBtn.dataset.cleanerPreview || x.path === prevBtn.dataset.cleanerPreview);
  if (idx < 0) return;
  openExternalPreview(media.map(item => {
    const dq = cleanerDriveParam(item);
    return {
      name: item.name || item.path.split('/').pop(),
      title: item.path,
      meta: `${bytes(item.size)} · ${item.created_label || ''}`,
      kind: item.preview === 'video' ? 'video' : 'image',
      src: `/api/preview?path=${encodeURIComponent(item.path)}${dq}`,
      downloadUrl: `/api/file?path=${encodeURIComponent(item.path)}${dq}`,
    };
  }), idx);
});

function autoSelectDuplicates(keepMode) {
  if (!cleanerCurrentData?.entries?.length) return;
  cleanerSelected.clear();
  const byGroup = new Map();
  for (const item of cleanerCurrentData.entries) {
    const g = item.group || cleanerItemKey(item);
    if (!byGroup.has(g)) byGroup.set(g, []);
    byGroup.get(g).push(item);
  }
  for (const items of byGroup.values()) {
    if (items.length < 2) continue;
    const sorted = [...items].sort((a, b) => {
      const ca = Number(a.created || a.mtime || 0);
      const cb = Number(b.created || b.mtime || 0);
      return keepMode === 'oldest' ? (ca - cb || cleanerItemKey(a).localeCompare(cleanerItemKey(b))) : (cb - ca || cleanerItemKey(a).localeCompare(cleanerItemKey(b)));
    });
    for (let i = 1; i < sorted.length; i++) cleanerSelected.add(cleanerItemKey(sorted[i]));
  }
  $$('#cleanerResults [data-cleaner-select]').forEach(box => {
    box.checked = cleanerSelected.has(box.dataset.cleanerSelect);
  });
  updateCleanerDeleteBtn();
}

$('#cleanerKeepOldest').onclick = () => autoSelectDuplicates('oldest');
$('#cleanerKeepNewest').onclick = () => autoSelectDuplicates('newest');

$('#cleanerDelete').onclick = e => action(async () => {
  const paths = [...cleanerSelected];
  if (!paths.length) return;
  hideToast();
  if (!await uiMessage(`Permanently delete ${paths.length} selected file(s)?`, { title: 'Delete Selected Files', accept: 'Delete', danger: true })) return;
  const id = cleanerScanIds[cleanerMode];
  const res = await api('cleaner/delete', { scan: id, paths, confirm: true });
  toast(`Deletion queued (${paths.length} files).`, 'info');
  cleanerSelected.clear();
  updateCleanerDeleteBtn();
  for (let i = 0; i < 120; i++) {
    await new Promise(r => setTimeout(r, 250));
    const t = await api('tasks?id=' + encodeURIComponent(res.id));
    const job = (t.tasks || []).find(x => x.id === res.id);
    if (!job || job.status === 'queued' || job.status === 'running') continue;
    if (job.status === 'done') toast(`Deleted ${job.result?.removed ?? paths.length} file(s).`, 'success');
    else toast(job.detail || 'Delete failed', 'error');
    await fetchCleanerResults();
    return;
  }
  await fetchCleanerResults();
}, { trigger: e.currentTarget, busyText: 'Deleting…' });

/* Cache & Incomplete Inspector */
async function loadCacheInspector(triggerEl = null) {
  await withBusy(triggerEl, async () => {
    try {
      cacheData = await api('cache/inspect');
      renderCacheInspector();
    } catch (err) {
      $('#cleanerCachePanel').innerHTML = `<div class="inline-alert error">${E(err.message)}</div>`;
    }
  });
}

function renderCacheInspector() {
  if (!cacheData) return;
  const c = cacheData;
  for (const s of [...cacheSelectedStages]) {
    if (!c.incomplete.some(i => i.stage === s && i.removable)) cacheSelectedStages.delete(s);
  }
  $('#cleanerCachePanel').innerHTML = `
    <div class="stats">
      <div class="stat-card"><span>Safe Cache Files</span><strong>${bytes(c.safe_bytes)}</strong><span>${c.safe_count} item(s)</span></div>
      <div class="stat-card"><span>Incomplete Staging</span><strong>${bytes(c.incomplete_bytes)}</strong><span>${c.incomplete_count} folder(s)</span></div>
      <div class="stat-card"><span>Video Thumbnails</span><strong>${bytes(c.thumbnails?.bytes || 0)}</strong><span>${c.thumbnails?.count || 0} cached frame(s)</span></div>
    </div>

    <div class="sub-card stack">
      <div class="section-head">
        <div>
          <h4>Safe Caches &amp; Error Snapshots</h4>
          <p class="muted card-desc">Browser error screenshots, gallery-dl staging configs, temporary cookie extracts, and site favicons. Preview before removing.</p>
        </div>
        <div class="row-actions">
          <button type="button" id="clearSafeCacheBtn" class="primary" ${c.safe_count ? '' : 'disabled'}>Clear Safe Cache</button>
          <button type="button" id="clearThumbsBtn" class="danger-outline" ${c.thumbnails?.count ? '' : 'disabled'}>Clear Video Thumbnails</button>
        </div>
      </div>
      ${c.safe_cache.length ? c.safe_cache.map(item => `
        <div class="cleaner-item">
          <div class="cleaner-meta">
            <div class="cleaner-name">${E(item.label)} <span class="badge">${E(item.category === 'favicon' ? 'favicon' : 'stage cache')}</span></div>
            <div class="cleaner-path">${E(item.job_name)}</div>
            <div class="cleaner-facts">${bytes(item.size)} · ${E(item.created_label)}</div>
          </div>
          ${item.preview ? `<button type="button" class="small-btn" data-cache-preview="${E(item.preview)}" data-scope="${item.category === 'favicon' ? 'favicon' : 'incomplete'}" data-drive="${E(item.drive || '')}" data-stage="${E(item.stage)}" data-path="${E(item.relpath)}">Preview</button>` : ''}
        </div>
      `).join('') : '<div class="muted">No safe cache entries present.</div>'}
    </div>

    <div class="sub-card stack">
      <div class="section-head">
        <div>
          <h4>Incomplete &amp; Abandoned Download Folders</h4>
          <p class="muted card-desc">Active, queued, retrying, and paused resumable downloads are excluded and protected.</p>
        </div>
        <div class="row-actions">
          <button type="button" id="purgeCheckedIncomplete" class="danger" ${cacheSelectedStages.size ? '' : 'disabled'}>Purge Selected (${cacheSelectedStages.size})</button>
          <button type="button" id="purgeAbandonedIncomplete" class="danger-outline" ${c.incomplete.some(i => i.abandoned) ? '' : 'disabled'}>Purge Abandoned Only</button>
        </div>
      </div>
      ${c.incomplete.length ? c.incomplete.map(st => `
        <div class="cleaner-group">
          <div class="cleaner-group-head">
            <label class="check-label">
              <input type="checkbox" data-cache-stage="${E(st.stage)}" ${cacheSelectedStages.has(st.stage) ? 'checked' : ''} ${st.removable ? '' : 'disabled'}>
              <span>${E(st.job_name)}</span>
              <span class="badge ${st.abandoned ? 'warn' : ''}">${E(st.job_status)}</span>
            </label>
            <span class="muted">${st.file_count} file(s) · ${bytes(st.total_bytes)}</span>
          </div>
          ${st.files.length ? `<div class="list">${st.files.map(f => `
            <div class="cleaner-item">
              <div class="cleaner-meta">
                <div class="cleaner-name">${E(f.relpath)}</div>
                <div class="cleaner-facts">${bytes(f.size)} · ${E(f.created_label)}</div>
              </div>
              ${f.preview ? `<button type="button" class="small-btn" data-cache-preview="${E(f.preview)}" data-scope="incomplete" data-stage="${E(st.stage)}" data-path="${E(f.relpath)}">Preview</button>` : ''}
            </div>
          `).join('')}</div>` : '<div class="muted">Empty directory</div>'}
        </div>
      `).join('') : '<div class="muted">No inactive incomplete folders found.</div>'}
    </div>
  `;

  $('#clearSafeCacheBtn')?.addEventListener('click', e => action(async () => {
    if (!await uiMessage('Clear safe diagnostic caches and favicons? Incomplete downloads remain intact.', { title: 'Clear Safe Cache', accept: 'Clear', danger: true })) return;
    const r = await api('cache/clear', {});
    toast(`Removed ${r.removed} item(s) (${bytes(r.bytes)} freed).`, 'success');
    await loadCacheInspector();
  }, { trigger: e.currentTarget, busyText: 'Clearing…' }));

  $('#clearThumbsBtn')?.addEventListener('click', e => action(async () => {
    if (!await uiMessage('Delete cached video preview thumbnails? Videos themselves stay safe and thumbnails regenerate when opened.', { title: 'Clear Thumbnails', accept: 'Clear Thumbnails', danger: true })) return;
    const r = await api('cache/clear', { clear_thumbnails: true, confirm: true });
    toast(`Removed ${r.removed} item(s) (${bytes(r.bytes)} freed).`, 'success');
    await loadCacheInspector();
  }, { trigger: e.currentTarget, busyText: 'Clearing…' }));

  $('#purgeAbandonedIncomplete')?.addEventListener('click', e => action(async () => {
    if (!await uiMessage('Permanently delete abandoned/cancelled incomplete download folders? Active or paused downloads stay safe.', { title: 'Purge Abandoned Folders', accept: 'Purge Abandoned', danger: true })) return;
    const r = await api('cache/clear', { remove_abandoned: true, confirm: true });
    toast(`Purged ${r.removed} folder/cache item(s) (${bytes(r.bytes)} freed).`, 'success');
    await loadCacheInspector();
  }, { trigger: e.currentTarget, busyText: 'Purging…' }));

  $('#purgeCheckedIncomplete')?.addEventListener('click', e => action(async () => {
    const stages = [...cacheSelectedStages];
    if (!stages.length) return;
    if (!await uiMessage(`Permanently delete ${stages.length} checked incomplete download folder(s)? Partial files inside them cannot be recovered.`, { title: 'Purge Incomplete Folders', accept: 'Purge Selected', danger: true })) return;
    const r = await api('cache/clear', { stages, confirm: true });
    cacheSelectedStages.clear();
    toast(`Purged ${r.removed} item(s) (${bytes(r.bytes)} freed).`, 'success');
    await loadCacheInspector();
  }, { trigger: e.currentTarget, busyText: 'Purging…' }));
}

$('#cleanerRefreshCache').onclick = e => loadCacheInspector({ trigger: e.currentTarget, busyText: 'Refreshing…' });

$('#cleanerCachePanel').addEventListener('change', e => {
  const box = e.target.closest('[data-cache-stage]');
  if (!box) return;
  if (box.checked) cacheSelectedStages.add(box.dataset.cacheStage);
  else cacheSelectedStages.delete(box.dataset.cacheStage);
  const purgeBtn = $('#purgeCheckedIncomplete');
  if (purgeBtn) {
    purgeBtn.disabled = cacheSelectedStages.size === 0;
    purgeBtn.textContent = `Purge Selected (${cacheSelectedStages.size})`;
  }
});

$('#cleanerCachePanel').addEventListener('click', e => {
  const prevBtn = e.target.closest('[data-cache-preview]');
  if (!prevBtn) return;
  const { cachePreview, scope, stage, path, drive } = prevBtn.dataset;
  const dq = drive && drive !== 'primary' ? `&drive=${encodeURIComponent(drive)}` : '';
  const url = `/api/cache/preview?scope=${encodeURIComponent(scope)}&stage=${encodeURIComponent(stage || '')}&path=${encodeURIComponent(path)}${dq}`;
  openExternalPreview([{
    name: path.split('/').pop(),
    title: path,
    meta: scope === 'favicon' ? 'Favicon cache' : `Staging ${stage}`,
    kind: cachePreview === 'image' ? 'image' : 'text',
    src: url,
    downloadUrl: cachePreview === 'image' ? url : '',
  }], 0);
});
