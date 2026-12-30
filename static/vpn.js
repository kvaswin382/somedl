'use strict';

let vpnState = null;
let vpnProto = 'wireguard';
let vpnInputMode = 'file';
let vpnEditId = '';
let vpnRevealIp = false;
let vpnBusy = false;

function formatDuration(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ${m % 60}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

function maskIp(ip) {
  if (!ip) return '—';
  if (vpnRevealIp) return ip;
  if (ip.includes('.')) {
    const p = ip.split('.');
    return p.length === 4 ? `${p[0]}.${p[1]}.•••.•••` : '•••';
  }
  const segs = ip.split(':').filter(Boolean);
  return segs.length > 2 ? `${segs[0]}:${segs[1]}:••••` : '••••';
}

function syncVpnFormUi() {
  $$('[data-vpn-proto]').forEach(b => b.classList.toggle('selected', b.dataset.vpnProto === vpnProto));
  $$('[data-vpn-input]').forEach(b => b.classList.toggle('selected', b.dataset.vpnInput === vpnInputMode));
  const fieldsBtn = $('#vpnFieldsModeBtn');
  if (fieldsBtn) fieldsBtn.hidden = vpnProto !== 'wireguard';
  if (vpnProto === 'openvpn' && vpnInputMode === 'fields') vpnInputMode = 'file';

  $('#vpnFileWrap').hidden = vpnInputMode !== 'file';
  $('#vpnPasteWrap').hidden = vpnInputMode !== 'paste';
  $('#vpnWgFieldsWrap').hidden = !(vpnProto === 'wireguard' && vpnInputMode === 'fields');
  $('#vpnOvpnAuthWrap').hidden = vpnProto !== 'openvpn';

  $('#vpnFileLabel').innerHTML = vpnProto === 'wireguard' ? 'Upload WireGuard <code>.conf</code> File' : 'Upload OpenVPN <code>.ovpn</code> File';
  $('#vpnFileInput').accept = vpnProto === 'wireguard' ? '.conf,.txt' : '.ovpn,.conf,.txt';
  $('#vpnConfigText').placeholder = vpnProto === 'wireguard'
    ? '[Interface]\nPrivateKey = ...\nAddress = 10.66.0.2/32\nDNS = 10.64.0.1\n\n[Peer]\nPublicKey = ...\nEndpoint = host:51820\nAllowedIPs = 0.0.0.0/0, ::/0'
    : 'client\ndev tun\nproto udp\nremote vpn.example.com 1194\n<ca>\n-----BEGIN CERTIFICATE-----\n...\n</ca>';

  const editing = !!vpnEditId;
  $('#vpnFormHeading').textContent = editing ? 'Edit VPN Profile' : 'Add VPN Profile';
  $('#vpnCancelEditBtn').hidden = !editing;
  $('#vpnNewProfileBtn').hidden = !editing;
}

function resetVpnForm() {
  vpnEditId = '';
  $('#vpnProfileForm').reset();
  $('#vpnPreserveLan').checked = true;
  $('#vpnUseDns').checked = true;
  $('#vpnAutoConnect').checked = false;
  $('#vpnFileChosen').textContent = '';
  $('#vpnClearAuthWrap').hidden = true;
  $('#vpnClearAuth').checked = false;
  vpnProto = 'wireguard';
  vpnInputMode = 'file';
  syncVpnFormUi();
}

function renderVpnSpeedPanel(data) {
  const sp = data.speedtest || state?.speedtest || {};
  const enabled = !!data.enabled && data.status === 'connected';
  const card = $('#vpnSpeedCard');
  card.hidden = !enabled;
  if (!enabled) return;

  const running = sp.status === 'running';
  $('#vpnSpeedStartBtn').hidden = running;
  $('#vpnSpeedStartBtn').disabled = !sp.installed;
  $('#vpnSpeedCancelBtn').hidden = !running;
  const anyTransfers = (state?.jobs || []).some(j => j.status === 'running');
  $('#vpnSpeedHoldBtn').hidden = !(anyTransfers && !running);

  const hist = sp.history || [];
  const latestVpn = running
    ? sp
    : (sp.status === 'done' && sp.vpn_active ? sp : hist.find(h => h.status === 'done' && h.vpn_active) || {});

  const dlVal = running && sp.phase === 'download' && sp.live_mbps != null ? sp.live_mbps : latestVpn.download_mbps;
  const ulVal = running && sp.phase === 'upload' && sp.live_mbps != null ? sp.live_mbps : latestVpn.upload_mbps;
  const pingVal = running ? (sp.latency_ms ?? sp.ping_ms) : (latestVpn.latency_ms ?? latestVpn.ping_ms);
  const jitterVal = running ? sp.jitter_ms : latestVpn.jitter_ms;

  const cmp = $('#vpnSpeedComparison');
  const direct = data.direct_baseline;
  if (direct && direct.download_mbps && dlVal != null && !running) {
    const pct = Math.round(((dlVal - direct.download_mbps) / direct.download_mbps) * 100);
    const sign = pct >= 0 ? `+${pct}%` : `${pct}%`;
    cmp.hidden = false;
    cmp.className = `badge ${pct >= -20 ? 'accent' : ''}`;
    cmp.textContent = `${sign} vs Direct (${Number(direct.download_mbps).toFixed(1)} Mbps)`;
  } else {
    cmp.hidden = true;
  }

  $('#vpnSpeedDetail').textContent = running
    ? `${sp.phase ? sp.phase.toUpperCase() : 'RUNNING'} — ${sp.detail || 'Testing VPN throughput…'}`
    : latestVpn.server
      ? `Last VPN test: ${latestVpn.server}${latestVpn.vpn_location ? ` · Exit ${latestVpn.vpn_location}` : ''}`
      : 'Measure real download, upload, ping, and jitter through the active VPN tunnel via Ookla CLI.';

  $('#vpnSpeedBody').innerHTML = `
    ${running ? `<div class="progress-bar"><span style="width:${Math.round(Number(sp.progress) || 0)}%"></span></div>` : ''}
    ${!sp.consent ? `<label class="switch-row"><input id="vpnSpeedConsentCheck" type="checkbox"><span>I accept Ookla’s Speedtest CLI license, EULA, and privacy policy before testing.</span></label>` : ''}
    <div class="vpn-speed-metrics">
      <div class="speed-metric"><span>Download</span><strong>${dlVal != null ? `${Number(dlVal).toFixed(1)} Mbps` : '—'}</strong></div>
      <div class="speed-metric"><span>Upload</span><strong>${ulVal != null ? `${Number(ulVal).toFixed(1)} Mbps` : '—'}</strong></div>
      <div class="speed-metric"><span>Ping</span><strong>${pingVal != null ? `${Number(pingVal).toFixed(1)} ms` : '—'}</strong></div>
      <div class="speed-metric"><span>Jitter</span><strong>${jitterVal != null ? `${Number(jitterVal).toFixed(1)} ms` : '—'}</strong></div>
    </div>
    ${!sp.installed ? `<div class="inline-alert warn">Install Ookla Speedtest CLI on host: <code>sudo bash /opt/zedair/install-speedtest.sh</code></div>` : ''}
  `;
}

function renderVpnView(data) {
  vpnState = data;
  const eng = data.engines || {};
  const missing = [];
  if (!eng.wireguard) missing.push('wireguard-tools');
  if (!eng.openvpn) missing.push('openvpn');
  const warnBox = $('#vpnEngineWarn');
  if (missing.length) {
    warnBox.hidden = false;
    warnBox.innerHTML = `Missing host VPN tools: <code>${E(missing.join(', '))}</code>. Install with <code>sudo apt install -y ${E(missing.join(' '))}</code>.`;
  } else {
    warnBox.hidden = true;
  }

  const profiles = data.profiles || [];
  const select = $('#vpnActiveSelect');
  if (!profiles.length) {
    select.innerHTML = '<option value="">No profiles configured</option>';
    select.disabled = true;
  } else {
    select.disabled = !!data.enabled || vpnBusy;
    select.innerHTML = profiles.map(p => `<option value="${E(p.id)}" ${p.id === data.active_profile ? 'selected' : ''}>${E(p.name)} (${p.protocol === 'wireguard' ? 'WG' : 'OVPN'})</option>`).join('');
  }

  const connected = data.status === 'connected';
  const connecting = data.status === 'connecting';
  const isError = data.status === 'error';
  const badge = $('#vpnStateBadge');
  badge.className = `badge ${connected ? 'ok' : isError ? 'err' : connecting ? 'accent' : ''}`;
  badge.textContent = connected ? 'Connected' : connecting ? 'Connecting…' : isError ? 'Error' : 'Disconnected';

  const toggle = $('#vpnToggle');
  toggle.checked = !!data.enabled;
  toggle.disabled = vpnBusy || (!profiles.length && !data.enabled);
  const sw = toggle.closest('.vpn-switch');
  if (sw) {
    sw.classList.toggle('is-busy', vpnBusy);
    sw.setAttribute('aria-busy', vpnBusy ? 'true' : 'false');
  }
  $('#vpnToggleLabel').innerHTML = vpnBusy
    ? '<span class="zdl-spin-inline" aria-hidden="true"></span> Applying…'
    : data.enabled ? 'VPN On' : 'VPN Off';

  const rt = data.runtime || {};
  const errBox = $('#vpnErrorBox');
  errBox.hidden = !rt.error;
  errBox.textContent = rt.error || '';

  const liveEl = $('#vpnLivePanel');
  if (connected || connecting) {
    const geo = data.geo || {};
    const tr = data.traffic || {};
    const locStr = [geo.city, geo.region, geo.country].filter(Boolean).join(', ') || (geo.error ? 'Location lookup unavailable' : 'Resolving exit location…');
    const ispStr = [geo.asn, geo.isp].filter(Boolean).join(' · ') || '—';
    const upTime = rt.connected_at ? formatDuration((Date.now() / 1000) - Number(rt.connected_at)) : '—';
    const handshakeStr = rt.handshake_at ? `${formatDuration((Date.now() / 1000) - Number(rt.handshake_at))} ago` : '—';
    const vIps = (rt.virtual_ips || []).join(', ') || '—';
    const dnsStr = (rt.dns || []).join(', ') || (data.profile?.use_vpn_dns ? 'Tunnel Push' : 'Host Default');

    liveEl.hidden = false;
    liveEl.innerHTML = `
      <div class="vpn-kv-grid">
        <div class="vpn-kv">
          <span>VPN Location</span>
          <strong>${E(locStr)}</strong>
        </div>
        <div class="vpn-kv">
          <span>Public Exit IP</span>
          <div class="vpn-ip-row">
            <strong id="vpnExitIpVal">${E(maskIp(geo.ip || ''))}</strong>
            ${geo.ip ? `<button type="button" id="vpnToggleIpMask" class="small-btn">${vpnRevealIp ? 'Hide' : 'Show'}</button>
            <button type="button" id="vpnCopyIpBtn" class="icon-btn act-neutral" title="Copy Exit IP" aria-label="Copy Exit IP">${svgIcon('copy', 14)}</button>` : ''}
            <button type="button" id="vpnRefreshGeoBtn" class="small-btn">Refresh Info</button>
          </div>
        </div>
        <div class="vpn-kv">
          <span>ISP / ASN</span>
          <strong>${E(ispStr)}</strong>
        </div>
        <div class="vpn-kv">
          <span>Tunnel &amp; Virtual IP</span>
          <strong>${E(`${(rt.protocol || '').toUpperCase()} · ${rt.interface || '—'} · ${vIps}`)}</strong>
        </div>
        <div class="vpn-kv">
          <span>Endpoint &amp; Uptime</span>
          <strong>${E(`${rt.endpoint || '—'} · ${upTime}${rt.protocol === 'wireguard' ? ` (Handshake ${handshakeStr})` : ''}`)}</strong>
        </div>
        <div class="vpn-kv">
          <span>Traffic</span>
          <strong>↓ ${E(rate(tr.rx_bps || 0))} (${E(bytes(tr.rx_bytes || 0))}) · ↑ ${E(rate(tr.tx_bps || 0))} (${E(bytes(tr.tx_bytes || 0))})</strong>
          <small class="hint">DNS: ${E(dnsStr)}</small>
        </div>
      </div>
    `;
  } else {
    liveEl.hidden = true;
    liveEl.innerHTML = '';
  }

  renderVpnSpeedPanel(data);

  const listEl = $('#vpnProfilesList');
  if (!profiles.length) {
    listEl.innerHTML = '<div class="sub-card muted">No VPN configs added yet. Upload or paste a WireGuard or OpenVPN profile below.</div>';
  } else {
    listEl.innerHTML = profiles.map(p => `
      <div class="vpn-profile-row ${p.id === data.active_profile ? 'is-active' : ''}">
        <div class="stack" style="gap:3px;min-width:0;flex:1">
          <div class="row-actions">
            <strong>${E(p.name)}</strong>
            <span class="badge ${p.protocol === 'wireguard' ? 'accent' : ''}">${p.protocol === 'wireguard' ? 'WireGuard' : 'OpenVPN'}</span>
            ${p.id === data.active_profile ? '<span class="badge ok">Active</span>' : ''}
            ${p.auto_connect ? '<span class="badge">Auto-Boot</span>' : ''}
          </div>
          <div class="muted" style="font-size:12px">
            Endpoint: ${E(p.endpoint || 'Dynamic')}
          </div>
        </div>
        <div class="vpn-prof-actions">
          ${p.id !== data.active_profile ? `<button type="button" class="icon-btn act-ok" data-vpn-use="${E(p.id)}" ${data.enabled ? 'disabled' : ''} title="Use Profile" aria-label="Use Profile">${svgIcon('play', 14)}</button>` : ''}
          <button type="button" class="icon-btn act-neutral" data-vpn-edit="${E(p.id)}" title="Edit Profile" aria-label="Edit Profile">${svgIcon('edit', 14)}</button>
          <button type="button" class="icon-btn danger-outline" data-vpn-delete="${E(p.id)}" ${data.enabled && p.id === rt.profile_id ? 'disabled' : ''} title="Delete Profile" aria-label="Delete Profile">${svgIcon('trash', 14)}</button>
        </div>
      </div>
    `).join('');
    if (typeof syncBusyState === 'function') syncBusyState(listEl);
  }

  $('#vpnDiagEngines').innerHTML = `
    <div class="vpn-kv"><span>WireGuard Tools</span><strong>${eng.wireguard ? 'Installed' : 'Not Installed'}</strong></div>
    <div class="vpn-kv"><span>OpenVPN</span><strong>${eng.openvpn ? 'Installed' : 'Not Installed'}</strong></div>
    <div class="vpn-kv"><span>TUN Device (/dev/net/tun)</span><strong>${eng.tun ? 'Available' : 'Unavailable'}</strong></div>
    <div class="vpn-kv"><span>Host LAN Routing</span><strong>${rt.lan_preserved ? 'Enabled' : 'Standard'}</strong></div>
  `;
  $('#vpnDiagLog').textContent = rt.log || 'No recent VPN events recorded.';
}

async function loadVpnView(forceGeo = false) {
  try {
    const data = await api(`vpn${forceGeo ? '?refresh=1' : ''}`);
    renderVpnView(data);
    syncVpnFormUi();
  } catch (err) {
    toast(err.message, 'error');
  }
}

let vpnSpeedTimer = null;

async function pollVpnView() {
  if (vpnBusy) return;
  try {
    const data = await api('vpn');
    renderVpnView(data);
    if (data?.speedtest?.status === 'running' && currentPage === 'settings' && settingsTab === 'vpn') {
      if (!vpnSpeedTimer) {
        vpnSpeedTimer = setTimeout(() => { vpnSpeedTimer = null; pollVpnView(); }, 1000);
      }
    }
  } catch {}
}

$('#sideVpnBadge')?.addEventListener('click', () => {
  showPage('settings');
  showSettingsTab('vpn');
});

$('#vpnActiveSelect')?.addEventListener('change', ev => action(async () => {
  const id = ev.currentTarget.value;
  if (!id) return;
  const res = await api('vpn/profile', { action: 'select', id });
  renderVpnView(res.vpn);
  toast('Active VPN profile updated.', 'info');
}, ev.currentTarget));

$('#vpnToggle')?.addEventListener('change', async ev => {
  const want = ev.currentTarget.checked;
  vpnBusy = true;
  renderVpnView(vpnState || {});
  try {
    const res = await api('vpn/toggle', { enabled: want, profile_id: $('#vpnActiveSelect')?.value || '' });
    state.vpn = res.vpn;
    renderVpnView(res.vpn);
    renderOverview();
    toast(want ? 'VPN tunnel connected.' : 'VPN tunnel disconnected.', want ? 'success' : 'info');
    refreshLater(180);
  } catch (err) {
    toast(err.message, 'error');
    await loadVpnView(false);
  } finally {
    vpnBusy = false;
    if (vpnState) renderVpnView(vpnState);
  }
});

$('#vpnConnectionCard')?.addEventListener('click', ev => {
  if (ev.target.closest('#vpnToggleIpMask')) {
    vpnRevealIp = !vpnRevealIp;
    if (vpnState) renderVpnView(vpnState);
    return;
  }
  const copyBtn = ev.target.closest('#vpnCopyIpBtn');
  if (copyBtn && vpnState?.geo?.ip) {
    copyText(vpnState.geo.ip, 'Exit IP copied', copyBtn);
    return;
  }
  const geoBtn = ev.target.closest('#vpnRefreshGeoBtn');
  if (geoBtn) {
    return action(async () => {
      await api('vpn/geo', {});
      await loadVpnView(false);
      toast('VPN location updated.', 'info');
    }, { trigger: geoBtn, busyText: 'Refreshing…' });
  }
  if (ev.target.closest('#vpnSpeedHoldBtn')) {
    $('#holdToggle')?.click();
    return;
  }
  const startBtn = ev.target.closest('#vpnSpeedStartBtn');
  if (startBtn) {
    return action(async () => {
      const consent = !!(vpnState?.speedtest?.consent || state.speedtest?.consent) || !!$('#vpnSpeedConsentCheck')?.checked;
      await api('vpn/speedtest', { action: 'start', accept_terms: consent });
      toast('VPN speed test started.', 'info');
      await loadVpnView(false);
      refreshLater(180);
    }, { trigger: startBtn, busyText: 'Starting…' });
  }
  const cancelBtn = ev.target.closest('#vpnSpeedCancelBtn');
  if (cancelBtn) {
    return action(async () => {
      await api('vpn/speedtest', { action: 'cancel' });
      toast('Stopping VPN speed test…', 'info');
      await loadVpnView(false);
    }, { trigger: cancelBtn, busyText: 'Stopping…' });
  }
});

$$('[data-vpn-proto]').forEach(b => b.onclick = () => {
  vpnProto = b.dataset.vpnProto;
  syncVpnFormUi();
});
$$('[data-vpn-input]').forEach(b => b.onclick = () => {
  vpnInputMode = b.dataset.vpnInput;
  syncVpnFormUi();
});

$('#vpnFileInput')?.addEventListener('change', async ev => {
  const file = ev.currentTarget.files?.[0];
  if (!file) return;
  const text = await file.text();
  $('#vpnConfigText').value = text;
  $('#vpnFileChosen').textContent = `Loaded ${file.name} (${bytes(file.size)})`;
  if (!$('#vpnProfileName').value.trim()) {
    $('#vpnProfileName').value = file.name.replace(/\.(conf|ovpn|txt)$/i, '');
  }
  if (/\.ovpn$/i.test(file.name) || text.includes('<ca>')) {
    vpnProto = 'openvpn';
  } else if (/\[Interface\]/i.test(text)) {
    vpnProto = 'wireguard';
  }
  syncVpnFormUi();
});

$('#vpnProfileForm')?.addEventListener('submit', ev => {
  ev.preventDefault();
  return action(async () => {
    const payload = {
      action: 'save',
      id: vpnEditId,
      name: $('#vpnProfileName').value.trim(),
      protocol: vpnProto,
      input_mode: vpnInputMode,
      config: $('#vpnConfigText').value,
      preserve_lan: $('#vpnPreserveLan').checked,
      use_vpn_dns: $('#vpnUseDns').checked,
      auto_connect: $('#vpnAutoConnect').checked,
    };
    if (vpnProto === 'wireguard' && vpnInputMode === 'fields') {
      payload.fields = {
        private_key: $('#vpnWgPrivKey').value,
        address: $('#vpnWgAddress').value,
        dns: $('#vpnWgDns').value,
        keepalive: $('#vpnWgKeepalive').value,
        public_key: $('#vpnWgPubKey').value,
        preshared_key: $('#vpnWgPsk').value,
        endpoint: $('#vpnWgEndpoint').value,
        allowed_ips: $('#vpnWgAllowed').value,
      };
    } else if (vpnProto === 'openvpn') {
      payload.username = $('#vpnUsername').value;
      payload.password = $('#vpnPassword').value;
      payload.clear_auth = $('#vpnClearAuth').checked;
    }
    const res = await api('vpn/profile', payload);
    resetVpnForm();
    renderVpnView(res.vpn);
    renderOverview();
    toast('VPN profile saved.', 'success');
    refreshLater(140);
  }, { trigger: ev.submitter || $('#vpnSaveBtn'), busyText: 'Saving…' });
});

$('#vpnNewProfileBtn')?.addEventListener('click', resetVpnForm);
$('#vpnCancelEditBtn')?.addEventListener('click', resetVpnForm);

$('#vpnProfilesList')?.addEventListener('click', ev => {
  const useBtn = ev.target.closest('[data-vpn-use]');
  if (useBtn) {
    return action(async () => {
      const res = await api('vpn/profile', { action: 'select', id: useBtn.dataset.vpnUse });
      renderVpnView(res.vpn);
      renderOverview();
      toast('Active VPN profile selected.', 'info');
    }, useBtn);
  }
  const editBtn = ev.target.closest('[data-vpn-edit]');
  if (editBtn) {
    const prof = (vpnState?.profiles || []).find(p => p.id === editBtn.dataset.vpnEdit);
    if (!prof) return;
    vpnEditId = prof.id;
    vpnProto = prof.protocol;
    vpnInputMode = 'paste';
    $('#vpnProfileName').value = prof.name;
    $('#vpnConfigText').value = '';
    $('#vpnConfigText').placeholder = 'Leave blank to keep existing saved config, or paste updated config…';
    $('#vpnPreserveLan').checked = !!prof.preserve_lan;
    $('#vpnUseDns').checked = !!prof.use_vpn_dns;
    $('#vpnAutoConnect').checked = !!prof.auto_connect;
    $('#vpnClearAuthWrap').hidden = !(prof.protocol === 'openvpn' && prof.has_auth);
    $('#vpnClearAuth').checked = false;
    syncVpnFormUi();
    $('#vpnProfileName').focus();
    return;
  }
  const delBtn = ev.target.closest('[data-vpn-delete]');
  if (delBtn) {
    const prof = (vpnState?.profiles || []).find(p => p.id === delBtn.dataset.vpnDelete);
    return action(async () => {
      const ok = await uiMessage(`Delete VPN profile "${prof?.name || delBtn.dataset.vpnDelete}" and its stored key/credentials?`, {
        title: 'Delete VPN Profile',
        accept: 'Delete',
        danger: true,
      });
      if (!ok) return;
      const res = await api('vpn/profile', { action: 'delete', id: delBtn.dataset.vpnDelete });
      if (vpnEditId === delBtn.dataset.vpnDelete) resetVpnForm();
      renderVpnView(res.vpn);
      renderOverview();
      toast('VPN profile deleted.', 'info');
      refreshLater(140);
    }, delBtn);
  }
});

syncVpnFormUi();
