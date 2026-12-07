'use strict';
let batchSignature='',downloadStep=0,folderEdited=false,suggestionTimer,suggestionRequest=0;
function renderBatches(){
  const all=state.batches||[],items=all.filter(b=>!b.finished),signature=JSON.stringify(all);$('#batchCount').textContent=items.length?`(${items.length})`:'';
  if(signature!==batchSignature){
    batchSignature=signature;const filterValue=$('#batchFilter').value;
    $('#batchFilter').innerHTML='<option value="">All downloads</option><option value="legacy">Individual downloads</option>'+all.map(b=>`<option value="${b.id}">${E(b.name)}</option>`).join('');$('#batchFilter').value=all.some(b=>b.id===filterValue)||filterValue==='legacy'?filterValue:'';
    $('#batchList').innerHTML=items.map((b,i)=>`<article class="batch-row"><div><strong>${E(b.name)}</strong><small>${b.done||0}/${b.total} finished · ${b.active||0} active${b.paused?' · Paused':''}</small></div><div class="batch-buttons"><button class="secondary compact" data-batch="${b.id}" data-batch-action="details">Details</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="up" aria-label="Move ${E(b.name)} up" ${i===0?'disabled':''}>↑</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="down" aria-label="Move ${E(b.name)} down" ${i===items.length-1?'disabled':''}>↓</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="rename">Rename</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="parallel" aria-pressed="${!!b.parallel}">Parallel: ${b.parallel?'on':'off'}</button><button class="primary compact ${b.paused?'queue-start':'queue-pause'}" data-batch="${b.id}" data-batch-action="${b.paused?'start':'pause'}">${b.paused?'Start':'Pause'}</button><button class="primary compact queue-clear" data-batch="${b.id}" data-batch-action="remove">Delete</button></div></article>`).join('')||'<p class="hint">No active batches.</p>';
  }
  const tp=state.threads_policy||{},policy=state.instagram_policy||{};
  for(const [lane,p] of [['instagram',policy],['threads',tp]]){
    const notice=$('#'+lane+'QueueNotice'),limited=p.cooldown_until>Date.now()/1000;
    notice.hidden=!['all',lane].includes(queueLane)||(!p.review&&!limited);
    notice.textContent=p.review?`${lane==='instagram'?'Instagram':'Threads'}: account verification required.`:limited?`${lane==='instagram'?'Instagram':'Threads'}: rate limited until ${appDate(p.cooldown_until)}.`:'';
  }
  $('#threadsResume').hidden=!['all','threads'].includes(queueLane)||!tp.review;
}
$('#batchFilter').onchange=()=>{selectedJobs.clear();queueOffset=0;renderJobs();};
document.addEventListener('click',event=>{const button=event.target.closest('[data-batch-action]');if(!button)return;action(async()=>{
  const data={id:button.dataset.batch,action:button.dataset.batchAction},batch=state.batches.find(b=>b.id===data.id);if(!batch)return;
  if(data.action==='details'){await showBatchDetails(data.id);return;}
  if(data.action==='remove'){if(!await uiMessage(`Delete batch “${batch.name}” and its queue entries? Active transfers will stop. Downloaded and partial files stay.`,{title:'Delete batch',accept:'Delete entries',danger:true}))return;data.confirm=true;}
  if(data.action==='rename'){data.name=await uiMessage('Enter a batch name',{title:'Rename batch',input:true,accept:'Rename'});if(!data.name)return;}
  if(data.action==='parallel')data.value=!batch.parallel;
  button.disabled=true;try{await api('batches/action',data);await refresh();}finally{button.disabled=false;}
});});
$('#pauseWaiting').onclick=()=>action(async()=>{const r=await api('jobs/pause-waiting',{lane:queueLane});toast(`${r.count} fresh downloads paused.`);await refresh();});
$('#pauseRetrying').onclick=()=>tabAction('pause');
$('#clearTab').onclick=()=>tabAction('remove');
function tabAction(operation){action(async()=>{const tab=filter;if(operation==='remove'&&!await uiMessage(`Clear all entries in ${tab==='done'?'Finished':tab==='error'?'Attention':tab}, in this queue across all pages? Downloaded and partial files stay.`,{title:'Clear queue entries',accept:'Clear All',danger:true}))return;const r=await api('jobs/tab-action',{tab,lane:queueLane,action:operation,confirm:operation==='remove'});toast(`${r.count} entries updated. Files kept.`);await refresh();});}
$('#instagramResume').onclick=()=>action(async()=>{if(!await uiMessage('Resume after verifying your Instagram account? Rate-limit delays remain.',{title:'Resume Instagram',accept:'Account verified'}))return;await api('instagram/resume',{confirm:true});toast('Instagram hold cleared.');await refresh();});
function setDownloadStep(step){
  if(step===1&&!cleanLinks($('#downloadForm [name=urls]').value).length){toast('Add at least one valid URL first.','warning');return;}
  downloadStep=step;$$('[data-download-panel]').forEach(e=>e.hidden=Number(e.dataset.downloadPanel)!==step);$$('[data-download-step]').forEach(e=>e.classList.toggle('selected',Number(e.dataset.downloadStep)===step));
  $('#downloadNext').hidden=step===1;$('#downloadBack').hidden=step===0;$('#downloadSubmit').hidden=step===0;
}
$$('[data-download-step]').forEach(b=>b.onclick=()=>setDownloadStep(Number(b.dataset.downloadStep)));$('#downloadNext').onclick=()=>setDownloadStep(1);$('#downloadBack').onclick=()=>setDownloadStep(0);
$('#downloadForm').addEventListener('submit',event=>{if(downloadStep===0){event.preventDefault();event.stopImmediatePropagation();setDownloadStep(1);}},true);
function suggestedPlatform(url){const host=new URL(url).hostname.toLowerCase().replace(/^www\./,'');const names={'instagram.com':'Instagram','youtube.com':'YouTube','youtu.be':'YouTube','facebook.com':'Facebook','fb.watch':'Facebook','threads.net':'Threads','threads.com':'Threads','reddit.com':'Reddit','redd.it':'Reddit','x.com':'X','twitter.com':'X','tiktok.com':'TikTok'};for(const [domain,name] of Object.entries(names))if(host===domain||host.endsWith('.'+domain))return name;const parts=host.split('.');const label=parts.at(-2)==='co'||parts.at(-2)==='com'?parts.at(-3):parts.at(-2)||parts[0];return (label||'Other').replace(/^./,s=>s.toUpperCase());}
$('#downloadForm [name=urls]').addEventListener('input',()=>{if(folderEdited)return;const links=cleanLinks($('#downloadForm [name=urls]').value),names=new Set(links.map(suggestedPlatform));$('#downloadForm [name=folder]').value=names.size===1?[...names][0]:'';});
const folderField=$('#downloadForm [name=folder]');folderField.addEventListener('input',()=>{folderEdited=true;clearTimeout(suggestionTimer);const sequence=++suggestionRequest;suggestionTimer=setTimeout(async()=>{try{const r=await api('folder-suggestions?prefix='+encodeURIComponent(folderField.value));if(sequence===suggestionRequest)$('#destinationSuggestions').innerHTML=r.paths.map(path=>`<option value="${E(path)}"></option>`).join('');}catch{$('#destinationSuggestions').innerHTML='';}},250);});
$('#downloadForm').addEventListener('reset',()=>{folderEdited=false;setDownloadStep(0);});
// On touch screens, sliders require explicit adjustment mode. Scrolling cannot autosave.
let lastPointerType='mouse';document.addEventListener('pointerdown',event=>{lastPointerType=event.pointerType;const field=event.target;if(field.type!=='range'||event.pointerType!=='touch')return;field._touchBefore=field.value;if(!field.dataset.adjusting)event.preventDefault();},true);
for(const type of ['input','change'])document.addEventListener(type,event=>{const field=event.target;if(field.type==='range'&&lastPointerType==='touch'&&!field.dataset.adjusting){if(field._touchBefore!==undefined)field.value=field._touchBefore;event.stopImmediatePropagation();event.preventDefault();}},true);
document.addEventListener('click',event=>{const button=event.target.closest('[data-adjust-range]');if(!button)return;const field=document.getElementById(button.dataset.adjustRange);if(field.dataset.adjusting){delete field.dataset.adjusting;button.textContent='Adjust';}else{field.dataset.adjusting='1';button.textContent='Done';field.focus();}});

