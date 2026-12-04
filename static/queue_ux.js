'use strict';
let batchSignature='',downloadStep=0,folderEdited=false,suggestionTimer,suggestionRequest=0;
function renderBatches(){
  const items=state.batches||[],signature=JSON.stringify(items);$('#batchCount').textContent=items.length?`(${items.length})`:'';
  if(signature!==batchSignature){
    batchSignature=signature;const filterValue=$('#batchFilter').value;
    $('#batchFilter').innerHTML='<option value="">All downloads</option><option value="legacy">Existing unbatched downloads</option>'+items.map(b=>`<option value="${b.id}">${E(b.name)}</option>`).join('');$('#batchFilter').value=filterValue;
    $('#batchList').innerHTML=items.map((b,i)=>`<article class="batch-row"><div><strong>${E(b.name)}</strong><small>${b.done||0}/${b.total} finished · ${b.active||0} active${b.paused?' · Paused':''}</small></div><div class="batch-buttons"><button class="secondary compact" data-batch="${b.id}" data-batch-action="up" aria-label="Move ${E(b.name)} up" ${i===0?'disabled':''}>↑</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="down" aria-label="Move ${E(b.name)} down" ${i===items.length-1?'disabled':''}>↓</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="rename">Rename</button><button class="secondary compact" data-batch="${b.id}" data-batch-action="parallel" aria-pressed="${!!b.parallel}">Parallel: ${b.parallel?'on':'off'}</button><button class="primary compact ${b.paused?'queue-start':'queue-pause'}" data-batch="${b.id}" data-batch-action="${b.paused?'start':'pause'}">${b.paused?'Start':'Pause'}</button><button class="primary compact queue-clear" data-batch="${b.id}" data-batch-action="remove">Delete</button></div></article>`).join('')||'<p class="hint">New submissions become batches. Existing downloads stay unchanged.</p>';
  }
  const policy=state.instagram_policy||{},notice=$('#instagramQueueNotice');notice.hidden=!policy.review&&!(policy.cooldown_until>Date.now()/1000);
  notice.textContent=policy.review?'Instagram is held for account verification. Check the account, then use Account verified in Settings.':`Instagram is cooling down until ${appDate(policy.cooldown_until)}. Stories also wait during account restrictions.`;
}
$('#batchFilter').onchange=()=>{selectedJobs.clear();queueOffset=0;renderJobs();};
document.addEventListener('click',event=>{const button=event.target.closest('[data-batch-action]');if(!button)return;action(async()=>{
  const data={id:button.dataset.batch,action:button.dataset.batchAction},batch=state.batches.find(b=>b.id===data.id);if(!batch)return;
  if(data.action==='remove'){if(!await uiMessage(`Delete batch “${batch.name}” and its queue entries? Active transfers will stop. Downloaded and partial files stay.`,{title:'Delete batch',accept:'Delete entries',danger:true}))return;data.confirm=true;}
  if(data.action==='rename'){data.name=await uiMessage('Enter a batch name',{title:'Rename batch',input:true,accept:'Rename'});if(!data.name)return;}
  if(data.action==='parallel')data.value=!batch.parallel;
  button.disabled=true;try{await api('batches/action',data);await refresh();}finally{button.disabled=false;}
});});
$('#pauseWaiting').onclick=()=>action(async()=>{const r=await api('jobs/pause-waiting',{});toast(`${r.count} fresh downloads paused.`);await refresh();});
$('#pauseRetrying').onclick=()=>tabAction('pause');
$('#clearTab').onclick=()=>tabAction('remove');
function tabAction(operation){action(async()=>{const tab=filter;if(operation==='remove'&&!await uiMessage(`Clear all entries in ${tab==='done'?'Finished':tab==='error'?'Attention':tab}, across all pages? Downloaded and partial files stay.`,{title:'Clear queue entries',accept:'Clear All',danger:true}))return;const r=await api('jobs/tab-action',{tab,action:operation,confirm:operation==='remove'});toast(`${r.count} entries updated. Files kept.`);await refresh();});}
$('#instagramResume').onclick=()=>action(async()=>{if(!await uiMessage('Have you checked the Instagram account and completed any login or verification request? Existing rate-limit cooldowns will still be respected.',{title:'Resume Instagram',accept:'Account verified'}))return;await api('instagram/resume',{confirm:true});toast('Instagram verification hold cleared. Retry failed items when ready.');await refresh();});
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
