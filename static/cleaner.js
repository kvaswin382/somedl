'use strict';
let cleanerMode='duplicates',cleanerView='list',cleanerOffset=0,cleanerRows=[],cleanerTimer,cleanerRequest=0,cleanerDeletion='',cleanerScans={},cleanerPreviewPolls=0,cleanerSelected=new Set();
async function loadCleaner(){
  clearTimeout(cleanerTimer);const req=++cleanerRequest;let id=cleanerScans[cleanerMode];
  if(!id){const tasks=await api('tasks');if(req!==cleanerRequest)return;const last=tasks.tasks.filter(t=>t.kind==='cleaner-'+cleanerMode).pop();if(last){id=last.id;cleanerScans[cleanerMode]=id;}}
  $('#cleanerThresholdLabel').hidden=cleanerMode!=='large';
  $$('[data-cleaner-mode]').forEach(b=>b.classList.toggle('selected',b.dataset.cleanerMode===cleanerMode));
  if(!id){$('#cleanerScan').disabled=false;$('#cleanerPrevious').disabled=true;$('#cleanerNext').disabled=true;$('#cleanerCount').textContent='';cleanerRows=[];renderCleaner();$('#cleanerStatus').textContent='Scan the entire Zedair folder to review '+(cleanerMode==='duplicates'?'byte-identical copies. Keep one copy per group.':'large files, largest first.');return;}
  const r=await api('cleaner?id='+encodeURIComponent(id)+'&threshold='+$('#cleanerThreshold').value+'&offset='+cleanerOffset);
  if(req!==cleanerRequest)return;
  if(r.status==='done'&&cleanerOffset&&(r.total||0)<=cleanerOffset){cleanerOffset=Math.max(0,Math.floor(((r.total||1)-1)/60)*60);return loadCleaner();}
  $('#cleanerStatus').textContent=r.status==='done'?`${r.total} matches · ${r.files} files checked · ${new Date(r.scanned_at*1000).toLocaleString()}`:`${r.status}: ${r.detail}${r.bytes?' · '+bytes(r.bytes)+' checked':''}`;
  $('#cleanerScan').disabled=['queued','running'].includes(r.status);
  cleanerRows=r.entries||[];$('#cleanerPrevious').disabled=!cleanerOffset;$('#cleanerNext').disabled=cleanerOffset+60>=(r.total||0);$('#cleanerCount').textContent=r.total?`${cleanerOffset+1}–${Math.min(cleanerOffset+60,r.total)} of ${r.total}`:'';
  renderCleaner();
  if((['queued','running'].includes(r.status)||(r.previews_pending&&cleanerPreviewPolls++<30))&&page==='settings'&&settingsTab==='cleaner')cleanerTimer=setTimeout(()=>action(loadCleaner),2000);
}
function renderCleaner(){
  const target=$('#cleanerResults');target.className='cleaner-results '+cleanerView;
  target.innerHTML=cleanerRows.map((f,i)=>{const url=f.thumbnail?'/api/thumbnail?path='+encodeURIComponent(f.path):f.preview==='image'?'/api/preview?path='+encodeURIComponent(f.path):'';
    return `<article class="cleaner-item"><input type="checkbox" aria-label="Select ${E(f.path)}" data-cleaner-select="${i}" ${cleanerSelected.has(f.path)?'checked':''}><button type="button" class="cleaner-preview" data-cleaner-preview="${i}" aria-label="Preview ${E(f.path)}">${url?`<img src="${url}" loading="lazy" decoding="async" alt="">`:`<span>${f.preview==='video'?'▶':'▤'}</span>`}</button><div class="cleaner-info"><strong>${E(f.path.split('/').pop())}</strong><small>${E(parent(f.path)||'Zedair')}</small><b>${bytes(f.size)}</b>${f.group?`<small>Duplicate group ${E(f.group.slice(0,8))}</small>`:''}</div><button class="secondary danger compact" data-cleaner-delete="${i}">Delete</button></article>`;}).join('')||'<p class="hint">No files to display.</p>';
  $('#cleanerDelete').textContent=`Delete selected${cleanerSelected.size?' ('+cleanerSelected.size+')':''}`;$('#cleanerDelete').disabled=!cleanerSelected.size||!!cleanerDeletion;
}
async function cleanerDeleteFiles(paths){
  if(cleanerDeletion)return;
  if(!await uiMessage(`Permanently delete ${paths.length} selected file(s)? This cannot be undone. Active or changed files are protected.`,{title:'Delete files',accept:'Delete',danger:true}))return;
  const r=await api('cleaner/delete',{scan:cleanerScans[cleanerMode],paths,confirm:true});cleanerDeletion=r.id;renderCleaner();await cleanerDeleteProgress();
}
async function cleanerDeleteProgress(){
  const r=await api('tasks?id='+encodeURIComponent(cleanerDeletion)),task=r.tasks.find(t=>t.id===cleanerDeletion);
  if(!task){cleanerDeletion='';throw Error('Deletion task expired. Refresh the scan.');}
  $('#cleanerStatus').textContent=task.status+': '+task.detail;
  if(['queued','running'].includes(task.status)){setTimeout(()=>action(cleanerDeleteProgress),1500);return;}
  cleanerDeletion='';cleanerSelected.clear();if(task.status==='done'){toast('Selected files deleted.');await loadCleaner();}else{renderCleaner();throw Error(task.detail);}
}
$('#cleanerScan').onclick=()=>action(async()=>{const r=await api('cleaner/scan',{mode:cleanerMode});cleanerScans[cleanerMode]=r.id;cleanerOffset=0;cleanerPreviewPolls=0;cleanerSelected.clear();await loadCleaner();});
$('#cleanerThreshold').onchange=()=>{cleanerOffset=0;cleanerSelected.clear();action(loadCleaner);};
$('#cleanerPrevious').onclick=()=>{cleanerOffset=Math.max(0,cleanerOffset-60);action(loadCleaner);};
$('#cleanerNext').onclick=()=>{cleanerOffset+=60;action(loadCleaner);};
$('#cleanerDelete').onclick=()=>action(()=>cleanerDeleteFiles([...cleanerSelected]));
document.addEventListener('change',e=>{if(e.target.dataset.cleanerSelect!==undefined){const f=cleanerRows[Number(e.target.dataset.cleanerSelect)];if(e.target.checked){if(cleanerSelected.size>=100){e.target.checked=false;toast('Select up to 100 files at a time.');return;}cleanerSelected.add(f.path);}else cleanerSelected.delete(f.path);renderCleaner();}});
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
  if(b.dataset.cleanerMode){cleanerMode=b.dataset.cleanerMode;cleanerOffset=0;cleanerSelected.clear();action(loadCleaner);}
  if(b.dataset.cleanerView){cleanerView=b.dataset.cleanerView;$$('[data-cleaner-view]').forEach(x=>x.classList.toggle('selected',x===b));renderCleaner();}
  if(b.dataset.cleanerDelete!==undefined)action(()=>cleanerDeleteFiles([cleanerRows[Number(b.dataset.cleanerDelete)].path]));
  if(b.dataset.cleanerPreview!==undefined){const f=cleanerRows[Number(b.dataset.cleanerPreview)];if(f.preview)action(()=>showPreview(f.path,f.preview));}
});
