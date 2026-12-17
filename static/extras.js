'use strict';
// These controls reuse the desk's existing dialogs, blue palette and API guard.
let cloudAvailable=[];
let remotePicker={name:'',path:'',choose:null},remoteConfigName='',taskPoll,duplicateScan='',activityBefore=null;
function updateRemoteDownloadControls(){
  const form=$('#remoteDownloadForm'),ready=!!form.remote.value;
  $('#remoteDownloadBrowse').disabled=!ready;$('button[type=submit]',form).disabled=!ready;
  $('#remoteDownloadEmpty').hidden=ready;
}
function updateRemoteLinkCount(){const n=cleanLinks($('#remoteDownloadForm').urls.value).length;$('#remoteLinkCount').textContent=n+' '+(n===1?'link':'links');$('#remoteLinkCount').classList.toggle('over-limit',n>500);}
$('#remoteDownloadForm').urls.oninput=updateRemoteLinkCount;
$('#remoteDownloadForm').remote.onchange=()=>{$('#remoteDownloadForm').remote_path.value='';updateRemoteDownloadControls();};
$('#remoteDownloadForm').onsubmit=e=>{e.preventDefault();action(async()=>{
  const form=e.target,data=Object.fromEntries(new FormData(form));
  if(!data.remote)throw Error('Add and select a remote first.');
  data.urls=cleanLinks(data.urls);data.filename=data.filename.trim();data.playlist=false;
  const button=$('button[type=submit]',form);button.disabled=true;
  try{const result=await api('jobs',data);form.urls.value='';updateRemoteLinkCount();$('#remoteDownloadResult').textContent=`${result.ids.length} cloud download(s) queued${result.skipped?`; ${result.skipped} duplicate(s) skipped`:''}. View progress in Downloads.`;toast('Cloud downloads queued.');await refresh();}
  finally{updateRemoteDownloadControls();}
});};
async function browseRemote(name,path,choose){if(!name)throw Error('Select a remote first.');remotePicker={name,path,choose};await showRemoteFolder();openDialog('remoteDialog');}
async function showRemoteFolder(){
  const r=await api('remotes/browse?remote='+encodeURIComponent(remotePicker.name)+'&path='+encodeURIComponent(remotePicker.path));
  $('#remoteLocation').textContent=r.remote+':/'+r.path;$('#remoteUp').disabled=!r.path;
  $('#remoteFolders').innerHTML=r.folders.map(n=>`<button type="button" class="file-row" data-remote-folder="${E(n)}"><span>▰</span><strong>${E(n)}</strong><small>Open →</small></button>`).join('')||'<p class="hint">No subfolders.</p>';
}
$('#remoteUp').onclick=()=>action(async()=>{remotePicker.path=parent(remotePicker.path);await showRemoteFolder();});
$('#remoteMkdir').onclick=()=>action(async()=>{const name=await uiMessage('Create a folder here.',{title:'New remote folder',input:true,accept:'Create'});if(!name)return;if(/[/:\\]/.test(name)||name==='.'||name==='..')throw Error('Use one folder name.');await api('remotes/mkdir',{remote:remotePicker.name,path:join(remotePicker.path,name)});await showRemoteFolder();});
$('#remoteChoose').onclick=()=>{remotePicker.choose(remotePicker.path);closeDialog($('#remoteDialog'));};
$('#remoteDownloadBrowse').onclick=()=>action(()=>browseRemote($('#remoteDownloadForm').remote.value,$('#remoteDownloadForm').remote_path.value,p=>$('#remoteDownloadForm').remote_path.value=p));
$('#backupBrowse').onclick=()=>action(()=>browseRemote($('#backupForm').remote.value,$('#backupForm').path.value,p=>$('#backupForm').path.value=p));
$('#refreshRemotes').onclick=()=>action(loadCloud);
let cloudLoad=0,cloudTab='remotes',cloudPath='',cloudOffset=0,cloudEntries=[],cloudCopy=null,streamInfo=null;
function cloudView(tab){cloudTab=tab;$('#backupTasks').hidden=!['files','backups'].includes(tab);$$('[data-cloud-panel]').forEach(p=>p.hidden=p.dataset.cloudPanel!==tab);$$('[data-cloud-tab]').forEach(b=>b.classList.toggle('selected',b.dataset.cloudTab===tab));if(tab==='files')action(loadCloudFiles);if(tab==='streaming')action(loadStreaming);if(tab==='backups')action(loadBackupHistory);}