document.addEventListener('click',event=>{const button=event.target.closest('[data-torrent-tab]');if(!button)return;const trackers=button.dataset.torrentTab==='trackers';$('#torrentFilesForm')?.toggleAttribute('hidden',trackers);$('.torrent-trackers').hidden=!trackers;$$('[data-torrent-tab]').forEach(b=>b.classList.toggle('selected',b===button));});

function syncBatchOptions(){const enabled=$('#downloadForm [name=create_batch]').checked;$('#downloadBatchOptions').hidden=!enabled;$$('input',$('#downloadBatchOptions')).forEach(input=>input.disabled=!enabled);}
$('#downloadForm [name=create_batch]').addEventListener('change',syncBatchOptions);
async function showBatchDetails(id){
 const batch=await api('batch?id='+encodeURIComponent(id));$('#detailDialog').classList.remove('torrent-detail');$('#detailTitle').textContent=batch.name;
 $('#detailBody').innerHTML=`<div class="batch-detail-summary"><p>Added ${E(appDate(batch.created))} · ${batch.jobs.length} downloads</p><p>${batch.finished?'Finished · all downloads saved':`${batch.paused?'Paused':'Enabled'} · ${batch.parallel?'Parallel allowed':'Runs in batch order'}`}</p></div><div class="batch-detail-jobs">${batch.jobs.map(j=>`<article><h3>${E(j.name||j.url)}</h3><dl><dt>Source URL</dt><dd>${E(j.url)}</dd><dt>Destination</dt><dd>${E(j.destination)}</dd><dt>Filename</dt><dd>${E(j.filename||'Automatic media title')}</dd><dt>Engine / status</dt><dd>${E(engineName(j))} · ${E(labels[j.status]||j.status)} · ${j.attempts} attempts</dd><dt>Quality / format</dt><dd>${E(j.quality)} · ${E(j.container)}</dd><dt>Options</dt><dd>Playlist: ${j.playlist?'yes':'no'} · Subtitles: ${j.subtitles?'yes':'no'} · Browser fallback: ${j.browser_fallback?'yes':'no'} · Images only: ${j.images_only?'yes':'no'} · Cookie profile: ${E(j.cookie_profile||'auto')}</dd><dt>Progress</dt><dd>${Number(j.progress||0).toFixed(1)}% · ${j.items||0} items${j.done?' · '+bytes(j.done)+(j.total?' / '+bytes(j.total):''):''}</dd><dt>Added / updated</dt><dd>${E(appDate(j.created))} / ${E(appDate(j.updated))}</dd>${j.profile_mode?`<dt>Collection</dt><dd>${E(j.profile_mode)} · ${E(j.profile_username)}</dd>`:''}${j.next_try?`<dt>Next retry</dt><dd>${E(appDate(j.next_try))}</dd>`:''}${j.detail||j.last_error?`<dt>Latest status</dt><dd>${E(j.last_error||j.detail)}</dd>`:''}</dl><button class="secondary compact" data-detail="${j.id}">Full item details &amp; log</button></article>`).join('')||'<p>No queue entries remain in this batch.</p>'}</div>`;
 openDialog('detailDialog');
}

$('#threadsResume').onclick=()=>action(async()=>{if(!await uiMessage('Resume after verifying your Threads account? Rate-limit delays remain.'))return;await api('threads/resume',{confirm:true});await refresh();});
