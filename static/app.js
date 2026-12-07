let queueLane="all";
'use strict';
const $ = (q, root = document) => root.querySelector(q);
const $$ = (q, root = document) => [...root.querySelectorAll(q)];
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const E = escapeHTML;
let selectedPlatform='instagram', settingsTab='general', toolPlatform='instagram';
let fileSort=localStorage.getItem('zedair-file-sort')||'date-desc';
if(!['date-desc','date-asc','name-asc','name-desc','size-desc','size-asc'].includes(fileSort))fileSort='date-desc';
let filePageSize=Number(localStorage.getItem('zedair-page-size'))||24;
if(![24,50,100].includes(filePageSize))filePageSize=24;
let lastFullRefresh=0,visibilityGeneration=0,refreshFailures=0;
let queueOffset=0,queuePageSize=Number(localStorage.getItem('zedair-queue-page-size'))||10;
if(![10,25,50].includes(queuePageSize))queuePageSize=10;
const selectedJobs=new Set();let visibleQueueIds=[],queueBulkBusy=false;
const selectedFiles=new Map();let organizeItems=[];
let previewPath='',previewKind='',previewRequest=0,previewBusy=false;
let fileView=localStorage.getItem('zedair-file-view')==='grid'?'grid':'list',fileOffset=0,fileEntries=[],fileTotal=0,fileRequest=0,loadedFilePath=null;
let csrf = '', state = null, page = 'queue', filter = 'all', filePath = '', folderPath = '', folderTarget = '', cookieSlot = '', timer, toastTimer, busy = false;
const bytes = n => { n=Number(n)||0; const units=['B','KiB','MiB','GiB','TiB']; let i=0; while(n>=1024&&i<4){n/=1024;i++;} return `${n.toFixed(i>1?1:0)} ${units[i]}`; };
const eta = n => {
  if(typeof n!=='number'||!Number.isFinite(n)||n<0)return '—';
  const s=Math.ceil(n),d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);
  return d?`${d}d ${h}h`:h?`${h}h ${m}m`:m?`${m}m ${s%60}s`:`${s}s`;
};
function transferInfo(j){
  if(j.transfer_state==='finishing')return 'Merging / finishing · ETA —';
  if(j.transfer_state==='waiting')return 'Waiting for data · ETA —';
  if(j.transfer_state==='connecting')return 'Connecting · ETA —';
  const known=Number.isFinite(j.eta)&&j.eta>=0&&Number.isFinite(j.speed)&&j.speed>0;
  return `${bytes(j.speed)}/s · ETA ${known?eta(j.eta)+' · current file':'—'}`;
}
const appDate = n => new Date(n*1000).toLocaleString(undefined,{timeZone:state?.settings?.timezone||'Asia/Kolkata'});
const labels = {running:'Downloading',queued:'Queued',retry:'Retry waiting',blocked:'Waiting for SSD',paused:'Paused',done:'Finished',error:'Needs attention',cancelled:'Cancelled'};
const symbols = {video:'↙',instagram:'▦',threads:'@'};
const toastLabels={success:'Success',error:'Error',warning:'Warning',info:'Info'};
let toastDialogs=[];
function hideToast(){
  const el=$('#toast');clearTimeout(toastTimer);
  if(typeof el.hidePopover==='function'&&el.matches(':popover-open'))el.hidePopover();
  el.hidden=true;
}
function raiseToast(){
  const el=$('#toast');if(el.hidden)return;
  toastDialogs=toastDialogs.filter(dialog=>dialog.open);
  const parent=toastDialogs.at(-1)||document.body;
  if(typeof el.hidePopover==='function'&&el.matches(':popover-open'))el.hidePopover();
  if(el.parentElement!==parent)parent.appendChild(el);
  if(typeof el.showPopover==='function')el.showPopover();
  else el.removeAttribute('popover');
}
function toast(text,type='success'){
  const el=$('#toast');type=Object.hasOwn(toastLabels,type)?type:'info';
  el.dataset.type=type;el.setAttribute('role',type==='error'?'alert':'status');
  el.setAttribute('aria-live',type==='error'?'assertive':'polite');
  $('#toastLabel').textContent=toastLabels[type];$('#toastText').textContent=String(text??'');
  el.hidden=false;raiseToast();clearTimeout(toastTimer);toastTimer=setTimeout(hideToast,7000);
}
$('#toastClose').onclick=hideToast;
async function api(path, data, options={}){
  // Bound read requests so a stalled connection cannot freeze startup/polling.
  // Never retry mutations: a lost response does not mean the operation failed.
  const controller=new AbortController(),read=data===undefined;
  const relay=()=>controller.abort(options.signal?.reason);
  if(options.signal?.aborted)relay();else options.signal?.addEventListener('abort',relay,{once:true});
  const deadline=read?setTimeout(()=>controller.abort(),15000):null;
  try{
    const response=await fetch('/api/'+path,{signal:controller.signal,method:read?'GET':'POST',cache:'no-store',headers:read?{}:{'Content-Type':'application/json','X-Zedair-CSRF':csrf},body:read?undefined:JSON.stringify(data)});
    let result;
    try{result=await response.json();}catch(error){
      if(controller.signal.aborted)throw error;
      throw new Error(response.status===503?'Laptop is busy. Retrying shortly.':'Server returned an unreadable response (HTTP '+response.status+').');
    }
    if(!response.ok){if(response.status===401&&!path.startsWith('login')&&path!=='auth')await showAuth();throw new Error(result.error||'Request failed (HTTP '+response.status+').');}
    return result;
  }catch(error){
    if(controller.signal.aborted&&!options.signal?.aborted)throw new Error('Laptop did not respond within 15 seconds. Check its network connection.');
    throw error;
  }finally{clearTimeout(deadline);options.signal?.removeEventListener('abort',relay);}

}
async function action(fn){ try{await fn();}catch(error){toast(error.message,'error');} }
function openDialog(id){const dialog=$('#'+id);if(id==='downloadDialog'&&typeof setDownloadStep==='function')setDownloadStep(0);for(const form of $$('form',dialog))form.noValidate=true; if(!dialog.open)dialog.showModal();toastDialogs=toastDialogs.filter(d=>d!==dialog);toastDialogs.push(dialog);raiseToast();}
function closeDialog(dialog){if(dialog.id==='previewDialog')clearPreview();dialog.close();raiseToast();}
function uiMessage(text,{title='Confirm',accept='Confirm',input=false,danger=false,value='',allowEmpty=false}={}){
  if($('#messageDialog').open)return Promise.resolve(input?null:false);
  $('#messageTitle').textContent=title;$('#messageText').textContent=text;$('#messageAccept').textContent=accept;
  $('#messageAccept').classList.toggle('danger',danger);$('#messageInputLabel').hidden=!input;$('#messageInput').value=value;
  return new Promise(resolve=>{const dialog=$('#messageDialog');let result=input?null:false;
    $('#messageForm').onsubmit=event=>{event.preventDefault();if(input&&!allowEmpty&&!$('#messageInput').value.trim()){toast('Enter a folder name.','warning');$('#messageInput').focus();return;}result=input?$('#messageInput').value.trim():true;dialog.close();};
    $('#messageCancel').onclick=()=>dialog.close();dialog.addEventListener('close',()=>resolve(result),{once:true});
    openDialog('messageDialog');(input?$('#messageInput'):$('#messageCancel')).focus();
  });
}
function engineName(j){return j.kind==='instagram'?'Instagram engine':j.kind==='threads'?'Threads engine':j.engine==='browser'?'Browser engine':j.engine==='page'?'Page engine':j.engine==='direct'?'HTTP file engine':j.engine==='gallery'?'Gallery engine':'Video engine';}
function jobMatches(j,type){return type==='all'||type==='active'&&j.status==='running'||type==='waiting'&&['queued','blocked'].includes(j.status)&&!j.attempts||type==='retrying'&&(j.status==='retry'||['queued','blocked'].includes(j.status)&&j.attempts>0)||type==='paused'&&j.status==='paused'||type==='error'&&j.status==='error'||type==='done'&&['done','cancelled'].includes(j.status);}
function empty(icon,title,message,button=''){return `<div class="empty"><div class="empty-icon">${icon}</div><h3>${E(title)}</h3><p>${E(message)}</p>${button}</div>`;}
function button(symbol,title,attrs){return `<button class="icon-button" title="${E(title)}" aria-label="${E(title)}" ${attrs}>${symbol}</button>`;}
function shortFolder(job){return ['Zedair',job.folder,job.subdir].filter(Boolean).join('/');}
function parent(path){return path.split('/').slice(0,-1).join('/');}
function join(...parts){return parts.filter(Boolean).join('/');}
async function showAuth(){
  clearTimeout(timer);
  const auth=await api('auth'); csrf=auth.csrf;
  $('#auth').hidden=auth.authenticated;
  if(auth.authenticated){
    $('#identity').textContent='Signed in as '+auth.username;
    if(!await refresh()){throw new Error('Could not load download status. Retrying shortly.');}
    $('#shell').hidden=false;$('#shell').inert=false;
    clearTimeout(timer);timer=setTimeout(()=>refresh(true),4000);return;
  }
  $('#shell').hidden=true;$('#shell').inert=true;
  $('#setupLabel').hidden=!auth.setup; $('#authForm').dataset.setup=String(auth.setup);
  $('#authTitle').textContent=auth.setup?'Make this desk yours.':'Welcome back.';
  $('#authEyebrow').textContent=auth.setup?'FIRST-TIME SETUP':'PRIVATE ACCESS';
  $('#authDescription').textContent=auth.setup?'Create your superuser account. Use the setup key printed by the installer.':'Sign in to your download desk.';
  $('#authSubmit').textContent=auth.setup?'Create superuser ↗':'Open desk ↗';
  $('#passwordHint').textContent=auth.setup?'Use at least 12 characters. Login sessions last 35 days.':'Stay signed in for 35 days on this browser.';
  $('#authForm [name=password]').minLength=auth.setup?12:1;
  $('#authForm [name=password]').autocomplete=auth.setup?'new-password':'current-password';
}
async function refresh(tick=false){
  if(busy)return;busy=true;clearTimeout(timer);const generation=visibilityGeneration;
  try{
    if(tick&&!document.hidden&&page==='queue'&&state?.jobs.some(j=>j.status==='running')&&Date.now()-lastFullRefresh<4000){
      const progress=await api('progress');
      const old=state.jobs.filter(j=>j.status==='running').map(j=>j.id).sort().join(',');
      if(progress.jobs.map(j=>j.id).sort().join(',')===old){for(const live of progress.jobs)Object.assign(state.jobs.find(j=>j.id===live.id),live);renderJobs(true);renderOverview();return true;}
    }
    const initial=!state;state=await api('state');lastFullRefresh=Date.now();refreshFailures=0; $('#connection').textContent='● Connected';$('#connection').classList.remove('offline');
    renderOverview(); if(initial&&page!=='queue')await setPage(page); if(page==='queue')renderJobs(); if(page==='torrents')renderTorrents(); if(page==='speed')renderSpeed(); if(page==='tools')renderProfileJobs(); if(page==='settings'&&settingsTab==='system'&&!document.hidden)await renderSystem();
    return true;
  }catch(error){if(document.hidden||generation!==visibilityGeneration)return false;if(++refreshFailures<2)return false;$('#connection').textContent='● Reconnecting';$('#connection').classList.add('offline');$('#connection').title=error.message;return false;}
  finally{busy=false;if(!$('#shell').hidden)timer=setTimeout(()=>refresh(true),document.hidden?15000:page==='queue'&&state?.jobs.some(j=>j.status==='running')?1000:4000);}
}
function renderOverview(){
  const s=state, jobs=s.jobs;
  $('#appVersion').textContent='v'+s.version;
  renderTelegramStatus(s.telegram_result||{});
  const running=jobs.filter(j=>j.status==='running'), torrents=s.torrents.filter(t=>t.status===4);const total=$('#aggregateSpeed');if(total){total.hidden=running.length+torrents.length<2;total.textContent='↓ '+bytes(running.reduce((n,j)=>n+(Number(j.speed)||0),0)+torrents.reduce((n,t)=>n+(Number(t.rateDownload)||0),0))+'/s total';}
  $('#navCount').textContent=jobs.filter(j=>['queued','running','retry','blocked'].includes(j.status)).length;
  $('#torrentCount').textContent=s.torrents.length;
  $('#statActive').textContent=jobs.filter(j=>j.status==='running').length+s.torrents.filter(t=>[4,6].includes(t.status)).length;
  $('#statQueued').textContent=jobs.filter(j=>['queued','retry','blocked'].includes(j.status)).length;
  $('#statDone').textContent=jobs.filter(j=>j.status==='done').length;
  $('#statFree').textContent=s.storage.total?bytes(s.storage.free):'Offline';
  $('#storageCaption').textContent=s.storage.total?`free of ${bytes(s.storage.total)} · Zedair/`:'SSD not mounted';
  $('#diskFill').style.width=s.storage.total?100*(1-s.storage.free/s.storage.total)+'%':'0%';
  $('#storageAlert').hidden=s.storage.ready&&!s.settings.hold&&!s.queue_resource_notice;
  $('#storageAlert').textContent=s.settings.hold?'Queue is held. Active transfers are stopping; resume when you are ready.':s.storage.reason||s.queue_resource_notice||'';
  $('#holdBtn').textContent=s.settings.hold?'▶ Resume queue':'Ⅱ Hold queue';
}
function updateQueueSelection(){
  const jobs=state.jobs.filter(j=>selectedJobs.has(j.id));
  $('#queueSelectionCount').textContent=selectedJobs.size+' selected';
  $('#clearQueueSelection').hidden=!selectedJobs.size;
  $('#selectedQueueActions').hidden=selectedJobs.size<2;
  const check=$('#selectQueuePage'),n=visibleQueueIds.filter(id=>selectedJobs.has(id)).length;
  check.checked=!!n&&n===visibleQueueIds.length;check.indeterminate=n>0&&n<visibleQueueIds.length;check.disabled=!visibleQueueIds.length||queueBulkBusy;
  const allowed={pause:['running','queued','retry','blocked'],start:['paused'],retry:['error','retry','cancelled'],first:['queued','retry','blocked','paused']};
  for(const button of $$('[data-queue-bulk]'))button.disabled=queueBulkBusy||!jobs.some(j=>button.dataset.queueBulk==='remove'||allowed[button.dataset.queueBulk].includes(j.status));
  for(const input of $$('[data-select-job]')){input.checked=selectedJobs.has(input.dataset.selectJob);input.disabled=queueBulkBusy;input.closest('.job').classList.toggle('queue-selected',input.checked);}
}
$('#selectQueuePage').onchange=event=>{for(const id of visibleQueueIds)event.target.checked?selectedJobs.add(id):selectedJobs.delete(id);updateQueueSelection();};
$('#clearQueueSelection').onclick=()=>{selectedJobs.clear();updateQueueSelection();};
document.addEventListener('change',event=>{const id=event.target.dataset.selectJob;if(id){event.target.checked?selectedJobs.add(id):selectedJobs.delete(id);updateQueueSelection();}});
async function selectedQueueAction(actionName){
  if(queueBulkBusy||selectedJobs.size<2)return;
  const ids=[...selectedJobs];
  if(ids.length>500)throw Error('Select no more than 500 queue entries at a time.');
  queueBulkBusy=true;updateQueueSelection();
  try{
    if(actionName==='remove'&&!await uiMessage(`Remove ${ids.length} selected queue entries? Active transfers will stop. Downloaded and partial files will stay.`,{title:'Delete selected entries',accept:'Delete entries',danger:true}))return;
    const r=await api('jobs/selected',{ids,action:actionName,confirm:actionName==='remove'});
    for(const id of ids)selectedJobs.delete(id);
    toast(`${r.count} queue item(s) updated.`+(r.skipped?` ${r.skipped} skipped because their state changed or the action does not apply.`:'')+(r.held&&['start','retry'].includes(actionName)?' Queue is held; release Hold queue to start transfers.':''),r.skipped||r.held&&['start','retry'].includes(actionName)?'warning':'success');
    await refresh();
  }finally{queueBulkBusy=false;updateQueueSelection();}
}
function renderJobs(fast=false){
  $('#pauseAll').hidden=!['all','active'].includes(filter);$('#pauseWaiting').hidden=filter!=='waiting';$('#pauseRetrying').hidden=filter!=='retrying';$('#clearTab').hidden=!['retrying','paused','error'].includes(filter);$('#clearHistory').hidden=filter!=='done';$('#clearWaiting').hidden=filter!=='waiting';$('#startAll').hidden=filter!=='paused';$('#retryAll').hidden=filter!=='error';
  if(typeof renderBatches==='function')renderBatches();
  if(fast){for(const j of state.jobs.filter(j=>j.status==='running')){const node=$('[data-progress-job="'+j.id+'"]');if(!node)continue;const percent=Math.max(0,Math.min(100,Number(j.progress)||0));$('.job-title',node).textContent=j.name;$('.engine-badge',node).textContent=engineName(j);$('.job-state span:last-child',node).textContent=j.profile_mode?'Working…':percent.toFixed(1)+'%';$('.progress i',node).style.width=percent+'%';$('.job-speed',node).textContent=j.profile_mode?`${j.items||0} files this job · ${j.profile_mode} · total unknown`:transferInfo(j);}return;}

  const query=$('#searchJobs').value.trim().toLowerCase();
  for(const b of $$('[data-filter]')){const count=state.jobs.filter(j=>(queueLane==="all"||(j.queue_lane||"base")===queueLane)&&jobMatches(j,b.dataset.filter)).length;const label={all:'All',active:'Active',waiting:'Waiting',retrying:'Retrying',paused:'Paused',error:'Attention',done:'Finished'}[b.dataset.filter];b.innerHTML=label+(count?`<span class="tab-count">${count}</span>`:'');}
  const batch=$('#batchFilter').value;
  const jobs=state.jobs.filter(j=>(queueLane==="all"||(j.queue_lane||"base")===queueLane)&&(!query||`${j.name} ${j.url} ${j.folder}`.toLowerCase().includes(query))&&jobMatches(j,filter)&&(!batch||(batch==='legacy'?!j.batch_id:j.batch_id===batch)));
  const eligibleIds=new Set(jobs.map(j=>j.id));for(const id of selectedJobs)if(!eligibleIds.has(id))selectedJobs.delete(id);
  if(!jobs.length){visibleQueueIds=[];updateQueueSelection();$('#queuePageLabel').textContent='0 of 0';$('#queuePrev').disabled=true;$('#queueNext').disabled=true;$('#jobs').innerHTML=empty('↙',state.jobs.length?'No matches here.':'No downloads yet.',state.jobs.length?'Try another filter or search.':'Add a link to start downloading.',state.jobs.length?'':'<button class="secondary" data-open="downloadDialog">＋ Add download</button>');return;}
  if(queueOffset>=jobs.length)queueOffset=Math.max(0,Math.floor((jobs.length-1)/queuePageSize)*queuePageSize);
  $('#queuePrev').disabled=queueOffset===0;$('#queueNext').disabled=queueOffset+queuePageSize>=jobs.length;$('#queuePageSize').value=queuePageSize;$('#queuePageLabel').textContent=`${queueOffset+1}–${Math.min(queueOffset+queuePageSize,jobs.length)} of ${jobs.length}`;
  visibleQueueIds=jobs.slice(queueOffset,queueOffset+queuePageSize).map(j=>j.id);
  const rowsHTML=jobs.slice(queueOffset,queueOffset+queuePageSize).map(j=>{
    const active=['queued','running','retry','blocked'].includes(j.status);
    const info=j.profile_mode?`${j.items||0} files this job · ${j.profile_mode} · ${j.status==='running'?'total unknown':labels[j.status]||j.status}`:j.status==='running'?transferInfo(j):j.status==='retry'?`Retry in ${eta(Math.max(1,j.next_try-Date.now()/1000))}`:j.status==='done'?(j.remote?'On '+j.remote+':':'On the SSD'):`Attempt ${j.attempts} · ${engineName(j)}`;
    const percent=Math.max(0,Math.min(100,Number(j.progress)||0));
    return `<article class="job" data-progress-job="${j.id}"><div class="queue-select-icon"><label class="queue-item-select"><input type="checkbox" data-select-job="${j.id}" aria-label="Select ${E(j.name)}"><span>Select</span></label><div class="source-icon ${E(j.kind)}"><img class="queue-favicon" src="/api/favicon?id=${j.id}" alt=""><span class="source-fallback" aria-hidden="true">${symbols[j.kind]||'↙'}</span></div></div><div class="job-info"><span class="job-title" title="${E(j.name)}">${E(j.name)}</span><div class="job-meta" title="${E(shortFolder(j))}">${E(shortFolder(j))}</div><span class="engine-badge">${E(engineName(j))}</span>${j.status==='error'?`<span class="attention-note">${E(j.detail)}</span>`:''}</div><div class="job-progress"><div class="job-state"><span class="pill ${E(j.status)}">${E(labels[j.status]||j.status)}</span><span>${j.status==='running'?(j.profile_mode?'Working…':percent.toFixed(1)+'%'):''}</span></div><div class="progress"><i style="width:${percent}%"></i></div><div class="job-speed">${E(info)}</div></div><div class="job-controls">${active?button('Ⅱ','Pause',`data-job="${j.id}" data-action="pause"`):j.status!=='done'?button('▶','Resume / retry',`data-job="${j.id}" data-action="retry"`):button('▤','Open destination',`data-job-folder="${E(join(j.folder,j.subdir))}"`)}${button('⋯','Details and log',`data-detail="${j.id}"`)}${button('×','Remove from queue',`data-job="${j.id}" data-action="remove"`)}</div></article>`;
  }).join('');
  reconcileJobs(rowsHTML);updateQueueSelection();
}
function renderTorrents(){
  $('#torrentAlert').hidden=!state.torrent_error;$('#torrentAlert').textContent=state.torrent_error;
  if(!state.torrents.length){$('#torrents').innerHTML=empty('⇄','No torrents yet.','Add a magnet link or upload a .torrent file. Files download directly into your chosen SSD folder.');return;}
  const status=['Paused','Verify queued','Verifying','Queued','Downloading','Seed queued','Seeding'];
  $('#torrents').innerHTML=state.torrents.map(t=>`<article class="job torrent-job">${[4,6].includes(t.status)?'<span class="torrent-active-dot" title="Active: downloading or seeding" aria-label="Active torrent"></span>':''}<div class="source-icon torrent">⇄</div><div class="torrent-info"><div class="job-title">${E(t.name)}</div><div class="job-meta">${bytes(t.totalSize)} <b>·</b> Peers ${t.peersConnected||0} · ↓ ${t.peersSendingToUs||0} · ↑ ${t.peersGettingFromUs||0} <b>·</b> Ratio ${Number(t.uploadRatio||0).toFixed(2)}</div>${t.errorString?`<p class="form-error">${E(t.errorString)}</p>`:''}</div><div class="job-progress"><div class="job-state"><span class="pill ${t.status===4?'running':''}">${E(status[t.status]||'Waiting')}</span><span>${(100*t.percentDone).toFixed(1)}%</span></div><div class="progress"><i style="width:${100*t.percentDone}%"></i></div><div class="job-speed">↓ ${bytes(t.rateDownload)}/s · ↑ ${bytes(t.rateUpload)}/s</div></div><div class="job-controls">${button(t.status===0?'▶':'Ⅱ',t.status===0?'Resume':'Pause',`data-torrent="${E(t.hashString)}" data-action="${t.status===0?'resume':'pause'}"`)}${button('▤','Select files',`data-torrent-files="${E(t.hashString)}"`)}${button('×','Remove torrent, keep files',`data-torrent="${E(t.hashString)}" data-action="remove"`)}</div></article>`).join('');
}
async function setPage(next){
  page=next; for(const name of ['queue','torrents','files','tools','speed','settings'])$('#'+name+'Page').hidden=name!==next;
  $$('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===next));
  $('#pageCrumb').textContent=next==='queue'?'DOWNLOADS':next.toUpperCase();
  if(!state)return;
  if(next==='queue')renderJobs();if(next==='torrents')renderTorrents();if(next==='files')await loadFiles();if(next==='settings')renderSettings();if(next==='speed')renderSpeed();if(next==='tools'){renderTools();renderProfileJobs();}
}
let sizeSortPoll,fileLoadController,previewPoll,previewAttempts=0,fileHistory=[''],fileHistoryIndex=0,fileSearchTimer;
function fileNavigate(path,history=true){if(history&&fileHistory[fileHistoryIndex]!==path){fileHistory.splice(fileHistoryIndex+1);fileHistory.push(path);fileHistoryIndex=fileHistory.length-1;}filePath=path;$('#fileSearch').value='';return loadFiles();}
$('#filesBack').onclick=()=>action(()=>{if(fileHistoryIndex>0)return fileNavigate(fileHistory[--fileHistoryIndex],false);});
$('#filesForward').onclick=()=>action(()=>{if(fileHistoryIndex+1<fileHistory.length)return fileNavigate(fileHistory[++fileHistoryIndex],false);});
$('#fileSearch').oninput=()=>{clearTimeout(fileSearchTimer);fileSearchTimer=setTimeout(()=>{fileOffset=0;action(loadFiles);},250);};
async function loadFiles(){
  clearTimeout(previewPoll);clearTimeout(sizeSortPoll);previewAttempts=0;
  if(fileLoadController)fileLoadController.abort();fileLoadController=new AbortController();
  if(loadedFilePath!==filePath){fileOffset=0;loadedFilePath=filePath;selectedFiles.clear();}
  const request=++fileRequest;
  const bits=filePath?filePath.split('/'):[];$('#filePath').innerHTML=['<button class="text-button" data-file-folder="">Zedair</button>',...bits.map((n,i)=>`<span>/</span><button class="text-button" data-file-folder="${E(bits.slice(0,i+1).join('/'))}">${E(n)}</button>`)].join('');$('#filesUp').disabled=!filePath;$('#filesBack').disabled=fileHistoryIndex===0;$('#filesForward').disabled=fileHistoryIndex+1>=fileHistory.length;
  try{const result=await api('folders?path='+encodeURIComponent(filePath)+'&search='+encodeURIComponent($('#fileSearch').value)+'&offset='+fileOffset+'&limit='+filePageSize+'&sort='+fileSort.split('-')[0]+'&order='+fileSort.split('-')[1],undefined,{signal:fileLoadController.signal});if(request!==fileRequest)return;
    fileEntries=result.entries;fileTotal=result.total??result.entries.length;
    if(!fileEntries.length&&fileOffset){fileOffset=Math.max(0,fileOffset-filePageSize);return loadFiles();}
    for(const entry of fileEntries){const key=join(filePath,entry.name);if(selectedFiles.has(key)&&selectedFiles.get(key)!==entry.stamp)selectedFiles.delete(key);}
    renderFiles();schedulePreviewPoll();
    if(result.sizes_pending){$('#fileList').insertAdjacentHTML('afterbegin','<p class="hint">Scanning subfolder sizes… sorting will update automatically.</p>');sizeSortPoll=setTimeout(()=>{if(page==='files'&&request===fileRequest)action(loadFiles);},2000);}
    if(result.sizes_error)$('#fileList').insertAdjacentHTML('afterbegin',`<p class="form-error">${E(result.sizes_error)}</p>`);
  }catch(error){if(request===fileRequest)$('#fileList').innerHTML=empty('!','Storage unavailable',error.message);}
}
function schedulePreviewPoll(){
  clearTimeout(previewPoll);
  if(page==='files'&&fileEntries.some(e=>e.thumbnail_state==='pending')&&previewAttempts<60)previewPoll=setTimeout(refreshFilePreviews,5000);
}
async function refreshFilePreviews(){
  if(page!=='files')return;
  if(document.hidden||$('dialog[open]')){schedulePreviewPoll();return;}
  const request=fileRequest,path=filePath,names=fileEntries.filter(e=>e.thumbnail_state==='pending').map(e=>e.name);
  if(!names.length)return;
  previewAttempts++;
  try{
    const r=await api('thumbnails?path='+encodeURIComponent(path)+names.map(n=>'&name='+encodeURIComponent(n)).join(''));
    if(request!==fileRequest||page!=='files')return;
    for(const update of r.entries){
      const entry=fileEntries.find(e=>e.name===update.name);if(!entry)continue;Object.assign(entry,update);
      const tile=$$('[data-preview-file]',$('#fileList')).find(el=>el.dataset.previewFile===join(path,entry.name));
      const box=tile?.querySelector(':scope > span');if(!box)continue;
      if(entry.thumbnail){box.classList.remove('placeholder');box.innerHTML=`<img ${fileView==='list'?'class="row-thumbnail"':''} src="/api/thumbnail?path=${encodeURIComponent(join(path,entry.name))}&v=${encodeURIComponent(entry.thumbnail_version)}" loading="lazy" decoding="async" alt="${E(entry.name)}">`;}
      else if(entry.thumbnail_state==='unavailable'){box.innerHTML='<small>Preview unavailable</small>';}
    }
  }catch(error){/* A temporary disconnect does not discard the visible folder. */}
  if(request===fileRequest)schedulePreviewPoll();
}
function renderFiles(){
  $('#fileSort').value=fileSort;$('#filePageSize').value=String(filePageSize);$('#deleteFolder').disabled=!filePath;
  $('#fileList').classList.toggle('file-grid',fileView==='grid');
  $$('[data-file-view]').forEach(b=>{b.classList.toggle('selected',b.dataset.fileView===fileView);b.setAttribute('aria-pressed',String(b.dataset.fileView===fileView));});
  $('#filesCount').textContent=fileTotal+' items';$('#filesPrev').disabled=fileOffset===0;$('#filesNext').disabled=fileOffset+filePageSize>=fileTotal;
  $('#filesPageLabel').textContent=fileTotal?`${fileOffset+1}–${Math.min(fileOffset+filePageSize,fileTotal)} of ${fileTotal}`:'No files';
  $('#fileList').innerHTML=fileEntries.length?fileEntries.map(entry=>{
    const path=join(filePath,entry.name),attrs=entry.directory?`data-file-folder="${E(path)}"`:`data-preview-file="${E(path)}" data-preview-kind="${E(entry.preview)}"`;
    const icon=entry.thumbnail?`<img class="row-thumbnail" src="/api/thumbnail?path=${encodeURIComponent(path)}&v=${encodeURIComponent(entry.thumbnail_version||entry.stamp)}" loading="lazy" alt="">`:entry.directory?'▰':entry.preview==='video'?'<small title="Preview pending">…</small>':entry.preview==='image'?'▧':entry.preview==='audio'?'♫':'▤';
    const selection=entry.directory?'':`<label class="file-select"><input type="checkbox" data-select-file="${E(path)}" data-stamp="${E(entry.stamp)}" aria-label="Select ${E(entry.name)}" ${selectedFiles.has(path)?'checked':''}></label>`;
    const actions=entry.directory?`<div class="file-actions"><button class="secondary compact" data-rename-folder="${E(path)}" data-stamp="${E(entry.stamp)}">Rename</button></div>`:`<div class="file-actions">${entry.preview==='image'?`<button class="secondary compact" data-set-cover="${E(path)}" data-stamp="${E(entry.stamp)}">Set folder cover</button>`:''}<button class="secondary compact" data-rename-file="${E(path)}" data-stamp="${E(entry.stamp)}">Rename</button><a class="secondary compact" href="/api/file?path=${encodeURIComponent(path)}" download aria-label="Download ${E(entry.name)}">Download</a><button class="secondary compact danger" data-delete-file="${E(path)}" data-stamp="${E(entry.stamp)}" aria-label="Delete ${E(entry.name)}">Delete</button></div>`;
    if(fileView==='grid'){
      const media=entry.thumbnail?`<span class="file-thumb"><img src="/api/thumbnail?path=${encodeURIComponent(path)}&v=${encodeURIComponent(entry.thumbnail_version||entry.stamp)}" loading="lazy" decoding="async" alt="${E(entry.name)}"></span>`:entry.preview==='image'?`<span class="file-thumb"><span class="thumb-fallback">▧</span><img src="/api/preview?path=${encodeURIComponent(path)}" loading="lazy" decoding="async" alt="${E(entry.name)}"></span>`:`<span class="file-thumb placeholder"><span>${icon}</span><small>${entry.directory?'FOLDER':entry.preview==='video'?(entry.thumbnail_state==='unavailable'?'PREVIEW UNAVAILABLE':'CREATING PREVIEW…'):entry.preview==='audio'?'AUDIO':'FILE'}</small></span>`;
      const tag=entry.directory||entry.preview?'button':'div';
      return `<article class="file-card ${selectedFiles.has(path)?'is-selected':''}">${selection}<${tag} class="file-tile" ${tag==='button'?attrs:''}>${media}<strong>${E(entry.name)}</strong><small>${entry.directory?(entry.size_scanned?bytes(entry.size)+' in folder':'Open folder'):bytes(entry.size)}</small></${tag}>${actions}</article>`;
    }
    if(entry.directory)return `<div class="file-entry folder-entry"><button class="file-row" ${attrs}><span>${icon}</span><strong>${E(entry.name)}</strong><small>${entry.size_scanned?bytes(entry.size)+' · ':''}Open folder →</small></button>${actions}</div>`;
    const tag=entry.preview?'button':'div';return `<div class="file-entry ${selectedFiles.has(path)?'is-selected':''}">${selection}<${tag} class="file-row" ${tag==='button'?attrs:''}><span>${icon}</span><strong>${E(entry.name)}${entry.preview?'<span class="file-preview-label"> · Preview</span>':''}</strong><small>${bytes(entry.size)}</small></${tag}>${actions}</div>`;
  }).join(''):empty('▤','This folder is empty.','');
  renderSelection();
}
$('#fileSort').value=fileSort;
$('#fileSort').onchange=()=>{fileSort=$('#fileSort').value;localStorage.setItem('zedair-file-sort',fileSort);fileOffset=0;loadFiles();};
$('#filePageSize').value=String(filePageSize);
$('#filePageSize').onchange=()=>{filePageSize=Number($('#filePageSize').value);localStorage.setItem('zedair-page-size',String(filePageSize));fileOffset=0;loadFiles();};
$('#filesPrev').onclick=()=>{fileOffset=Math.max(0,fileOffset-filePageSize);loadFiles();};
$('#filesNext').onclick=()=>{fileOffset+=filePageSize;loadFiles();};
document.addEventListener('error',event=>{if(event.target.matches?.('.file-thumb img'))event.target.remove();},true);
async function loadFolders(){
  $('#folderPath').textContent='Zedair/'+folderPath;$('#folderUp').disabled=!folderPath;
  const result=await api('folders?path='+encodeURIComponent(folderPath)+'&sort=name&order=asc');
  const dirs=result.entries.filter(e=>e.directory);
  $('#folderList').innerHTML=dirs.length?dirs.map(e=>`<button class="file-row" data-folder="${E(join(folderPath,e.name))}"><span>▰</span><strong>${E(e.name)}</strong><small>→</small></button>`).join(''):empty('▤','No subfolders.','Use this folder, or create one below.');
}
const platformNames={youtube:'YouTube',facebook:'Facebook',reddit:'Reddit',instagram:'Instagram',x:'X / Twitter',threads:'Threads',other:'Other websites'};
function selectSettingsTab(tab){
  settingsTab=tab; if(tab==='cleaner')action(loadCleaner); if(tab==='system'){renderSystem();action(loadSchedules);}if(tab==='backup')action(loadCloud);if(tab==='activity')action(()=>loadActivity());if(tab==='engines'){action(()=>loadPackages());action(loadPlugins);}if(tab==='usage')action(loadUsage); $$('[data-settings-tab]').forEach(b=>b.classList.toggle('selected',b.dataset.settingsTab===tab));
  $$('[data-settings-panel]').forEach(p=>p.hidden=p.dataset.settingsPanel!==tab);
}
function renderSettings(){
  action(loadTimezone);if(timezoneLoaded)$('#globalTimezone').value=state.settings.timezone;
  $$('.schedule-zone').forEach(el=>el.textContent='Time · '+state.settings.timezone);
  $('#engineVersions').innerHTML=Object.entries(state.engine_versions||{}).map(([key,value])=>`<p><strong>${E(key)}</strong> · ${E(value)}</p>`).join('');
  buildSettingControls();
  Object.entries(state.settings).forEach(([k,v])=>{const field=$(`[name="${k}"]`,$('#settingsForm'));if(field&&!savingSettings.has(k)&&field!==document.activeElement){if(field.type==='checkbox')field.checked=Boolean(v);else if(field.type==='range')setRange(field,v);else field.value=v;}});
  $('#telegramTokenStatus').textContent=state.settings.telegram_token_set?'Token saved · hidden':'No token saved';
  selectSettingsTab(settingsTab);renderPlatform();
}
function renderPlatform(){
  const key=selectedPlatform,p=state.platforms[key],c=state.cookie_status[key];
  $('#platformTabs').innerHTML=Object.entries(platformNames).map(([k,n])=>`<button class="${k===key?'selected':''}" data-platform="${k}">${n}</button>`).join('');
  const check=(name,label)=>`<label class="check"><input type="checkbox" name="${name}" ${p[name]?'checked':''}>${label}</label>`;
  const select=(name,label,choices)=>`<label>${label}<select name="${name}">${choices.map(([v,t])=>`<option value="${v}" ${p[name]===v?'selected':''}>${t}</option>`).join('')}</select></label>`;
  let fields=check('enabled','Enable this platform')+`<label>Platform folder<input name="folder" value="${E(p.folder)}" placeholder="${key==='other'?'Automatic website domain':'Folder name'}" maxlength="150" ${key==='other'?'':'required'}><small>Used only when no explicit destination is selected.</small></label>`;
  if('quality' in p)fields+=select('quality','Default video quality',[['best','Best available'],['4320','Up to 8K'],['2160','Up to 4K'],['1080','Up to 1080p'],['720','Up to 720p'],['480','Up to 480p'],['audio','Audio only']]);
  if('container' in p)fields+=select('container','Default video file format',[['auto','Automatic · any format'],['mp4','MP4 only']]);
  if('subtitles' in p)fields+=check('subtitles','English / Malayalam subtitles');
  if(key==='youtube')fields+=check('playlist','Include playlists by default')+`<label>Playlist item limit<input type="number" name="playlist_limit" min="1" max="500" value="${p.playlist_limit}" required></label>`;
  if(key==='instagram')fields+=check('require_cookies','Require session cookies before downloading')+check('warn_images','Warn if original image resolution is unavailable')+select('videos','Video source',[['dash','DASH · best available streams'],['merged','Pre-merged video']])+`<label>Delay between requests (seconds)<input type="number" name="sleep_request" min="6" max="60" value="${p.sleep_request}" required></label><p class="hint">Downloads every image/video in a single post or carousel. Highest quality available to your session; the website can limit it.</p>`;
  if(key==='facebook')fields+='<p class="hint">Direct videos and reels use yt-dlp. Whole profiles are in Tools with an optional browser collector.</p>';
  if(key==='reddit')fields+='<p class="hint">Use a Reddit post URL for hosted videos with audio. FFmpeg joins separate audio/video streams. Some posts require account cookies.</p>';
  if(key==='x')fields+=select('api','X video API',[['graphql','GraphQL (recommended)'],['legacy','Legacy'],['syndication','Syndication · public posts']])+`<p class="hint">Paste an x.com or twitter.com status URL. Video posts and animated GIFs use the video engine. Photos and whole feeds are not supported.</p>`;
  if(key==='threads')fields+='<p class="hint">Experimental: exact public posts and carousels from embedded page data. Login walls or page changes can prevent extraction.</p>';
  if(key==='other')fields+='<p class="hint">Supported video sites, including supported adult sites, use yt-dlp. Availability varies; DRM media is not supported. An empty folder uses the source hostname.</p>';
  const raw=key==='instagram'?['sessionid','csrftoken','ds_user_id']:key==='facebook'?['c_user','xs','datr','fr']:key==='x'?['auth_token','ct0']:[];
  const manual=raw.length?`<form id="sessionForm" novalidate autocomplete="off"><h3>Paste session values</h3><p class="hint">From your browser’s cookies for ${key==='x'?'x.com':key==='facebook'?'facebook.com':'instagram.com'}. Paste the value only. Saving replaces this platform’s cookie file.</p>${raw.map(n=>`<label>${n}${(key==='instagram'&&n!=='sessionid')||(key==='facebook'&&['datr','fr'].includes(n))?' (optional)':''}<input type="password" name="${n}" autocomplete="new-password" spellcheck="false" maxlength="8192" ${key==='x'||n==='sessionid'||['c_user','xs'].includes(n)?'required':''}></label>`).join('')}<button class="secondary" type="submit">Save private session</button></form>`:'';
  $('#platformEditor').innerHTML=`<div class="platform-editor"><form id="platformForm" novalidate><h3>${platformNames[key]} defaults</h3>${fields}<button class="primary" type="submit">Save platform settings</button></form><div><h3>Website authentication</h3><div class="cookie-status"><strong>${c.usable?'Session stored':c.present?'Cookies need attention':'No session stored'}</strong><small>${c.present?`${c.count} cookies · ${c.expired} expired`:'Public downloads may work without cookies.'}${c.updated?' · Saved '+E(appDate(c.updated)):''} This checks file contents, not live login validity.</small></div><div class="cookie-actions"><button class="secondary" data-cookie="${key}">${c.present?'Replace':'Import'} cookies.txt</button>${c.present?`<button class="secondary danger" data-cookie-delete="${key}">Remove session</button>`:''}</div>${manual}${key==='instagram'?'<p class="hint">Automatic session updates: after a successful download, cookies refreshed by Instagram are saved for the next job. Session cookies with no fixed expiry remain valid locally; only Instagram can renew or revoke the login.</p>':''}<p class="hint">Cookie values stay private on the laptop and are never returned to this page. They expire independently of your 35-day desk login. After replacing them, retry the affected job from Attention. See README for Firefox instructions.</p></div></div>`;
}
async function showDetail(id){
  $('#detailDialog').classList.remove('torrent-detail');
  const j=await api('job?id='+encodeURIComponent(id));$('#detailTitle').textContent=j.name;
  $('#detailBody').innerHTML=`<p class="detail-label">SOURCE URL</p><p class="detail-value">${E(j.url)}</p>${j.filename?`<p class="detail-label">CUSTOM FILENAME</p><p class="detail-value">${E(j.filename)}</p>`:''}<p class="detail-label">DESTINATION</p><p class="detail-value">${E(shortFolder(j))}</p><p class="detail-label">ENGINE</p><p class="detail-value">${E(engineName(j))}</p><p class="detail-label">VIDEO OPTIONS</p><p class="detail-value">${E(j.quality==='best'?'Highest available':j.quality)} · ${j.kind==='video'&&!j.profile_mode&&j.quality!=='audio'?(j.container==='mp4'?'MP4 only':'Automatic format'):'Platform media format'}</p><p class="detail-label">STATUS</p><p class="detail-value">${E(labels[j.status])} · ${j.attempts} attempt(s)</p><p class="detail-value">${E(j.detail)}</p>${j.error_kind==='auth'?'<button class="secondary" data-open-platforms>Open platform settings</button>':''}<p class="detail-label">RECENT ENGINE OUTPUT</p><pre class="log">${E(j.log||j.last_error||j.detail||'No engine output yet.')}</pre><p class="hint">Gallery jobs report completed items rather than a reliable overall percentage. Video progress is for the current stream/item; merging can continue after it reaches 100%.</p><div class="dialog-footer"><button class="secondary" data-job="${j.id}" data-action="first">Move to front</button><button class="secondary danger" data-job="${j.id}" data-action="remove">Remove from queue</button>${['video','threads'].includes(j.kind)&&!j.profile_mode&&!['running','done'].includes(j.status)?`<button class="secondary" data-job="${j.id}" data-action="refresh">Refresh source &amp; resume</button>`:''}<button class="primary" data-job-folder="${E(join(j.folder,j.subdir))}">Open folder</button></div>`;
  openDialog('detailDialog');
}
async function showTorrentFiles(id){
  $('#detailDialog').classList.add('torrent-detail');
  const torrent=await api('torrent?id='+encodeURIComponent(id));$('#detailTitle').textContent=torrent.name;
  if(!torrent.files.length){$('#detailBody').innerHTML='<p class="hint">Metadata is not available yet. Start the torrent briefly and reopen Files. Magnet links need peers to discover their file list.</p>';}
  else{$('#detailBody').innerHTML=`<p class="hint">Unchecking a file stops future downloading; it does not delete existing data. Shared torrent pieces may contain small portions of adjacent files.</p><form id="torrentFilesForm" novalidate data-id="${E(id)}"><div class="torrent-files">${torrent.files.map((f,i)=>`<label><input type="checkbox" name="file" value="${i}" ${torrent.fileStats?.[i]?.wanted!==false?'checked':''}><span class="torrent-file-info"><strong>${E(f.name)}</strong><small>${bytes(f.length)} · ${f.length?(100*f.bytesCompleted/f.length).toFixed(0):100}% downloaded</small></span></label>`).join('')}</div><div class="dialog-footer"><button type="button" class="secondary" data-torrent="${E(id)}" data-action="verify">Verify existing data</button><button class="primary" type="submit">Save file selection</button></div></form>`;}
  if(torrent.folder!==undefined)$('#detailBody').insertAdjacentHTML('afterbegin',`<button class="secondary torrent-folder-link" type="button" data-job-folder="${E(torrent.folder)}">Open downloaded files folder ↗</button>`);
  $('#detailBody').insertAdjacentHTML('afterbegin','<nav class="torrent-detail-tabs"><button type="button" class="secondary selected" data-torrent-tab="files">Files</button><button type="button" class="secondary" data-torrent-tab="trackers">Trackers &amp; peers</button></nav>');
  appendTorrentTrackers(torrent,id);
  $('.torrent-trackers').hidden=true;
  openDialog('detailDialog');
}
$('#authForm').addEventListener('submit',async event=>{event.preventDefault();const form=event.target;const button=$('button[type=submit]',form);button.disabled=true;$('#authError').textContent='';try{const data=Object.fromEntries(new FormData(form));await api(form.dataset.setup==='true'?'setup':'login',data);form.reset();await showAuth();}catch(error){$('#authError').textContent=error.message;if($('#auth').hidden&&!state)startDesk();}finally{button.disabled=false;}});
$('#downloadForm').addEventListener('submit',event=>{event.preventDefault();action(async()=>{const form=event.target,data=Object.fromEntries(new FormData(form));data.urls=cleanLinks(data.urls);data.filename=form.filename.value.trim();data.folder_selected=form.folder_selected.checked;data.create_batch=form.create_batch.checked;data.batch_parallel=data.create_batch&&form.batch_parallel.checked;data.browser_fallback=form.browser_fallback.checked;data.playlist=form.playlist.checked;data.subtitles=form.subtitles.checked;const result=await api('jobs',data);queueLane='all';filter='all';queueOffset=0;selectedJobs.clear();$('#batchFilter').value='';$('#searchJobs').value='';$$('[data-queue-lane]').forEach(b=>{b.classList.toggle('selected',b.dataset.queueLane==='all');b.setAttribute('aria-pressed',String(b.dataset.queueLane==='all'));});$$('[data-filter]').forEach(b=>b.classList.toggle('selected',b.dataset.filter==='all'));closeDialog($('#downloadDialog'));form.urls.value='';form.batch_name.value='';form.batch_parallel.checked=false;form.create_batch.checked=false;syncBatchOptions();updateLinkCount();toast(`${result.ids.length} download(s) queued${result.skipped?`; ${result.skipped} duplicate(s) skipped`:''}.`);await refresh();const addedIndex=state.jobs.findIndex(j=>result.ids.includes(j.id));if(addedIndex>=0){queueOffset=Math.floor(addedIndex/queuePageSize)*queuePageSize;renderJobs();}});});
let torrentBatchBusy=false;
const torrentFileInput=$('#torrentForm [name=torrent]');
torrentFileInput.onchange=()=>{
  const count=torrentFileInput.files.length;
  $('#torrentFileCount').textContent=count?count+' file'+(count===1?'':'s')+' selected (maximum 20)':'No files selected';
};
$('#torrentForm').addEventListener('submit',event=>{event.preventDefault();action(async()=>{
  if(torrentBatchBusy)return;
  const form=event.target,files=[...form.torrent.files],magnet=form.magnet.value.trim();
  if(magnet&&files.length)throw Error('Choose torrent files or paste a magnet link, not both.');
  if(!magnet&&!files.length)throw Error('Paste a magnet link or choose up to 20 .torrent files.');
  if(files.length>20)throw Error('Select up to 20 torrent files at a time.');
  const items=magnet?[{name:'Magnet link'}]:files,base={folder:form.folder.value,paused:form.paused.checked};
  const controls=$$('input,textarea,[data-browse],button[type=submit]',form);
  torrentBatchBusy=true;controls.forEach(el=>el.disabled=true);
  $('#torrentBatchResults').innerHTML=items.map((item,i)=>`<div class="torrent-batch-row" id="torrent-batch-${i}"><strong>${E(item.name)}</strong><span>Waiting</span></div>`).join('');
  let added=0,skipped=0,failed=0;
  try{
    for(let i=0;i<items.length;i++){
      const row=$('#torrent-batch-'+i),status=$('span',row),data={...base};
      try{
        row.dataset.status='running';status.textContent='Adding '+(i+1)+' of '+items.length+'…';
        if(magnet)data.magnet=magnet;
        else{
          const file=items[i];
          if(!/\.torrent$/i.test(file.name)||!file.size||file.size>8*1024*1024)throw Error('Choose a .torrent file between 1 byte and 8 MiB.');
          const array=new Uint8Array(await file.arrayBuffer());let binary='';
          for(let n=0;n<array.length;n+=8192)binary+=String.fromCharCode(...array.subarray(n,n+8192));
          data.metainfo=btoa(binary);
        }
        let result=await api('torrents',data);
        if(result.status==='duplicate'){
          if(result.can_fresh===false){
            await uiMessage('This magnet already exists. Upload its .torrent file to download a fresh copy; the existing torrent is unchanged.',{title:'Torrent already exists',accept:'OK'});
            skipped++;row.dataset.status='skipped';status.textContent='Skipped · upload the .torrent file for a fresh copy';continue;
          }
          status.textContent='Already exists · waiting for your decision';
          const message='“'+result.name+'” already exists. Download a fresh copy into Zedair/'+result.folder+'? This stops and replaces the existing queue entry, then downloads again in the new folder. Files in Zedair/'+result.old_folder+' are kept untouched. Current file selections are retained.';
          const confirmed=await uiMessage(message,{title:'Torrent already exists',accept:result.paused?'Create paused copy':'Download fresh copy'});
          if(!confirmed){
            try{await api('torrents/duplicate-dismiss',{token:result.token});}catch{}
            skipped++;row.dataset.status='skipped';status.textContent='Skipped · existing torrent unchanged';continue;
          }
          status.textContent='Preparing fresh copy…';
          result=await api('torrents/fresh-copy',{token:result.token,confirm:true,metainfo:data.metainfo});
        }
        if(result.status!=='added')throw Error('Torrent engine did not confirm this addition.');
        added++;row.dataset.status='done';status.textContent=result.paused?'Added paused':'Added to download queue';
        if(result.fresh)status.textContent+=' · fresh copy: Zedair/'+result.folder;
      }catch(error){failed++;row.dataset.status='error';status.textContent='Failed: '+error.message;}
    }
    toast(added+' added · '+skipped+' skipped · '+failed+' failed',failed?(added?'warning':'error'):'success');
    form.torrent.value='';form.magnet.value='';torrentFileInput.onchange();
    await setPage('torrents');await refresh();
  }finally{torrentBatchBusy=false;controls.forEach(el=>el.disabled=false);}
});});
async function saveConnectionSettings({telegramOnly=false}={}){
  const form=$('#settingsForm'),data={},names=['telegram_bot_token','telegram_chat_id','telegram_admin_id'];
  if(!telegramOnly)names.push('tracker_domains');
  for(const name of names)data[name]=form.elements[name].value;
  await api('settings',data);
  // A completed save must not erase edits made while its request was in flight.
  if(form.elements.telegram_bot_token.value===data.telegram_bot_token)form.elements.telegram_bot_token.value='';
  if(data.telegram_bot_token.trim())state.settings.telegram_token_set=true;
  $('#telegramTokenStatus').textContent=state.settings.telegram_token_set?'Token saved · hidden':'No token saved';
}
$('#settingsForm').addEventListener('submit',event=>{event.preventDefault();action(async()=>{await saveConnectionSettings();toast('Connection settings saved.');await refresh();});});
$('#passwordForm').addEventListener('submit',event=>{event.preventDefault();action(async()=>{await api('password',Object.fromEntries(new FormData(event.target)));event.target.reset();toast('Password changed. Sign in again on each device.');await showAuth();});});
$('#folderCreate').addEventListener('submit',event=>{event.preventDefault();action(async()=>{const path=join(folderPath,event.target.elements.name.value.trim());await api('folders',{path});event.target.reset();folderPath=path;await loadFolders();});});
$('#folderUp').onclick=()=>action(async()=>{folderPath=parent(folderPath);await loadFolders();});
$('#chooseFolder').onclick=()=>{if(folderTarget==='downloadForm')folderEdited=true;if(folderTarget==='downloadForm')$('#downloadForm [name=folder_selected]').checked=true;$('#'+folderTarget+' [name=folder]').value=folderPath;closeDialog($('#folderDialog'));};
$('#filesUp').onclick=()=>action(async()=>{await fileNavigate(parent(filePath));});
$('#refreshFiles').onclick=()=>action(loadFiles);
$('#newFileFolder').onclick=()=>action(async()=>{const name=await uiMessage('Create inside Zedair/'+filePath,{title:'New folder',accept:'Create folder',input:true});if(!name)return;await api('folders',{path:join(filePath,name.trim())});await loadFiles();});
$('#holdBtn').onclick=()=>action(async()=>{await api('hold',{hold:!state.settings.hold});await refresh();});
$('#unplugBtn').onclick=()=>action(async()=>{await api('hold',{hold:true});await refresh();toast('Queue held. Run the stop and unmount commands before unplugging.','warning');});
$('#logoutBtn').onclick=()=>action(async()=>{await api('logout',{});await showAuth();});
$('#themeBtn').onclick=()=>{document.body.classList.toggle('dark');localStorage.setItem('zedair-theme',document.body.classList.contains('dark')?'dark':'light');};
if(localStorage.getItem('zedair-theme')==='dark')document.body.classList.add('dark');
$('#searchJobs').addEventListener('input',()=>{selectedJobs.clear();queueOffset=0;renderJobs();});
$('#clearHistory').onclick=()=>action(async()=>{if(!await uiMessage('Clear completed and cancelled jobs from history? Downloaded files will stay on the SSD.'))return;await api('history/clear',{lane:queueLane});await refresh();});
$('#cookieFile').addEventListener('change',event=>action(async()=>{const file=event.target.files[0];if(!file)return;if(file.size>1024*1024)throw Error('Cookie file must be smaller than 1 MiB.');await api('cookies',{slot:cookieSlot,content:await file.text()});event.target.value='';await refresh();renderSettings();toast('Cookie file imported. It will be used by new download attempts.');}));
document.addEventListener('click',event=>{
  const el=event.target.closest('button');if(!el)return;
  action(async()=>{
    if(el.dataset.fileView){fileView=el.dataset.fileView;localStorage.setItem('zedair-file-view',fileView);renderFiles();}
    if(el.dataset.toolPlatform){toolPlatform=el.dataset.toolPlatform;renderTools();}
    if(el.hasAttribute('data-tool-cookies')){selectedPlatform=toolPlatform;settingsTab='platforms';await setPage('settings');}
    if(el.dataset.profileRetry){const limit=Number($('#profile-limit-'+el.dataset.profileRetry).value);await api('profiles/retry',{id:el.dataset.profileRetry,scroll_limit:limit});await refresh();}
    if(el.dataset.settingsTab)selectSettingsTab(el.dataset.settingsTab);
    if(el.dataset.platform){selectedPlatform=el.dataset.platform;renderPlatform();}
    if(el.hasAttribute('data-open-platforms')){closeDialog($('#detailDialog'));settingsTab='platforms';await setPage('settings');}
    if(el.dataset.deleteFile){if(!await uiMessage('Permanently delete Zedair/'+el.dataset.deleteFile+' from the SSD? This cannot be undone.'))return;await api('file/delete',{path:el.dataset.deleteFile,stamp:el.dataset.stamp,confirm:true});selectedFiles.delete(el.dataset.deleteFile);await loadFiles();toast('File deleted.');}
    if(el.dataset.renameFolder)openOrganize('rename',[{path:el.dataset.renameFolder,stamp:el.dataset.stamp,directory:true}]);
    if(el.dataset.renameFile)openOrganize('rename',[{path:el.dataset.renameFile,stamp:el.dataset.stamp}]);
    if(el.dataset.previewFile)showPreview(el.dataset.previewFile,el.dataset.previewKind);
    if(el.dataset.speedReport)showSpeedReport(el.dataset.speedReport);
    if(el.dataset.theme!==undefined)$('#themeBtn').click();
    if(el.dataset.logout!==undefined)$('#logoutBtn').click();
    if(el.dataset.close!==undefined)closeDialog(el.closest('dialog'));
    if(el.dataset.open)openDialog(el.dataset.open);
    if(el.dataset.page)await setPage(el.dataset.page);
    if(el.dataset.queueBulk)await selectedQueueAction(el.dataset.queueBulk);
    if(el.dataset.filter){selectedJobs.clear();queueOffset=0;filter=el.dataset.filter;$$('[data-filter]').forEach(b=>b.classList.toggle('selected',b===el));renderJobs();}
    if(el.dataset.browse){folderTarget=el.dataset.browse;folderPath=$('#'+folderTarget+' [name=folder]').value.trim();try{await loadFolders();}catch(_){folderPath='';await loadFolders();}openDialog('folderDialog');}
    if(el.dataset.folder!==undefined){folderPath=el.dataset.folder;await loadFolders();}
    if(el.dataset.fileFolder!==undefined){await fileNavigate(el.dataset.fileFolder);}
    if(el.dataset.jobFolder!==undefined){$$('dialog[open]').forEach(closeDialog);filePath=el.dataset.jobFolder;await setPage('files');}
    if(el.dataset.detail)await showDetail(el.dataset.detail);
    if(el.dataset.job){if(el.dataset.action==='remove'&&!await uiMessage('Remove this item from the queue? Its transfer will stop. Downloaded files stay on the SSD.',{title:'Remove download',accept:'Remove',danger:true}))return;await api('job/action',{id:el.dataset.job,action:el.dataset.action});if($('#detailDialog').open)closeDialog($('#detailDialog'));await refresh();}
    if(el.id==='removeCompletedTorrents'){
      if(!await uiMessage('Remove fully downloaded, stopped torrent entries? Downloaded files stay. Downloading, queued, checking, seeding and automatically held torrents are skipped.',{title:'Remove completed torrents',accept:'Remove entries'}))return;
      el.disabled=true;el.textContent='Removing…';
      try{const result=await api('torrents/remove-completed',{confirm:true});toast(result.removed?`Removed ${result.removed} completed torrent entries. Files kept.`:'No eligible completed torrents to remove.');await refresh();}
      finally{el.disabled=false;el.textContent='Remove completed';}
    }
    if(el.dataset.torrent){if(el.dataset.action==='remove'&&!await uiMessage('Remove this torrent from the queue? Downloaded files will stay on the SSD.'))return;await api('torrent/action',{id:el.dataset.torrent,action:el.dataset.action});toast('Torrent updated.');await refresh();}
    if(el.dataset.torrentFiles)await showTorrentFiles(el.dataset.torrentFiles);
    if(el.dataset.cookie){cookieSlot=el.dataset.cookie;$('#cookieFile').click();}
    if(el.dataset.cookieDelete){if(!await uiMessage('Remove the saved '+platformNames[el.dataset.cookieDelete]+' session from this laptop?'))return;await api('cookies',{slot:el.dataset.cookieDelete,delete:true});await refresh();renderSettings();toast('Cookie file deleted.');}
  });
});
document.addEventListener('submit',event=>{if(event.target.id==='torrentFilesForm'){event.preventDefault();action(async()=>{const wanted=$$('input:checked',event.target).map(i=>Number(i.value));await api('torrent/action',{id:event.target.dataset.id,action:'files',wanted});closeDialog($('#detailDialog'));toast('File selection saved.');});}});
document.addEventListener('visibilitychange',()=>{visibilityGeneration++;clearTimeout(timer);if(!document.hidden&&!$('#shell').hidden){refreshFailures=0;setTimeout(()=>refresh(),350);}});
let startupRetry=null,startupFailures=0;
async function startDesk(){
  clearTimeout(startupRetry);
  try{await showAuth();startupFailures=0;}
  catch(error){
    toast('Cannot load Zedair: '+error.message,'error');
    startupRetry=setTimeout(startDesk,Math.min(30000,5000*++startupFailures));
  }
}
startDesk();

document.addEventListener('submit',event=>{
  if(event.target.id==='platformForm'){
    event.preventDefault();action(async()=>{const form=event.target,p=state.platforms[selectedPlatform],values={};for(const [key,value] of Object.entries(p)){const input=form.elements[key];values[key]=typeof value==='boolean'?input.checked:typeof value==='number'?Number(input.value):input.value;}await api('platforms',{platform:selectedPlatform,values});await refresh();renderPlatform();toast('Platform defaults saved.');});
  }
  if(event.target.id==='sessionForm'){
    event.preventDefault();action(async()=>{const form=event.target;await api('cookies',{slot:selectedPlatform,fields:Object.fromEntries(new FormData(form))});form.reset();await refresh();renderPlatform();toast('Private session saved. Retry the affected download when ready.');});
  }
});


function renderSpeed(){
  const s=state.speedtest,active=s.status==='running';
  const display=s.status==='idle'?s.history.find(r=>r.engine==='ookla'&&r.status==='done')||s:s;
  $('#speedDown').textContent=display.download_mbps??'—';$('#speedUp').textContent=display.upload_mbps??'—';$('#speedLatency').textContent=display.latency_ms??'—';$('#speedJitter').textContent=display.jitter_ms??'—';
  $('#speedLive').textContent=active?(s.live_mbps??'—'):(display.download_mbps??'—');
  const phase={starting:'Connecting',latency:'Ping',download:'Download',upload:'Upload',done:'Complete',error:'Failed',cancelled:'Cancelled',idle:'Ready'};
  $('#speedPhase').textContent=s.status==='idle'&&display!==s?'Last result':phase[s.phase]||'Ready';$('#speedStatus').textContent=s.status==='idle'&&display!==s?'Last completed test · '+appDate(display.finished):s.detail;
  $('#speedProgress').style.width=(active?s.progress||0:s.status==='done'?100:0)+'%';$('#speedTrack').setAttribute('aria-valuenow',String(active?s.progress||0:s.status==='done'?100:0));
  $('#startSpeed').disabled=active||!s.installed;$('#startSpeed').textContent=active?'Testing…':'Start test';$('#cancelSpeed').hidden=!active;
  $('#speedSetup').hidden=s.installed;$('#speedAgreement').hidden=s.consent||!s.installed;
  $('#speedServer').textContent=display.server?[display.server,display.location,display.isp].filter(Boolean).join(' · '):'Nearby server selected automatically';
  const transfers=state.jobs.some(j=>j.status==='running')||state.torrents.some(t=>[4,6].includes(t.status));
  $('#speedWarning').hidden=!transfers;$('#speedWarning').textContent='Transfers are active on the laptop. Hold the queue and wait for them to stop before testing.';
  const value=v=>v===undefined||v===null?'—':E(v);
  $('#speedHistory').innerHTML=s.history.length?`<div class="table-scroll"><table><thead><tr><th>Time</th><th>Download</th><th>Upload</th><th>Ping</th><th>Status / method</th><th>Report</th></tr></thead><tbody>${s.history.map(r=>`<tr><td>${E(appDate(r.finished))}</td><td>${value(r.download_mbps)} Mbps</td><td>${value(r.upload_mbps)} Mbps</td><td>${value(r.latency_ms)} ms</td><td>${r.engine==='legacy-http'?'<span class="legacy-label">Legacy estimate · unreliable</span>':E(r.status==='done'?'Completed · Ookla':r.status)}</td><td><button class="secondary compact" data-speed-report="${E(r.id)}">View</button></td></tr>`).join('')}</tbody></table></div>`:'<p class="hint">No tests yet. Your reports will appear here.</p>';
}
function showSpeedReport(id){
  const r=state.speedtest.history.find(x=>x.id===id);if(!r)return;
  $('#detailTitle').textContent='Speed test report';
  const metric=(label,value,unit)=>`<div><span>${label}</span><strong>${value??'—'} <small>${unit}</small></strong></div>`;
  $('#detailBody').innerHTML=`<p class="detail-value">${E(appDate(r.finished))} · ${E(r.status||'done')}</p>${r.engine==='legacy-http'?'<p class="notice">This report used the old short HTTP test. Its speeds are not reliable and are not used as the latest result.</p>':''}<div class="speed-report-grid">${metric('Download',E(r.download_mbps??'—'),'Mbps')}${metric('Upload',E(r.upload_mbps??'—'),'Mbps')}${metric('Ping',E(r.latency_ms??'—'),'ms')}${metric('Jitter',E(r.jitter_ms??'—'),'ms')}</div><p class="detail-label">SERVER / NETWORK</p><p class="detail-value">${E([r.server,r.location,r.isp].filter(Boolean).join(' · ')||'Not recorded')}</p><p class="detail-label">TEST DETAILS</p><p class="detail-value">Duration: ${E(r.duration_seconds??'—')} s · Download data: ${bytes(r.download_bytes)} · Upload data: ${bytes(r.upload_bytes)}${r.packet_loss!==undefined?' · Packet loss: '+E(r.packet_loss)+'%':''}</p><p class="hint">${E(r.detail||'')}</p>${r.result_url?`<a class="secondary" href="${E(r.result_url)}" target="_blank" rel="noopener noreferrer">Open Ookla result</a>`:''}`;
  openDialog('detailDialog');
}
async function showPreview(path,kind){
  clearPreview();previewPath=path;previewKind=kind;const request=++previewRequest;
  if(!['image','video','audio'].includes(kind))return;
  $('#previewTitle').textContent=path.split('/').pop();$('#previewError').hidden=true;
  const url='/api/preview?path='+encodeURIComponent(path);
  $('#previewDownload').href='/api/file?path='+encodeURIComponent(path);
  $('#previewBody').innerHTML='<div class="preview-stage"></div>';
  const element=document.createElement(kind==='image'?'img':kind);element.src=url;
  if(kind==='image')element.alt=path.split('/').pop();else{element.controls=true;element.preload='metadata';element.setAttribute('playsinline','');}
  element.addEventListener(kind==='image'?'load':'loadedmetadata',fitPreview,{once:true});
  element.addEventListener('error',()=>$('#previewError').hidden=false,{once:true});
  $('.preview-stage').appendChild(element);openDialog('previewDialog');fitPreview();
  $('#previewPrev').disabled=true;$('#previewNext').disabled=true;
  try{const adjacent=await adjacentPreview(path,0);if(request!==previewRequest)return;$('#previewPrev').disabled=!adjacent.previous;$('#previewNext').disabled=!adjacent.next;}catch(error){toast(error.message,'error');}
}
function clearPreview(){const media=$('video,audio',$('#previewBody'));if(media){media.pause();media.removeAttribute('src');media.load();}$('#previewBody').replaceChildren();}
$('#previewDialog').addEventListener('close',()=>{previewRequest++;clearPreview();});
$('#startSpeed').onclick=()=>action(async()=>{if(!state.speedtest.consent&&!$('#acceptSpeedTerms').checked)throw Error('Review and accept the Ookla agreement before starting.');await api('speedtest',{action:'start',accept_terms:$('#acceptSpeedTerms').checked});await refresh();});
$('#cancelSpeed').onclick=()=>action(async()=>{await api('speedtest',{action:'cancel'});await refresh();});

function renderTools(){
  const facebook=toolPlatform==='facebook';
  $$('[data-tool-platform]').forEach(b=>b.classList.toggle('selected',b.dataset.toolPlatform===toolPlatform));
  $('#profileToolTitle').textContent=facebook?'Facebook profile · experimental':'Instagram profile';
  $('#profileToolHint').textContent=facebook?'Downloads accessible media. Facebook may limit results.':'Resumable collection with slow requests and duplicate checks.';
  $('#profileTarget').placeholder=facebook?'Username, numeric ID or Facebook profile URL':'@username or Instagram profile URL';
  const chosen=$('#profileForm [name=folder]').value.trim();$('#profileDestination').textContent='Saves to Zedair/'+(chosen||((facebook?'Facebook':'Instagram')+'/<username>'));
  $('#imagesOnlyField').hidden=facebook;$('#avatarMode').hidden=facebook;if(facebook&&['avatar','images'].includes($('#profileForm [name=mode]:checked').value))$('#profileForm [value=everything]').checked=true;
  $('#facebookScrollField').hidden=!facebook;$('#facebookInstall').hidden=!facebook||state.tools?.facebook_browser;
  $('#startProfile').disabled=facebook&&!state.tools?.facebook_browser;
  const session=state.cookie_status[toolPlatform];$('#profileSessionNotice').hidden=session?.usable;
  $('#profileSessionNotice').textContent='Add your '+(facebook?'Facebook':'Instagram')+' session in Settings before queuing a profile.';

}
function renderProfileJobs(){
  const jobs=state.jobs.filter(j=>j.profile_mode);
  $('#profileJobs').innerHTML=jobs.length?jobs.map(j=>{
    const active=['queued','running','retry','blocked'].includes(j.status),facebook=j.cookie_profile==='facebook';
    return `<article class="profile-job"><div><strong>${E(j.name)}</strong><span class="pill ${E(j.status)}">${E(labels[j.status]||j.status)}</span><p class="hint">${E(j.profile_mode)}${j.images_only?' · images only':''} · ${j.items||0} files saved</p><p class="job-meta">${E(shortFolder(j))}</p><p class="profile-job-detail">${E(j.detail)}${facebook?' · Facebook completeness is unverified.':''}</p></div><div class="profile-job-actions">${active?button('Ⅱ','Pause profile',`data-job="${j.id}" data-action="pause"`):!['done','cancelled'].includes(j.status)?facebook?`<label>Scroll limit<input id="profile-limit-${j.id}" type="number" min="10" max="10000" value="${j.scroll_limit}"></label><button class="secondary compact" data-profile-retry="${j.id}">Resume / retry</button>`:`<button class="secondary compact" data-job="${j.id}" data-action="retry">Resume / retry</button>`:''}${button('▤','Open profile folder',`data-job-folder="${E(join(j.folder,j.subdir))}"`)}${button('⋯','Profile details and log',`data-detail="${j.id}"`)}${button('×','Remove profile job',`data-job="${j.id}" data-action="remove"`)}</div></article>`;
  }).join(''):empty('▦','No profile jobs yet.','Choose a profile and the media you want to collect.');
}
$('#profileForm').addEventListener('submit',event=>{event.preventDefault();action(async()=>{
  const form=event.target,result=await api('profiles',{platform:toolPlatform,profile:form.profile.value,mode:form.mode.value,folder:form.folder.value,scroll_limit:Number(form.scroll_limit.value)});
  toast('Profile queued → '+result.destination);await refresh();renderProfileJobs();
});});

let systemBusy=false;
async function renderSystem(){
  if(systemBusy)return;systemBusy=true;
  try{
    const data=await api('system');
    const gauge=(title,pct,detail,critical=90)=>{const known=Number.isFinite(pct),value=known?Math.max(0,Math.min(100,pct)):0;return `<article class="usage-card"><div class="usage-ring" role="img" aria-label="${E(title)}: ${known?value.toFixed(1)+' percent':'unavailable'}" data-level="${known?(value>=critical?'critical':value>=Math.min(70,critical-10)?'warning':'normal'):'unknown'}" style="--usage:${value}%"><strong>${known?Math.round(value)+'<small>%</small>':'—'}</strong></div><h3>${E(title)}</h3><p>${E(detail)}</p></article>`;};
    const size=d=>d?`${bytes(d.used)} / ${bytes(d.total)}`:'Unavailable';
    $('#systemGauges').innerHTML=gauge('CPU',data.cpu_percent,data.cpu_percent===null?'Waiting for next sample':`${data.cores} logical cores · whole laptop`,state.settings.alert_cpu_percent)+gauge('RAM used',data.memory?.percent,data.memory?`${size(data.memory)} used\n${bytes(data.memory.available)} available (cache reclaimable)\n${bytes(data.memory.free)} free (unused)`:'Unavailable',state.settings.alert_ram_percent)+gauge('Swap',data.swap?.percent,data.swap?.total?size(data.swap):'No swap configured')+gauge('System disk',data.system_disk?.percent,size(data.system_disk),state.settings.alert_disk_percent)+gauge('External SSD',data.ssd?.percent,data.ssd?size(data.ssd):'SSD unavailable');
    $('#systemDetails').innerHTML=`<div><span>Uptime</span><strong>${data.uptime_seconds===null?'Unavailable':Math.floor(data.uptime_seconds/86400)+'d '+Math.floor(data.uptime_seconds%86400/3600)+'h '+Math.floor(data.uptime_seconds%3600/60)+'m'}</strong></div><div><span>Load average · 1 / 5 / 15 min</span><strong>${data.load?.map(x=>x.toFixed(2)).join(' / ')||'Unavailable'}</strong></div><div><span>CPU temperature</span><strong>${data.temperature_c===null?'Sensor unavailable':data.temperature_c.toFixed(1)+' °C'}</strong></div><div><span>RAM available · includes reclaimable cache</span><strong>${data.memory?bytes(data.memory.available):'Unavailable'}</strong></div><div><span>RAM free · completely unused</span><strong>${Number.isFinite(data.memory?.free)?bytes(data.memory.free):'Unavailable'}</strong></div><div><span>RAM buffers/cache</span><strong>${Number.isFinite(data.memory?.buffers_cache)?bytes(data.memory.buffers_cache):'Unavailable'}</strong></div><p class="memory-explanation">Compare Free with the free column and Available with the available column in free -h. Linux uses spare RAM for caching; some can be reclaimed for applications. RAM used is total minus available. These are whole-laptop values; download workers also have a separate service memory limit.</p>`;
    if($('#showProcesses').checked)await loadProcesses();
    $('#systemUpdated').textContent='Updated '+appDate(data.sampled_at);$('#systemError').hidden=true;
  }catch(error){$('#systemError').textContent='Unable to read laptop usage: '+error.message;$('#systemError').hidden=false;$('#systemUpdated').textContent='Readings may be stale';}
  finally{systemBusy=false;}
}

async function adjacentPreview(path,direction){return api('folders?path='+encodeURIComponent(parent(path))+'&sort='+fileSort.split('-')[0]+'&order='+fileSort.split('-')[1]+'&adjacent='+encodeURIComponent(path.split('/').pop())+'&direction='+direction);}
async function stepPreview(direction){if(previewBusy)return;previewBusy=true;try{const path=previewPath;const result=await adjacentPreview(path,direction);if(path!==previewPath||!$('#previewDialog').open)return;if(result.entry)await showPreview(join(parent(path),result.entry.name),result.entry.preview);}catch(error){toast(error.message,'error');}finally{previewBusy=false;}}
$('#previewPrev').onclick=()=>stepPreview(-1);$('#previewNext').onclick=()=>stepPreview(1);
document.addEventListener('keydown',event=>{if(!$('#previewDialog').open||!['ArrowLeft','ArrowRight'].includes(event.key)||event.target.matches('input,textarea,select'))return;event.preventDefault();stepPreview(event.key==='ArrowLeft'?-1:1);});

function renderSelection(){
  $('#deleteSelected').disabled=!selectedFiles.size;
  const count=selectedFiles.size;$('#selectionCount').textContent=count+' selected';
  for(const id of ['moveSelected','copySelected','clearSelection'])$('#'+id).disabled=!count;
  const visible=fileEntries.filter(e=>!e.directory);const n=visible.filter(e=>selectedFiles.has(join(filePath,e.name))).length;
  $('#selectPageFiles').checked=!!visible.length&&n===visible.length;$('#selectPageFiles').indeterminate=n>0&&n<visible.length;$('#selectPageFiles').disabled=!visible.length;
}
document.addEventListener('change',event=>{const el=event.target;if(!el.matches('[data-select-file]'))return;
  if(el.checked&&selectedFiles.size>=100){el.checked=false;toast('Select up to 100 files at a time.','warning');return;}
  if(el.checked)selectedFiles.set(el.dataset.selectFile,el.dataset.stamp);else selectedFiles.delete(el.dataset.selectFile);
  el.closest('article,.file-entry')?.classList.toggle('is-selected',el.checked);renderSelection();
});
$('#selectPageFiles').onchange=event=>{for(const e of fileEntries.filter(e=>!e.directory)){const path=join(filePath,e.name);if(event.target.checked&&selectedFiles.size<100)selectedFiles.set(path,e.stamp);else if(!event.target.checked)selectedFiles.delete(path);}renderFiles();};
$('#clearSelection').onclick=()=>{selectedFiles.clear();renderFiles();};
function openOrganize(action,items){
  organizeItems=items;const form=$('#organizeForm');form.elements.action.value=action;form.elements.name.value=items[0].path.split('/').pop();form.folder.value=parent(items[0].path);
  $('#organizeTitle').textContent=action==='rename'?(items[0].directory?'Rename folder':'Rename file'):action==='move'?'Move files':'Copy files';$('#organizeSource').textContent=items.length===1?items[0].path:items.length+' selected files';
  $('#renameField small').hidden=!!items[0].directory;$('#renameField').hidden=action!=='rename';$('#moveField').hidden=action==='rename';$('#organizeResult').hidden=true;$('#organizeSubmit').textContent=action==='rename'?'Rename':action==='move'?'Move':'Copy';openDialog('organizeDialog');
}
for(const action of ['move','copy'])$('#'+action+'Selected').onclick=()=>openOrganize(action,[...selectedFiles].map(([path,stamp])=>({path,stamp})));
$('#organizeForm').onsubmit=event=>{event.preventDefault();action(async()=>{
  const form=event.target,submit=$('#organizeSubmit'),label=submit.textContent;submit.disabled=true;submit.textContent='Working…';
  try{
    const data=Object.fromEntries(new FormData(form));let result;
    if(data.action==='rename'){result=await api(organizeItems[0].directory?'folders/rename':'file/manage',{...data,...organizeItems[0]});selectedFiles.delete(organizeItems[0].path);}
    else{result=await api('files/manage',{...data,files:organizeItems});for(const item of result.results)selectedFiles.delete(item.source);}
    await loadFiles();
    if(result.error){organizeItems=organizeItems.filter(item=>!result.results.some(r=>r.source===item.path));$('#organizeResult').hidden=false;$('#organizeResult').textContent=result.results.length+' completed; '+result.remaining+' remaining. '+result.error;}
    else{closeDialog($('#organizeDialog'));toast(data.action==='rename'?'Renamed.':result.results.length+' files '+(data.action==='move'?'moved.':'copied.'));}
  }finally{submit.disabled=false;submit.textContent=label;}
});};
$('#deleteFolder').onclick=()=>action(async()=>{
  if(!filePath)return;const path=filePath,info=await api('folders/inspect',{path});
  if(!await uiMessage('Permanently delete Zedair/'+path+' and all subfolders? This includes '+info.files+' files ('+bytes(info.bytes)+'). This cannot be undone.',{title:'Delete folder',accept:'Delete folder',danger:true}))return;
  await api('folders/delete',{path,stamp:info.stamp,confirm:true});filePath=parent(path);selectedFiles.clear();await loadFiles();toast('Folder deleted.');
});
$('#profileForm [name=folder]').addEventListener('input',renderTools);
function fitPreview(){
  const media=$('img,video,audio',$('#previewBody'));if(!media)return;
  const width=media.naturalWidth||media.videoWidth,height=media.naturalHeight||media.videoHeight;
  const available=Math.max(160,innerHeight-240),ratio=width&&height?width/height:16/9;
  $('#previewDialog').style.width=Math.max(280,Math.min(innerWidth-32,1200,available*ratio+40))+'px';
}
window.addEventListener('resize',fitPreview);
// Use the application's status UI instead of native validation popups.
for(const form of $$('form'))form.noValidate=true;
document.addEventListener('submit',event=>{const form=event.target;form.noValidate=true;if(!form.checkValidity()){event.preventDefault();event.stopImmediatePropagation();const field=$(':invalid',form);toast(field?.validationMessage||'Check the form fields.','warning');field?.focus();}},true);

// Maintenance uses the same authenticated, CSRF-protected API as other settings.
$('#pauseAll').onclick=()=>action(async()=>{
  const button=$('#pauseAll');if(button.disabled)return;button.disabled=true;button.textContent='Pausing…';
  try{const r=await api('jobs/pause-all',{lane:queueLane});toast(r.count?`${r.count} active download(s) pausing.`:'No active downloads to pause.');await refresh();}
  finally{button.disabled=false;button.textContent='Pause All';}
});
$('#startAll').onclick=()=>action(async()=>{
  const button=$('#startAll');if(button.disabled)return;button.disabled=true;button.textContent='Starting…';
  try{const r=await api('jobs/start-all',{lane:queueLane});toast((r.count?`${r.count} paused download(s) queued to resume.`:'No paused downloads ready to resume.')+(r.skipped?` ${r.skipped} still stopping; try again shortly.`:'')+(r.held?' Queue is held; release Hold queue to start transfers.':''),r.skipped||r.held?'warning':'success');await refresh();}
  finally{button.disabled=false;button.textContent='Start All';}
});
$('#clearWaiting').onclick=()=>action(async()=>{
  const button=$('#clearWaiting');if(button.disabled)return;
  if(!await uiMessage('Remove ALL waiting queue entries, that have never started, in this queue across every page and search? Downloaded and partial files will stay. Retries, paused, active, failed and finished downloads are not removed.',{title:'Clear waiting queue',accept:'Clear All',danger:true}))return;
  button.disabled=true;button.textContent='Clearing…';
  try{const r=await api('jobs/clear-waiting',{confirm:true,lane:queueLane});toast(r.count?`${r.count} waiting queue entries removed. Files kept.`:'No waiting downloads to clear.');await refresh();}
  finally{button.disabled=false;button.textContent='Clear All';}
});
$('#retryAll').onclick=()=>action(async()=>{const button=$('#retryAll');if(button.disabled)return;button.disabled=true;button.textContent='Queuing retries…';try{const r=await api('jobs/retry-all',{lane:queueLane});toast((r.retried?`${r.retried} failed download${r.retried===1?'':'s'} queued for retry.`:'No failed downloads to retry.')+(r.skipped?` ${r.skipped} still stopping; retry again shortly.`:''),r.skipped?'warning':r.retried?'success':'info');await refresh();}finally{button.disabled=false;button.textContent='Retry all failed';}});
$('#queuePrev').onclick=()=>{queueOffset=Math.max(0,queueOffset-queuePageSize);renderJobs();};
$('#queueNext').onclick=()=>{queueOffset+=queuePageSize;renderJobs();};
$('#queuePageSize').onchange=e=>{queuePageSize=Number(e.target.value);queueOffset=0;localStorage.setItem('zedair-queue-page-size',queuePageSize);renderJobs();};
document.addEventListener('load',e=>{if(e.target.matches?.('.queue-favicon'))e.target.parentElement.classList.add('favicon-loaded');},true);
document.addEventListener('error',e=>{if(e.target.matches?.('.queue-favicon')){e.target.hidden=true;e.target.parentElement.classList.remove('favicon-loaded');}},true);
$('#storiesForm').onsubmit=e=>{e.preventDefault();action(async()=>{const r=await api('instagram/stories',Object.fromEntries(new FormData(e.target)));toast('Collection queued → '+r.destination);await refresh();renderProfileJobs();});};
$('#telegramTest').onclick=()=>action(async()=>{
  const button=$('#telegramTest');button.disabled=true;
  try{await settingsSaveChain;await saveConnectionSettings({telegramOnly:true});await api('telegram/test',{});$('#telegramResult').textContent='Test queued…';toast('Connection saved; test queued. Delivery status will appear here.');await refresh();}
  finally{button.disabled=false;}
});
$('#telegramClear').onclick=()=>action(async()=>{await api('settings',{clear_telegram_token:true});await refresh();renderSettings();});
$('#clearCache').onclick=()=>action(async()=>{const abandon=$('#removeAbandoned').checked;if(abandon&&!await uiMessage('Permanently remove cancelled and orphan partial downloads? Finished files and active jobs are kept.',{danger:true}))return;const r=await api('cache/clear',{remove_abandoned:abandon,confirm:abandon});$('#cacheResult').textContent=`Removed ${r.removed} cached items/folders · ${bytes(r.bytes)} freed`;});
async function loadUsage(){
  const period=$('#usagePeriod').value,r=await api('usage?period='+period);if($('#usagePeriod').value!==period)return;
  const peak=Math.max(1,...r.series.map(x=>Math.max(x.bytes,x.uploaded||0))),barWidth=600/r.series.length;
  const short=d=>period==='day'?d.slice(11)+':00':period==='year'?new Date(d+'-02').toLocaleString(undefined,{month:'short'}):d.slice(5);
  const bars=r.series.map((p,i)=>{const height=140*p.bytes/peak,x=i*barWidth+3;return `<g><title>${E(p.label)} UTC: ↓ ${bytes(p.bytes)} · ↑ ${bytes(p.uploaded||0)}</title><rect class="usage-bar" x="${x}" y="${160-height}" width="${Math.max(1,(barWidth-6)/2)}" height="${Math.max(2,height)}" rx="3"/><rect class="usage-upload" x="${x+(barWidth-6)/2}" y="${160-140*(p.uploaded||0)/peak}" width="${Math.max(1,(barWidth-6)/2)}" height="${140*(p.uploaded||0)/peak}" rx="3"/>${i%Math.ceil(r.series.length/8)===0?`<text x="${x}" y="184">${E(short(p.label))}</text>`:''}</g>`;}).join('');
  $('#usageReport').innerHTML=`<div class="usage-summary"><div><span>↓ Downloaded</span><strong>${bytes(r.total)}</strong></div><div><span class="upload-color">↑ Uploaded</span><strong>${bytes(r.uploaded||0)}</strong></div><div><span>Calendar period</span><strong class="usage-period">${E(r.since)} <small>UTC</small></strong></div></div><div class="usage-chart"><div class="chart-caption"><span>Blue: download · Amber: upload</span><span>Peak ${bytes(peak===1?0:peak)}</span></div><svg viewBox="0 0 600 200" role="img" aria-label="Recorded download payload by ${period==='day'?'hour':period==='year'?'month':'day'}"><line x1="0" y1="162" x2="600" y2="162"/>${bars}</svg></div><h3>By website</h3><div class="domain-list">${r.domains.map((x,i)=>`<div class="domain-row"><span class="domain-rank">${i+1}</span><div><div class="domain-label"><strong>${E(x.domain)}</strong><span>↓ ${bytes(x.bytes)} · ↑ ${bytes(x.uploaded||0)}</span></div><div class="domain-track"><i style="width:${100*x.bytes/Math.max(1,r.total)}%"></i></div></div></div>`).join('')||'<p class="hint empty-usage">No recorded downloads in this period yet. Completed transfers with byte progress will appear here.</p>'}</div><p class="hint">${E(r.note)}</p>`;
}
$('#usagePeriod').onchange=()=>action(loadUsage);
let packageTimer;
function engineCommandPanel(command,label){return `<details class="engine-command"><summary>${E(label)}</summary><pre class="command"><code>${E(command)}</code></pre><button type="button" class="secondary compact" data-copy-engine>Copy commands</button></details>`;}
async function loadPackages(check=false){
  clearTimeout(packageTimer);
  const r=await api('engines'+(check?'?check=1':''));
  const order=['yt-dlp','gallery-dl','playwright'],managed=r.packages.filter(p=>order.includes(p.name.toLowerCase())).sort((a,b)=>order.indexOf(a.name)-order.indexOf(b.name));
  const descriptions={'yt-dlp':'Site-specific video & audio extraction','gallery-dl':'Images, galleries & Instagram collections','playwright':'Rendered playback detection with Chromium'};
  const status=p=>p.has_update?'New release available':p.version==='Not installed'?'Not installed':p.check_error?'Check unavailable':p.latest_version?'Up to date':'Not checked';
  $('#packageInventory').innerHTML=`<p class="notice">Before running commands, hold the queue and stop Zedair and Transmission over SSH. <a href="#engineTerminalSteps">Follow the terminal steps below.</a></p><p class="hint">Python ${E(r.python)} · ${r.checking?'Checking stable releases…':r.checked_at?'Checked '+appDate(r.checked_at):'Release check unavailable'}</p>
    <table class="engine-table"><thead><tr><th>Engine</th><th>Installed</th><th>Latest</th><th>Status</th></tr></thead><tbody>`+
    managed.map(p=>`<tr><td><strong>${E(p.name)}</strong><small>${E(descriptions[p.name])}</small></td><td data-label="Installed">${E(p.version)}</td><td data-label="Latest">${E(p.latest_version||'—')}</td><td><div class="engine-actions"><span class="engine-status ${p.has_update?'available':''}">${E(status(p))}</span></div>${p.command?engineCommandPanel(p.command,p.version==='Not installed'?'Install commands':'Update commands'):''}</td></tr>`).join('')+
    `</tbody></table>${r.all_command?engineCommandPanel(r.all_command,'Update all three engines'):''}<details class="package-details"><summary>All Python packages (${r.packages.length})</summary><p class="hint">Dependencies are listed for diagnosis and updated by the engine installers when required.</p><table><thead><tr><th>Package</th><th>Installed version</th></tr></thead><tbody>${r.packages.map(p=>`<tr><td>${E(p.name)}</td><td>${E(p.version)}</td></tr>`).join('')}</tbody></table></details><h3 class="tools-heading">Ubuntu / system tools</h3><div class="system-tools">${r.system_tools.map(p=>`<div><strong>${E(p.name)}</strong><span>${E(p.version)}</span></div>`).join('')}</div>`;
  renderTelegramStatus(r.telegram);
  if(r.checking&&page==='settings'&&settingsTab==='engines')packageTimer=setTimeout(()=>action(()=>loadPackages()),2000);
}
$('#loadPackages').onclick=()=>action(()=>loadPackages(true));
document.addEventListener('click',e=>{const b=e.target.closest('[data-copy-engine]');if(!b)return;action(async()=>{const text=$('code',b.closest('details')).textContent;if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(text);toast('Commands copied. Run them yourself in the laptop terminal.');}else{const range=document.createRange();range.selectNodeContents($('code',b.closest('details')));const selection=getSelection();selection.removeAllRanges();selection.addRange(range);toast('Commands selected. Copy them using your browser’s Copy action.','info');}});});