async function loadCloud(){
  const request=++cloudLoad,r=await api('remotes');
  if(request!==cloudLoad)return;
  const form=$('#backupForm'),current=form.remote.value;
  const download=$('#remoteDownloadForm'),selected=download.remote.value,available=r.remotes.filter(n=>!(r.pending||[]).includes(n));
  download.remote.innerHTML=available.length?available.map(n=>`<option value="${E(n)}">${E(n)}:</option>`).join(''):'<option value="">Add a remote first</option>';
  if(available.includes(selected))download.remote.value=selected;
  if(download.remote.value!==selected)download.remote_path.value='';
  cloudAvailable=available;updateRemoteDownloadControls();$('#backupNow').disabled=!available.length;$('#saveBackupSchedule').disabled=!available.length;
  form.remote.innerHTML=r.remotes.filter(n=>!(r.pending||[]).includes(n)).map(n=>`<option value="${E(n)}">${E(n)}</option>`).join('');if(r.remotes.includes(current))form.remote.value=current;
  for(const selector of ['#cloudBrowseRemote','#cloudCopyForm [name=remote]','#streamForm [name=remote]']){const el=$(selector),selected=el.value;el.innerHTML=available.map(n=>`<option value="${E(n)}">${E(n)}:</option>`).join('');if(available.includes(selected))el.value=selected;}
  $('#remoteConfigPath').textContent='App config: '+r.config_path;
  $('#remoteList').innerHTML=r.remotes.map(n=>`<div class="remote-entry"><button class="secondary compact" ${(r.pending||[]).includes(n)?'data-resume-remote':'data-browse-remote'}="${E(n)}">${(r.pending||[]).includes(n)?'Continue setup:':'▰'} ${E(n)}:</button><button class="text-button danger" data-remove-remote="${E(n)}">Remove</button></div>`).join('')||'<p class="hint">No remotes configured yet.</p>';
  await loadSchedules();if(cloudTab==='files')await loadCloudFiles();if(cloudTab==='streaming')await loadStreaming();
  if(!form.dataset.loaded){const saved=(await api('schedules')).backup||{};if(saved.remote&&r.remotes.includes(saved.remote))form.remote.value=saved.remote;form.path.value=saved.path||'';form.dataset.loaded='1';}
  await pollTasks();
}
$('#backupForm').remote.onchange=()=>{$('#backupForm').path.value='';};
async function newRemote(encrypted=false){return action(async()=>{
  const r=await api('remotes/providers');remoteConfigName='';
  $('#remoteConfigFields').innerHTML='<label>Remote name<input name="name" required maxlength="64" pattern="[A-Za-z0-9][A-Za-z0-9_.-]*"></label><label>Provider<select name="provider">'+r.providers.sort((a,b)=>a.description.localeCompare(b.description)).map(p=>`<option value="${E(p.name)}" ${p.name===(encrypted?'crypt':'drive')?'selected':''}>${E(p.description)} (${E(p.name)})</option>`).join('')+'</select></label>';
  $('#remoteConfigError').textContent='';$('#remoteConfigFields').insertAdjacentHTML('afterbegin','<label>Find provider<input id="providerSearch" type="search" placeholder="Google Drive, crypt, S3…"></label>');$('#remoteWizardTitle').textContent=encrypted?'Add encrypted remote':'Add remote';$('#remoteWizardStep').textContent=encrypted?'Encrypt a folder on an existing remote':'Choose a storage provider';$('#providerSearch').oninput=e=>{for(const o of $$('#remoteConfigFields option'))o.hidden=!o.textContent.toLowerCase().includes(e.target.value.toLowerCase());};openDialog('remoteConfigDialog');
});}
$('#newRemote').onclick=()=>newRemote(false);
$('#newCryptRemote').onclick=()=>newRemote(true);
function questionField(o){
  const help=E(o.Help||'').replace(/https?:\/\/[^\s<&]+/g,url=>`<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`);
  const examples=o.Examples||[];let field;
  if(o.Name==='remote'&&cloudAvailable.length){
    const defaultName=cloudAvailable[0];
    field=`<select id="wizardBaseRemote">${cloudAvailable.map(n=>`<option value="${E(n)}">${E(n)}:</option>`).join('')}</select><div class="input-button"><input name="answer" value="${E(defaultName)}:encrypted" required><button type="button" class="secondary compact" id="wizardRemoteBrowse">Browse</button></div>`;
  }
  else
  if(o.Exclusive||o.Type==='bool')field=`<select name="answer">${(examples.length?examples:[{Value:'true',Help:'Yes'},{Value:'false',Help:'No'}]).map(x=>`<option value="${E(x.Value)}" ${String(o.Default)===x.Value?'selected':''}>${E(x.Help||x.Value)}</option>`).join('')}</select>`;
  else if(o.IsPassword)field='<input name="answer" type="password" autocomplete="new-password">';
  else field=`<textarea name="answer" rows="3">${E(o.Default===null?'':o.Default??'')}</textarea>`;
  const titles={client_id:'Client ID (optional)',client_secret:'Client secret (optional)',config_token:'Authorization token',config_fs_advanced:'Advanced settings',password:'Encryption password',password2:'Encryption salt (optional)',remote:'Storage location',filename_encryption:'Filename encryption',directory_name_encryption:'Encrypt folder names'};
  const title=titles[o.Name]||String(o.Name||'Configuration').replace(/^config_/,'').replaceAll('_',' ');
  if(o.Required)field=field.replace('name="answer"','name="answer" required');
  const authorization=/token|authorize|auth/i.test(o.Name||'');
  return `<label>${E(title.charAt(0).toUpperCase()+title.slice(1))}${field}</label>${help?(authorization?`<p class="config-help">${help}</p>`:`<details><summary>Help</summary><p class="config-help">${help}</p></details>`):""}${!o.Exclusive&&examples.length?'<details><summary>Suggested values</summary>'+examples.map(x=>`<p><code>${E(x.Value)}</code> — ${E(x.Help)}</p>`).join('')+'</details>':''}`;
}
document.addEventListener('change',e=>{if(e.target.id==='wizardBaseRemote')$('#remoteConfigForm [name=answer]').value=e.target.value+':encrypted';});
document.addEventListener('click',e=>{if(e.target.closest('#wizardRemoteBrowse'))action(()=>browseRemote($('#wizardBaseRemote').value,'',p=>$('#remoteConfigForm [name=answer]').value=$('#wizardBaseRemote').value+':'+p));});
$('#remoteConfigForm').onsubmit=e=>{e.preventDefault();action(async()=>{
  const button=$('button[type=submit]',e.target);button.disabled=true;
  try{const data=Object.fromEntries(new FormData(e.target));const r=await api('remotes/configure',remoteConfigName?{action:'answer',name:remoteConfigName,answer:data.answer??''}:{action:'start',...data});remoteConfigName=r.name;
    if(r.done){closeDialog($('#remoteConfigDialog'));toast('Remote configured.');await loadCloud();return;}
    $('#remoteConfigFields').innerHTML=questionField(r.option);$('#remoteConfigError').textContent=r.error||'';$('#remoteWizardStep').textContent='Configure '+r.name;
  }finally{button.disabled=false;}
});};
function scheduleEditor(id){
  $('#'+id).innerHTML=`<label class="check"><input name="enabled" type="checkbox">Enable automatic ${id==='backupSchedule'?'backup':'reboot'}</label><div class="form-grid"><label>Repeat<select name="repeat"><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option><option value="yearly">Yearly</option><option value="custom">Custom cron</option></select></label><label><span class="schedule-zone">Time · Asia/Kolkata</span><input name="time" type="time" value="03:00"></label><label data-calendar="weekday" hidden>Weekday<select name="weekday">${['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'].map((x,i)=>`<option value="${i}">${x}</option>`).join('')}</select></label><label data-calendar="day" hidden>Day of month<input name="day" type="number" min="1" max="31" value="1"></label><label data-calendar="month" hidden>Month<select name="month">${Array.from({length:12},(_,i)=>`<option value="${i+1}">${new Date(2025,i,1).toLocaleString(undefined,{month:'long'})}</option>`).join('')}</select></label></div><label data-calendar="cron" hidden>Cron · minute hour day month weekday<input name="cron" maxlength="100" value="0 3 * * *"><small>Numbers, *, ranges, steps and commas. Weekday 0 is Sunday.</small></label>`;
  const repeat=$('[name=repeat]',$('#'+id));repeat.onchange=()=>{const box=$('#'+id),v=repeat.value;for(const key of ['weekday','day','month','cron'])$('[data-calendar='+key+']',box).hidden=!(key==='weekday'?v==='weekly':key==='day'?['monthly','yearly'].includes(v):key==='month'?v==='yearly':v==='custom');$('[name=time]',box).closest('label').hidden=v==='custom';};
}
scheduleEditor('backupSchedule');scheduleEditor('rebootSchedule');
function cronValue(form){const [h,m]=form.time.value.split(':').map(Number),v=form.repeat.value;if(v==='custom')return form.cron.value.trim();if(!Number.isFinite(h)||!Number.isFinite(m))throw Error('Choose a valid time.');return `${m} ${h} ${['monthly','yearly'].includes(v)?form.day.value:'*'} ${v==='yearly'?form.month.value:'*'} ${v==='weekly'?form.weekday.value:'*'}`;}
function backupModeChanged(){const scheduled=$('#backupMode').value==='scheduled';$('#backupSchedule').hidden=!scheduled;$('#saveBackupSchedule').hidden=!scheduled;$('#backupNow').textContent=scheduled?'Run now':'Start backup';}
$('#backupMode').onchange=()=>{$('#backupForm').enabled.checked=$('#backupMode').value==='scheduled';backupModeChanged();};
backupModeChanged();
function backupArchiveChanged(){const f=$('#backupForm'),seven=f.archive_format.value==='7z';$('#backupPasswordFields').hidden=!seven;$('#backupCompression').hidden=f.archive_format.value==='tar';$('#backupArchiveHint').textContent=seven?'Creates a temporary 7z archive on external storage, then uploads and removes it.':'Streams directly to the remote without a temporary archive.';}
$('#backupForm').compression_level.oninput=e=>$('#backupCompressionLabel').textContent=e.target.value+(e.target.value==='1'?' · Fast':e.target.value==='5'?' · Smaller files':'');
$('#backupForm').archive_format.onchange=backupArchiveChanged;
backupArchiveChanged();
function backupValues(){const f=$('#backupForm');if(f.archive_format.value==='7z'&&f.archive_password.value!==f.archive_password_confirm.value)throw Error('Archive passwords do not match.');return {compression_level:Number(f.compression_level.value),archive_format:f.archive_format.value,password:f.archive_format.value==='7z'?f.archive_password.value:'',reuse_password:f.archive_format.value==='7z'&&f.reuse_password.checked,remote:f.remote.value,path:f.path.value,scope:f.scope.value,selected:f.selected_paths.value.split('\n').map(p=>p.trim()).filter(Boolean),days:Number(f.days.value)};}
let schedulesLoaded=false;
async function loadSchedules(){
  if(!schedulesLoaded){const r=await api('schedules');for(const kind of ['backup','reboot']){const f=$('#'+kind+'Form'),s=r[kind]||{};f.enabled.checked=!!s.enabled;if(s.cron){f.repeat.value='custom';f.cron.value=s.cron;f.repeat.onchange();}if(kind==='backup'){$('#backupMode').value=s.enabled?'scheduled':'once';backupModeChanged();if(s.remote&&[...f.remote.options].some(o=>o.value===s.remote))f.remote.value=s.remote;f.path.value=s.path||'';f.archive_format.value=s.archive_format||'tar.gz';f.compression_level.value=s.compression_level||1;f.compression_level.dispatchEvent(new Event('input'));$('#backupSavedPassword').hidden=!s.password_saved;f.reuse_password.checked=!!s.password_saved;backupArchiveChanged();f.scope.value=s.scope||'system';f.selected_paths.value=(s.selected||[]).join('\n');f.scope.onchange();f.days.value=s.days||30;}}schedulesLoaded=true;$('#retentionLabel').textContent=$('#backupForm').days.value+' days';}
  const r=await api('system/control');$('#systemControlResult').textContent=r.detail||'';
}
$('#backupForm').days.oninput=e=>$('#retentionLabel').textContent=e.target.value+' days';
for(const kind of ['backup','reboot'])$('#'+kind+'Form').onsubmit=e=>{e.preventDefault();action(async()=>{const saved=await api('schedules',{kind,enabled:e.target.enabled.checked,cron:cronValue(e.target),...(kind==='backup'?backupValues():{})});if(kind==='backup'){e.target.archive_password.value='';e.target.archive_password_confirm.value='';$('#backupSavedPassword').hidden=!saved.password_saved;e.target.reuse_password.checked=!!saved.password_saved;}toast('Schedule saved in '+state.settings.timezone+' time.');});};
$('#backupNow').onclick=()=>action(async()=>{const button=$('#backupNow');button.disabled=true;try{await api('backups/start',backupValues());$('#backupForm').archive_password.value='';$('#backupForm').archive_password_confirm.value='';toast('Backup queued.');await pollTasks();}finally{button.disabled=false;}});
async function loadBackupHistory(){const r=await api('backups');$('#backupHistory').innerHTML=r.backups.map(b=>`<div class="backup-history-row"><div><strong>${E(b.remote)}</strong><p>${E(b.path)}</p></div><time>${E(appDate(b.created))}</time></div>`).join('')||'<p class="hint">Completed backups will appear here.</p>';}
let backupWasRunning=false;
async function pollTasks(){
  clearTimeout(taskPoll);if(!state||document.hidden)return;
  const r=await api('tasks');
  const backupRunning=r.tasks.some(t=>t.kind==='backup'&&['queued','running'].includes(t.status));
  if(backupWasRunning&&!backupRunning&&cloudTab==='backups')await loadBackupHistory();
  backupWasRunning=backupRunning;
  function rows(kinds){return r.tasks.filter(t=>kinds.includes(t.kind)).reverse().map(t=>`<div class="task-row"><div><strong>${E(t.kind.replaceAll('-',' ').replace(/^./,c=>c.toUpperCase()))} · ${E(t.status.replace(/^./,c=>c.toUpperCase()))}</strong><p class="hint">${E(t.detail)}${t.bytes?' · '+bytes(t.bytes)+(t.kind==='duplicate-delete'?' checked':''):''}</p>${['backup','remote-copy'].includes(t.kind)?`<progress max="100" ${Number.isFinite(t.progress)?'value="'+Math.min(100,Math.max(0,t.progress))+'"':t.status==='done'?'value="100"':''} aria-label="Upload progress"></progress><p class="hint">${E(t.phase||'') }${t.speed?' · '+bytes(t.speed)+'/s':''}${Number.isFinite(t.progress)?' · '+Math.floor(t.progress)+'%':''}</p>`:''}${t.kind==='duplicate-delete'?`<progress max="100" value="${Math.max(0,Math.min(100,Number(t.progress)||0))}" aria-label="Duplicate deletion progress"></progress><p class="hint">${Number(t.removed)||0} / ${Number(t.total)||0} extra copies deleted · ${Math.floor(Number(t.progress)||0)}%</p>`:''}</div>${['running','queued'].includes(t.status)?`<button class="secondary compact" data-stop-task="${E(t.id)}">Stop safely</button>`:t.kind==='duplicates'&&t.status==='done'?`<button class="secondary compact" data-review-duplicates="${E(t.id)}">Review</button>`:''}</div>`).join('');}
  $('#storageTasks').innerHTML=rows(['duplicates','duplicate-delete']);$('#backupTasks').innerHTML=rows(['backup','remote-copy']);$('#thumbnailTasks').innerHTML=rows(['thumbnails']);$('#thumbnailQueueLabel').textContent='Thumbnail queue · '+r.tasks.filter(t=>t.kind==='thumbnails'&&['running','queued'].includes(t.status)).length+' active';
  if(page==='settings'&&['backup','storage'].includes(settingsTab))taskPoll=setTimeout(()=>action(pollTasks),2500);
}
$('#scanDuplicates').onclick=()=>action(async()=>{await api('duplicates/scan',{});await pollTasks();});
$('#scanThumbnails').onclick=()=>action(async()=>{await api('thumbnails/scan',{});await pollTasks();});
async function reviewDuplicates(id){
  const r=await api('tasks?id='+encodeURIComponent(id)),t=r.tasks.find(t=>t.id===id);if(!t?.result)return;duplicateScan=id;
  const groups=t.result.groups;$('#duplicateReport').innerHTML=`<h3>${groups.length} duplicate groups · ${bytes(t.result.recoverable)} recoverable</h3>${groups.length?'<label>Keep<select id="duplicateKeep"><option value="oldest">Oldest modified copy</option><option value="newest">Newest modified copy</option><option value="manual">Choose manually below</option></select></label>':''}`+groups.map(g=>`<details class="duplicate-group"><summary>${g.files.length} copies · ${bytes(g.size)} each</summary><label>Retain this copy<select data-duplicate-hash="${E(g.hash)}">${g.files.map(f=>`<option value="${E(f.path)}">${E(f.path)} · ${appDate(f.mtime)}</option>`).join('')}</select></label></details>`).join('')+(groups.length?'<button class="secondary danger" id="deleteDuplicates">Delete extra copies</button>':'<p class="hint">No identical files found.</p>');
  if(groups.length)$('#deleteDuplicates').onclick=()=>action(async()=>{
    const button=$('#deleteDuplicates'),scan=duplicateScan,keep=$('#duplicateKeep').value;
    const selected=keep==='manual'?Object.fromEntries($$('[data-duplicate-hash]').map(s=>[s.dataset.duplicateHash,s.value])):{};
    if(!await uiMessage('Delete duplicate copies? One verified copy per group stays.',{danger:true,accept:'Delete extra copies'}))return;
    button.disabled=true;button.textContent='Queuing deletion…';
    try{await api('duplicates/delete',{scan,keep,selected,confirm:true});$('#duplicateReport').textContent='Deletion queued.';await pollTasks();}
    catch(error){button.disabled=false;button.textContent='Delete extra copies';throw error;}
  });
}
$('#deleteSelected').onclick=()=>action(async()=>{if(!await uiMessage(`Permanently delete ${selectedFiles.size} selected files?`,{danger:true,accept:'Delete files'}))return;await api('files/delete',{files:[...selectedFiles].map(([path,stamp])=>({path,stamp})),confirm:true});selectedFiles.clear();await loadFiles();});
function uploadChunk(id,offset,blob,progress){
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    xhr.upload.onprogress=e=>progress(Math.min(e.loaded,blob.size));
    xhr.open('POST','/api/files/upload');xhr.responseType='json';xhr.timeout=120000;
    xhr.setRequestHeader('Content-Type','application/octet-stream');
    xhr.setRequestHeader('X-Zedair-CSRF',csrf);xhr.setRequestHeader('X-Zedair-Upload',id);
    xhr.setRequestHeader('X-Zedair-Offset',String(offset));
    xhr.onload=()=>{
      const result=xhr.response;
      if(xhr.status<200||xhr.status>=300){reject(Error(result?.error||'Upload failed (HTTP '+xhr.status+')'));return;}
      if(result?.offset!==offset+blob.size){reject(Error('Server acknowledged an unexpected upload offset'));return;}
      resolve(result);
    };
    xhr.onerror=()=>reject(Error('Upload connection lost. Check your connection to ZedAir.'));
    xhr.ontimeout=()=>reject(Error('Upload timed out waiting for ZedAir.'));
    xhr.onabort=()=>reject(Error('Upload cancelled.'));
    xhr.send(blob);
  });
}
let uploadingFiles=false;
$('#uploadFiles').onchange=e=>action(async()=>{
  const input=e.target,files=[...input.files];input.value='';
  if(uploadingFiles)throw Error('Wait for the current uploads to finish.');
  if(files.length>20)throw Error('Upload up to 20 files at a time.');
  if(!files.length)return;
  uploadingFiles=true;input.disabled=true;
  const folder=filePath;
  try{
    $('#uploadProgress').innerHTML=files.map((f,i)=>`<div class="upload-row" id="upload-${i}"><strong>${E(f.name)}</strong><progress max="100" value="0"></progress><span>Waiting</span></div>`).join('');
    for(let i=0;i<files.length;i++){
      const file=files[i],row=$('#upload-'+i),label=$('span',row),bar=$('progress',row);let id;
      try{
        const r=await api('files/upload',{action:'start',folder,name:file.name,size:file.size});id=r.id;
        if(!Number.isInteger(r.chunk_bytes)||r.chunk_bytes<1)throw Error('Refresh the page after updating ZedAir to enable binary uploads.');
        const chunkBytes=Math.min(r.chunk_bytes,4*1024*1024),started=performance.now();
        const update=sent=>{
          bar.value=file.size?100*sent/file.size:0;
          const elapsed=(performance.now()-started)/1000;
          label.textContent=bytes(sent)+' / '+bytes(file.size)+(elapsed>=0.25?' · '+bytes(sent/elapsed)+'/s':'');
        };
        for(let offset=0;offset<file.size;){
          const blob=file.slice(offset,offset+chunkBytes);
          const result=await uploadChunk(id,offset,blob,loaded=>update(offset+loaded));
          offset=result.offset;update(offset);
        }
        label.textContent='Saving to Storage…';
        await api('files/upload',{action:'finish',id});bar.value=100;
        label.textContent='Uploaded'+(file.size?' · '+bytes(file.size/Math.max(.001,(performance.now()-started)/1000))+'/s average':'');
      }catch(error){label.textContent=error.message;if(id)try{await api('files/upload',{action:'cancel',id});}catch{}}
    }
    if(page==='files')await loadFiles();
  }finally{uploadingFiles=false;input.disabled=false;}
});
async function loadProcesses(){
  if(!$('#showProcesses').checked)return;const r=await api('processes');
  $('#processList').innerHTML='<div class="table-scroll"><table><thead><tr><th>Process</th><th>PID</th><th>RAM</th><th>CPU</th><th></th></tr></thead><tbody>'+r.processes.map(p=>`<tr><td>${E(p.name)}</td><td>${p.pid}</td><td>${bytes(p.ram)}</td><td>${p.cpu}%</td><td>${p.worker?`<button class="secondary compact" data-stop-task="${E(p.worker)}" data-kind="${E(p.kind)}">Stop safely</button>`:''}</td></tr>`).join('')+'</tbody></table></div><p class="hint">CPU per core · only Zedair workers can be stopped.</p>';
}
$('#showProcesses').onchange=()=>{$('#processList').hidden=!$('#showProcesses').checked;if($('#showProcesses').checked)action(loadProcesses);};
function activityTitle(event){const labels={'web /api/settings':'Settings updated','web /api/platforms':'Platform settings updated','web /api/plugins':'Plugin operation','download running':'Download started','download done':'Download completed','download error':'Download failed','download retry':'Download retry scheduled'};return labels[event]||event.replace(/^web \/api\//,'Action: ').replaceAll('/',' · ');}
async function loadActivity(older=false){
 const params=new URLSearchParams({q:$('#activityQuery').value.trim()});if(older&&activityBefore)params.set('before',activityBefore);
 const r=await api('activity?'+params);if(!older){$('#activityList').innerHTML='';activityBefore=null;}
 $('#activityList').insertAdjacentHTML('beforeend',r.entries.map(e=>{const level=/error|failed/i.test(e.event)?'error':/done|completed/i.test(e.event)?'success':'info';return `<details class="activity-entry"><summary><span class="activity-dot ${level}"></span><span class="activity-title">${E(activityTitle(e.event))}</span><time>${E(appDate(e.time))}</time><span class="activity-chevron">⌄</span></summary><pre>${E(e.detail||'No additional details.')}</pre>${e.job?`<a class="secondary diagnostic-log-link" href="/api/job/log?id=${encodeURIComponent(e.job)}" download>Download diagnostic log</a>`:''}</details>`;}).join(''));
 if(!$('#activityList').children.length)$('#activityList').innerHTML='<p class="hint">No matching activity.</p>';
 if(r.entries.length)activityBefore=r.entries.at(-1).id;$('#olderActivity').disabled=r.entries.length<30;
}
$('#activitySearch').onsubmit=e=>{e.preventDefault();action(()=>loadActivity());};
$('#refreshActivity').onclick=()=>action(()=>loadActivity());$('#olderActivity').onclick=()=>action(()=>loadActivity(true));
$('#clearActivity').onclick=()=>action(async()=>{if(!await uiMessage('Clear the activity journal?',{danger:true}))return;await api('activity/clear',{confirm:true});await loadActivity();});
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;action(async()=>{
  if(b.dataset.remoteFolder!==undefined){remotePicker.path=join(remotePicker.path,b.dataset.remoteFolder);await showRemoteFolder();}
  if(b.dataset.resumeRemote){const r=await api('remotes/configure',{action:'resume',name:b.dataset.resumeRemote});remoteConfigName=r.name;$('#remoteConfigFields').innerHTML=questionField(r.option);$('#remoteConfigError').textContent=r.error||'';$('#remoteWizardStep').textContent='Configure '+r.name;openDialog('remoteConfigDialog');}
  if(b.dataset.removeRemote){if(!await uiMessage('Remove this remote configuration from Zedair? Files in the cloud will stay untouched.',{danger:true,accept:'Remove remote'}))return;await api('remotes/delete',{remote:b.dataset.removeRemote,confirm:true});await loadCloud();}
  if(b.dataset.browseRemote){$('#cloudBrowseRemote').value=b.dataset.browseRemote;cloudPath='';cloudView('files');}
  if(b.dataset.cloudTab)cloudView(b.dataset.cloudTab);
  if(b.dataset.cloudFolder!==undefined){cloudPath=b.dataset.cloudFolder;await loadCloudFiles();}
  if(b.dataset.cloudCopy!==undefined){cloudCopy=cloudEntries[Number(b.dataset.cloudCopy)];$('#cloudCopySource').textContent=$('#cloudBrowseRemote').value+':'+join(cloudPath,cloudCopy.name);$('#cloudCopyForm').path.value='';openDialog('cloudCopyDialog');}
  if(b.dataset.stopTask){if(!await uiMessage('Stop this Zedair worker safely? Completed files are kept; a remote stream restarts from zero.'))return;await api('tasks/stop',{id:b.dataset.stopTask,kind:b.dataset.kind||'background'});await pollTasks();}
  if(b.dataset.reviewDuplicates)await reviewDuplicates(b.dataset.reviewDuplicates);
  if(b.dataset.setCover){await api('folders/cover',{path:b.dataset.setCover,stamp:b.dataset.stamp});toast('Folder cover updated.');await loadFiles();}
  if(b.dataset.settingsTab==='storage')await pollTasks();
});});

function appendTorrentTrackers(t,id){
  const trackers=t.trackerStats||[];
  $('#detailBody').insertAdjacentHTML('beforeend',`<section class="torrent-trackers"><h3>Trackers &amp; peers</h3><p class="hint">Connected ${t.peersConnected||0} · sending to us ${t.peersSendingToUs||0} · receiving from us ${t.peersGettingFromUs||0}</p><div class="torrent-tracker-list">${trackers.map(x=>`<article><strong>${E(x.host||x.announce||'Unknown')}</strong><div><span>Seeders: ${x.seederCount>=0?x.seederCount:'—'}</span><span>Leechers: ${x.leecherCount>=0?x.leecherCount:'—'}</span></div><small>${E(x.lastAnnounceResult||'No announcement yet')}</small></article>`).join('')||'<p class="hint">No trackers reported yet.</p>'}</div><form id="trackerForm"><label>Add trackers<textarea name="trackers" rows="3" placeholder="One tracker URL per line"></textarea></label><div class="dialog-actions"><button class="secondary" type="button" data-torrent="${E(id)}" data-action="announce">Refresh announcements</button><button class="primary" type="submit">Add trackers</button></div></form></section>`);
  $('#trackerForm').onsubmit=e=>{e.preventDefault();action(async()=>{await api('torrent/action',{id,action:'trackers',trackers:e.target.trackers.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)});toast('Trackers updated.');await showTorrentFiles(id);});};
}