// Keep each icon element alive across polling; update only changed row content.
function reconcileJobs(html){
  const list=$('#jobs'),template=document.createElement('template');template.innerHTML=html;
  const existing=new Map($$('[data-progress-job]',list).map(n=>[n.dataset.progressJob,n]));
  const wanted=new Set();let cursor=list.firstElementChild;
  for(const fresh of [...template.content.children]){
    const key=fresh.dataset.progressJob;wanted.add(key);let row=existing.get(key);
    if(row&&!row.querySelector('[data-select-job]')){row.replaceWith(fresh);if(cursor===row)cursor=fresh;row=fresh;}
    if(row){for(let i=1;i<fresh.children.length;i++){if(row.children[i].innerHTML!==fresh.children[i].innerHTML)row.children[i].innerHTML=fresh.children[i].innerHTML;}}
    else row=fresh;
    if(row!==cursor)list.insertBefore(row,cursor);cursor=row.nextElementSibling;
  }
  for(const node of [...list.children])if(!wanted.has(node.dataset.progressJob))node.remove();
}
function cleanLinks(text){const seen=new Set();return (text.match(/https?:\/\/[^\s<>"']+/gi)||[]).map(x=>x.replace(/[.,;!?)\]}]+$/g,'')).filter(x=>{try{const u=new URL(x);u.hash='';if(!u.hostname||u.username||u.password)return false;const key=u.href;if(seen.has(key))return false;seen.add(key);return true;}catch{return false;}});}
function updateLinkCount(){const n=cleanLinks($('#downloadForm [name=urls]').value).length;const output=$('#linkCount');output.textContent=n+' '+(n===1?'link':'links');output.classList.toggle('over-limit',n>500);}
$('#downloadForm [name=urls]').addEventListener('input',updateLinkCount);
for(const dialog of $$('dialog')){
  let outside=false;
  const isOutside=e=>{const r=dialog.getBoundingClientRect();return e.target===dialog&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom);};
  dialog.addEventListener('pointerdown',e=>{outside=isOutside(e);});
  dialog.addEventListener('pointerup',e=>{if(outside&&isOutside(e))closeDialog(dialog);outside=false;});
  dialog.addEventListener('close',raiseToast);
  dialog.addEventListener('cancel',()=>{if(dialog.id==='previewDialog')clearPreview();});
}
const settingGroups={
  transferControls:[
    ['simultaneous_downloads','Concurrent downloads','jobs','Website downloads. Reducing this limit safely returns excess jobs to the queue. Browser extraction stays one at a time; torrents have a separate limit.'],
    ['reserve_gib','Keep SSD space free','GiB','Pause new downloads before the SSD fills up.'],
    ['media_kib','Website speed limit','speed','Per active website download; 0 means unlimited.'],
    ['torrent_memory_mib','Torrent memory ceiling','MiB','128–1536 MiB. This is a ceiling, not preallocated memory.'],
    ['torrent_concurrency','Active torrent downloads','count','Keep low on the 2 GB ZedAir.'],
    ['torrent_peers_global','Global torrent peer limit','peers','Total connection ceiling across all torrents. Applied automatically; higher limits use more RAM.'],
    ['torrent_peers_per_torrent','Peer limit per torrent','peers','Applies to existing and new ZedAir torrents. The global ceiling still applies.'],
    ['torrent_down_kib','Torrent download limit','speed','Shared by all torrents.'],
    ['torrent_up_kib','Torrent upload limit','speed','At least 1 KiB/s.'],
    ['seed_ratio','Stop seeding at ratio','×','0 stops seeding after the download.'],
    ['retry_count','Automatic retries','retries','Waits 1, 2, 4… minutes between attempts.'],
    ['playlist_limit','Playlist item limit','items','Maximum items per playlist.']],
  threadsControls:[['threads_gap_min','Gap between jobs · minimum','s'],['threads_gap_max','Gap between jobs · maximum','s'],['threads_cooldown_minutes','Default rate-limit cooldown','min','A longer server Retry-After is respected.']],
  instagramControls:[['instagram_gap_min','Gap between jobs · minimum','s'],['instagram_gap_max','Gap between jobs · maximum','s'],['instagram_media_min','Gap between media · minimum','s'],['instagram_media_max','Gap between media · maximum','s'],['instagram_cooldown_hours','Rate-limit cooldown','h']],
  browserControls:[
    ['browser_timeout','Discovery budget','s'],['browser_settle','Wait for quality variants','s'],
    ['browser_min_memory_mib','Minimum memory headroom','MiB'],['browser_max_frames','Frames inspected','frames'],
    ['browser_candidates','Media candidate limit','candidates'],['refresh_attempts','Automatic link refreshes','attempts'],['http_timeout','HTTP timeout','s']],
  alertControls:[
    ['alert_cpu_percent','CPU alert threshold','%'],['alert_ram_percent','RAM alert threshold','%'],
    ['alert_disk_percent','System disk threshold','%'],['alert_temperature_c','Temperature threshold','°C'],
    ['alert_sustain_seconds','Usage must stay high for','s'],['alert_cooldown_minutes','Repeat alert cooldown','min']]
};
const savingSettings=new Map();let settingsSaveChain=Promise.resolve();
function buildSettingControls(){
  if($('#transferControls').children.length)return;
  for(const [id,entries] of Object.entries(settingGroups))$('#'+id).innerHTML=entries.map(([key,label,unit,note])=>{
    const spec=state.settings_schema[key];return `<label class="range-control"><span class="range-heading"><span>${E(label)}</span><output id="value-${key}" for="setting-${key}"></output></span><input id="setting-${key}" name="${key}" type="range" min="${spec.min}" max="${spec.max}" step="${spec.step}" data-unit="${E(unit)}" data-autosave><button type="button" class="range-edit" data-adjust-range="setting-${key}">Adjust</button><span class="range-bounds"><span>${spec.min}</span><span>${spec.max}</span></span>${note?`<small>${E(note)}</small>`:''}</label>`;
  }).join('');
}
function rangeValue(field){return field._choices?field._choices[Number(field.value)]:Number(field.value);}
function rangeLabel(field,value){return field.dataset.unit==='speed'?(value===0?'Unlimited':bytes(value*1024)+'/s'):value+' '+field.dataset.unit;}
function paintRange(field){const value=rangeValue(field);$('#value-'+field.name).textContent=rangeLabel(field,value);field.setAttribute('aria-valuetext',rangeLabel(field,value));field.style.setProperty('--range-fill',100*(field.value-field.min)/(field.max-field.min||1)+'%');}
function setRange(field,value){
  if(field.dataset.unit==='speed'){
    const min=state.settings_schema[field.name].min;
    field._choices=[...new Set([min,128,256,512,1024,2048,4096,8192,16384,32768,65536,100000,Number(value)])].filter(x=>x>=min).sort((a,b)=>a-b);
    field.min=0;field.max=field._choices.length-1;field.step=1;field.value=field._choices.indexOf(Number(value));
    const bounds=$$('.range-bounds span',field.closest('label'));bounds[0].textContent=min?'1 KiB/s':'Unlimited';bounds[1].textContent='98 MiB/s';
  }else field.value=value;
  paintRange(field);
}
$('#settingsForm').addEventListener('input',e=>{if(e.target.type==='range')paintRange(e.target);});
$('#settingsForm').addEventListener('change',e=>{
  const field=e.target;if(!field.matches('[data-autosave]'))return;
  const name=field.name,value=field.type==='checkbox'?field.checked:rangeValue(field),ticket={};
  savingSettings.set(name,ticket);$('#settingsSaveStatus').textContent='Saving…';$('#settingsSaveStatus').classList.remove('save-error');
  settingsSaveChain=settingsSaveChain.then(async()=>{
    if(savingSettings.get(name)!==ticket)return;
    const previous=state.settings[name];
    try{await api('settings',{[name]:value});state.settings[name]=value;}
    catch(error){if(savingSettings.get(name)===ticket){if(field.type==='checkbox')field.checked=previous;else setRange(field,previous);}$('#settingsSaveStatus').classList.add('save-error');toast('Could not save '+name.replaceAll('_',' ')+': '+error.message,'error');}
    finally{if(savingSettings.get(name)===ticket)savingSettings.delete(name);if(!savingSettings.size)$('#settingsSaveStatus').textContent=$('#settingsSaveStatus').classList.contains('save-error')?'Save failed · try again':'Saved automatically';}
  });
});

function renderTelegramStatus(result){
  const status=$('#telegramResult');
  status.textContent=result.pending?'Test queued…':(result.ok?'Last delivery succeeded. ':'')+(result.diagnostics||[]).concat(result.errors||[],result.warnings||[]).join('; ')+(result.sent_at?' · '+new Date(result.sent_at*1000).toLocaleTimeString():'');
  status.classList.toggle('form-error',result.ok===false);
}

$$("[data-queue-lane]").forEach(button=>button.onclick=()=>{queueLane=button.dataset.queueLane;selectedJobs.clear();queueOffset=0;$("#batchFilter").value="";$$("[data-queue-lane]").forEach(b=>{b.classList.toggle("selected",b===button);b.setAttribute("aria-pressed",String(b===button));});renderJobs();});