let timezoneLoaded=false;
async function loadTimezone(){if(timezoneLoaded)return;const r=await api('timezones');$('#globalTimezone').innerHTML=r.timezones.map(z=>`<option value="${E(z)}">${E(z.replaceAll('_',' '))}</option>`).join('');$('#globalTimezone').value=state.settings.timezone;timezoneLoaded=true;}
$('#globalTimezone').onchange=()=>action(async()=>{const value=$('#globalTimezone').value;try{await api('settings',{timezone:value});await refresh();renderSettings();toast('Global timezone saved.');}catch(e){$('#globalTimezone').value=state.settings.timezone;throw e;}});

$('#importRemote').onclick=()=>openDialog('remoteImportDialog');
$('#remoteImportForm').onsubmit=e=>{e.preventDefault();action(async()=>{const f=e.target,file=f.config.files[0],button=$('button[type=submit]',f);if(!file||file.size>1048576)throw Error('Choose an rclone config smaller than 1 MiB.');button.disabled=true;try{const r=await api('remotes/import',{content:await file.text(),password:f.password.value});f.reset();closeDialog($('#remoteImportDialog'));toast(r.added.length+' remotes imported; '+r.skipped.length+' existing remotes preserved.');await loadCloud();}finally{button.disabled=false;}});};
async function loadCloudFiles(){const remote=$('#cloudBrowseRemote').value;if(!remote){$('#cloudFiles').innerHTML='<p class="hint">Add or import a remote first.</p>';return;}const path=cloudPath;$('#cloudFiles').textContent='Loading remote folder…';const [r,stream]=await Promise.all([api('remotes/files?remote='+encodeURIComponent(remote)+'&path='+encodeURIComponent(path)),api('remotes/serve')]);streamInfo=stream;if(remote!==$('#cloudBrowseRemote').value||path!==cloudPath)return;cloudEntries=r.entries;cloudOffset=0;renderCloudFiles();}
function renderCloudFiles(){const remote=$('#cloudBrowseRemote').value,term=$('#cloudSearch').value.toLowerCase();$('#cloudLocation').textContent=remote+':/'+cloudPath;$('#cloudUp').disabled=!cloudPath;const matching=cloudEntries.map((e,i)=>({e,i})).filter(({e})=>e.name.toLowerCase().includes(term));$('#cloudPrev').disabled=cloudOffset===0;$('#cloudNext').disabled=cloudOffset+50>=matching.length;$('#cloudCount').textContent=matching.length?`${cloudOffset+1}–${Math.min(cloudOffset+50,matching.length)} of ${matching.length}`:'No files';$('#cloudFiles').innerHTML=matching.slice(cloudOffset,cloudOffset+50).map(({e,i})=>{const path=join(cloudPath,e.name);let link='';if(!e.directory&&streamInfo?.running&&(streamInfo.urls.http||streamInfo.urls.webdav||streamInfo.urls.ftp)&&streamInfo.settings.remote===remote){const prefix=streamInfo.settings.path?streamInfo.settings.path+'/':'';if(path.startsWith(prefix))link=(streamInfo.urls.http||streamInfo.urls.webdav||streamInfo.urls.ftp)+path.slice(prefix.length).split('/').map(encodeURIComponent).join('/');}return `<div class="file-entry folder-entry"><${e.directory?'button':'div'} class="file-row" ${e.directory?`data-cloud-folder="${E(path)}"`:''}><span>${e.directory?'▰':'▤'}</span><strong>${E(e.name)}</strong><small>${e.directory?'Folder':bytes(e.size)}</small></${e.directory?'button':'div'}><div class="file-actions">${link?`<a class="secondary compact" href="${E(link)}" target="_blank" rel="noopener">Stream / copy link</a>`:''}<button class="secondary compact" data-cloud-copy="${i}">Copy to…</button></div></div>`;}).join('')||'<p class="hint">No matching files or folders.</p>';}
$('#cloudBrowseRemote').onchange=()=>{cloudPath='';action(loadCloudFiles);};$('#cloudUp').onclick=()=>{cloudPath=parent(cloudPath);action(loadCloudFiles);};$('#cloudRefresh').onclick=()=>action(loadCloudFiles);$('#cloudSearch').oninput=()=>{cloudOffset=0;renderCloudFiles();};$('#cloudPrev').onclick=()=>{cloudOffset=Math.max(0,cloudOffset-50);renderCloudFiles();};$('#cloudNext').onclick=()=>{cloudOffset+=50;renderCloudFiles();};
$('#cloudMkdir').onclick=()=>action(async()=>{const name=await uiMessage('Create inside '+$('#cloudBrowseRemote').value+':/'+cloudPath,{input:true,title:'New remote folder',accept:'Create'});if(!name)return;if(/[/:\\]/.test(name))throw Error('Use one folder name.');await api('remotes/mkdir',{remote:$('#cloudBrowseRemote').value,path:join(cloudPath,name)});await loadCloudFiles();});
$('#cloudCopyBrowse').onclick=()=>action(()=>browseRemote($('#cloudCopyForm').remote.value,$('#cloudCopyForm').path.value,p=>$('#cloudCopyForm').path.value=p));$('#cloudCopyForm').remote.onchange=()=>$('#cloudCopyForm').path.value='';
$('#cloudCopyForm').onsubmit=e=>{e.preventDefault();action(async()=>{const f=e.target,button=$('button[type=submit]',f);button.disabled=true;try{await api('remotes/copy',{remote:$('#cloudBrowseRemote').value,path:join(cloudPath,cloudCopy.name),directory:cloudCopy.directory,target_remote:f.remote.value,target_path:join(f.path.value,cloudCopy.name)});closeDialog($('#cloudCopyDialog'));toast('Remote copy queued.');await pollTasks();}finally{button.disabled=false;}});};
$('#streamBrowse').onclick=()=>action(()=>browseRemote($('#streamForm').remote.value,$('#streamForm').path.value,p=>$('#streamForm').path.value=p));$('#streamForm').remote.onchange=()=>$('#streamForm').path.value='';
$('#streamForm').buffer_mib.oninput=e=>$('#streamBufferLabel').textContent=e.target.value+' MiB';
function streamProtocolFields(){const selected=$('#streamForm').protocol.value;document.querySelectorAll('[data-stream-port]').forEach(el=>{const p=el.dataset.streamPort;el.hidden=!(selected==='all'||selected===p||(selected==='both'&&p!=='ftp'));el.querySelectorAll('input').forEach(input=>input.disabled=el.hidden);});}
$('#streamForm').protocol.onchange=streamProtocolFields;
async function loadStreaming(){const r=await api('remotes/serve');streamInfo=r;const f=$('#streamForm');if(!f.dataset.loaded){f.address.innerHTML=r.addresses.map(a=>`<option value="${E(a)}">${E(a)}${a==='0.0.0.0'?' (all LAN interfaces)':a==='127.0.0.1'?' (this laptop only)':''}</option>`).join('');if(r.settings.remote&&!r.settings.protocol)f.protocol.value='both';for(const [k,v] of Object.entries(r.settings)){if(f.elements[k])f.elements[k].value=v;}if(!r.running&&r.addresses.includes('0.0.0.0')&&(!r.settings.address||r.settings.address==='127.0.0.1'))f.address.value='0.0.0.0';f.dataset.loaded=f.remote.options.length?'1':'';f.buffer_mib.oninput({target:f.buffer_mib});streamProtocolFields();}$('#startRemoteServer').disabled=r.running;$('#stopRemoteServer').disabled=!r.running&&!Object.keys(r.urls).length;const settings=r.running?r.settings:{};const links=r.lan_urls||Object.fromEntries(Object.entries(r.urls).map(([k,v])=>[k,[v]]));$('#streamStatus').innerHTML=`<p class="hint">${r.running?'Running · '+r.readers+' active requests':'Stopped'}${r.error?' · '+E(r.error):''}</p>`+(r.running?`<dl><dt>Shared folder</dt><dd>${E(settings.remote)}:/${E(settings.path||'')}</dd><dt>Username</dt><dd>${E(settings.username)}</dd><dt>Access</dt><dd>Read-only · password required · ${settings.address==='127.0.0.1'?'this laptop only': 'LAN devices'}</dd><dt>Listener</dt><dd>${E(settings.address)}${Object.keys(r.urls).map(p=>' · '+E(p==='webdav'?'WebDAV':p.toUpperCase())+' '+E(settings[p+'_port'])).join('')}${r.urls.ftp?' · FTP passive '+E(settings.ftp_passive_min)+'–'+E(settings.ftp_passive_max):''}</dd><dt>RAM buffer</dt><dd>${E(settings.buffer_mib)} MiB shared</dd></dl>`:'')+Object.entries(links).map(([k,urls])=>urls.map(v=>`<p><strong>${E(k.toUpperCase())}</strong> <a href="${E(v)}" target="_blank" rel="noopener">${E(v)}</a></p>`).join('')).join('')+(r.running?'<p class="hint">VLC: Open Network Stream. Use your streaming credentials. HTTP/FTP are unencrypted; trusted LAN only. FTP requires the displayed passive ports.</p>':'')+(r.running&&!Object.values(links).some(x=>x.length)?'<p class="notice">No LAN address detected.</p>':'');}
$('#streamForm').onsubmit=e=>{e.preventDefault();action(async()=>{const f=e.target,button=$('#startRemoteServer');button.disabled=true;try{const data=Object.fromEntries(new FormData(f));for(const k of ['http_port','webdav_port','ftp_port','ftp_passive_min','ftp_passive_max','buffer_mib'])if(data[k]!==undefined)data[k]=Number(data[k]);streamInfo=await api('remotes/serve',data);f.password.value='';toast('Read-only streaming started.');await loadStreaming();}finally{button.disabled=!!streamInfo?.running;}});};
$('#stopRemoteServer').onclick=()=>action(async()=>{await api('remotes/serve',{action:'stop'});await loadStreaming();toast('Streaming stopped.');});

async function loadPlugins(){const r=await api('plugins',{action:'list'});$('#pluginList').innerHTML=r.plugins.map(p=>`<article class="panel"><strong>${E(p.name)}</strong><p class="hint">${E(p.domains.join(', ')||'All domains')} · ${p.enabled?'Enabled':'Disabled'}</p><button class="secondary compact" data-plugin="${p.id}" data-plugin-enabled="${!p.enabled}">${p.enabled?'Disable':'Enable'}</button> <button class="secondary compact" data-plugin="${p.id}" data-plugin-domains="${E(p.domains.join(', '))}">Edit domains</button> <button class="secondary compact danger" data-plugin="${p.id}" data-plugin-delete>Remove</button></article>`).join('')||'<p class="hint">No uploaded plugins.</p>';}
$('#loadPlugins').onclick=()=>action(loadPlugins);
$('#uploadPlugin').onclick=()=>action(async()=>{const file=$('#pluginFile').files[0];if(!file||!file.name.endsWith('.py')||file.size>524288)throw Error('Choose a .py file up to 512 KiB');await api('plugins',{action:'upload',name:file.name,source:await file.text(),domains:$('#pluginDomains').value});$('#pluginFile').value='';await loadPlugins();toast('Plugin uploaded · disabled.');});
document.addEventListener('click',event=>{const button=event.target.closest('[data-plugin]');if(!button)return;action(async()=>{const data={id:button.dataset.plugin,action:'update'};if(button.hasAttribute('data-plugin-delete')){if(!await uiMessage('Remove this plugin? Running jobs keep their current copy.',{title:'Remove plugin',accept:'Remove',danger:true}))return;data.action='delete';data.confirm=true;}else if(button.hasAttribute('data-plugin-domains')){const value=await uiMessage('Allowed domains, separated by commas. Leave empty for all sites.',{title:'Plugin domains',input:true,allowEmpty:true,value:button.dataset.pluginDomains,accept:'Save'});if(value===null)return;data.domains=value;}else{data.enabled=button.dataset.pluginEnabled==='true';if(data.enabled&&!await uiMessage('Enable this trusted Python plugin? It can run code with the same access as Zedair. Domain rules are not a sandbox.',{title:'Enable plugin',accept:'Enable'}))return;}await api('plugins',data);await loadPlugins();});});

$('#backupForm').scope.onchange=()=>{$('#backupSelection').hidden=$('#backupForm').scope.value!=='selected';};

let backupPickPath='';
async function browseBackup(path=''){
 backupPickPath=path;const r=await api('folders?path='+encodeURIComponent(path)+'&sort=name&order=asc');
 const box=$('#backupPicker');box.hidden=false;
 box.innerHTML=`<p>${E('Zedair/'+path)}</p><button type="button" class="secondary compact" data-backup-open="${E(parent(path))}">Up</button>`+r.entries.map(e=>{const p=join(path,e.name);return `<div class="backup-pick-row"><button type="button" class="secondary compact" data-backup-add="${E(p)}">Select</button> ${e.directory?`<button type="button" class="secondary compact" data-backup-open="${E(p)}">${E(e.name)}/</button>`:`<span>${E(e.name)}</span>`}</div>`;}).join('');
}
$('#backupPick').onclick=()=>action(()=>browseBackup(backupPickPath));
document.addEventListener('click',event=>{const b=event.target.closest('[data-backup-open],[data-backup-add]');if(!b)return;if(b.hasAttribute('data-backup-open'))action(()=>browseBackup(b.dataset.backupOpen));else{const f=$('#backupForm').selected_paths;f.value=[...new Set([...f.value.split(/\r?\n/).filter(Boolean),b.dataset.backupAdd])].join('\n');}});
