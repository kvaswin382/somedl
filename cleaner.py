"""Cooperative storage scans. All paths remain inside the configured media root."""
import os
import queue
import time
from pathlib import Path
from storage_tools import visible_files, stamp, duplicates, thumbnail_status, VIDEO, IMAGE, delete_batch

THRESHOLDS=(100,200,300,400,500,1024)


def torrent_folder(desk,torrent):
    base=Path(torrent['downloadDir']).resolve()
    root=desk.root.resolve()
    base.relative_to(root)
    parents=[]
    for item in torrent.get('files',[]):
        p=(base/item['name']).resolve()
        p.relative_to(base);p.relative_to(root)
        parents.append(p.parent)
    target=Path(os.path.commonpath(parents)) if parents else base
    # The common parent uses actual file paths, not the display name of a torrent.
    while target!=base and not target.is_dir():target=target.parent
    return target.relative_to(root).as_posix().removeprefix('./') if target!=root else ''


def scan(desk,job,mode):
    desk.destination('',reserve=False)
    if mode=='duplicates':
        result=duplicates(desk,job)
        rows=[{**f,'size':g['size'],'group':g['hash']} for g in result['groups'] for f in g['files']]
    else:
        rows=[];count=0
        for p in visible_files(desk.root):
            desk.tasks.check(job);count+=1
            if count>100000:raise ValueError('Scan exceeds 100,000 files; narrow the media root')
            st=p.stat()
            if st.st_size>100*1024**2:rows.append({'path':p.relative_to(desk.root).as_posix(),'size':st.st_size,'stamp':stamp(p),'mtime':st.st_mtime})
            if count%100==0:job['detail']=f'Checked {count:,} files · {len(rows):,} large files';time.sleep(.005)
        result={'files':count}
    rows.sort(key=lambda f:(-f['size'],f['path']))
    return {'entries':rows,'files':result['files'],'mode':mode,'scanned_at':time.time()}


def start(desk,mode):
    if mode not in ('duplicates','large'):raise ValueError('Choose duplicates or large files')
    with desk.lock,desk.tasks.lock:
        for j in desk.tasks.jobs.values():
            if j['kind']=='cleaner-'+mode and j['status'] in ('queued','running'):return {'id':j['id']}
        queued=desk.tasks.submit('cleaner-'+mode,lambda job:scan(desk,job,mode))
        # Keep one result per tab; repeated whole-drive scans must not accumulate RAM.
        for key,j in list(desk.tasks.jobs.items()):
            if j['kind']=='cleaner-'+mode and j['status'] not in ('queued','running'):del desk.tasks.jobs[key]
        return queued


def result(desk,key,threshold=100,offset=0):
    if threshold not in THRESHOLDS or offset<0:raise ValueError('Invalid Cleaner filter')
    with desk.tasks.lock:
        job=desk.tasks.jobs.get(key)
        if not job or not job['kind'].startswith('cleaner-'):raise ValueError('Scan expired; scan again')
        status={k:job.get(k) for k in ('id','status','detail','bytes')}
        data=job.get('result')
    if not data:return status
    rows=[r for r in data['entries'] if not r.get('deleted') and (data['mode']=='duplicates' or r['size']>threshold*1024**2)]
    entries=[];pending=[]
    for row in rows[offset:offset+60]:
        item=dict(row);p=desk.root/row['path'];suffix=p.suffix.lower()
        item['preview']='image' if suffix in IMAGE else 'video' if suffix in VIDEO else ''
        try:
            item['thumbnail']=suffix in VIDEO and thumbnail_status(desk,p)=='ready'
            if suffix in VIDEO and thumbnail_status(desk,p)=='pending':pending.append(p)
        except OSError:item['thumbnail']=False
        entries.append(item)
    if pending:
        from storage_tools import queue_thumbnails
        queue_thumbnails(desk,pending[:20])
    return {**status,'previews_pending':bool(pending),'entries':entries,'total':len(rows),'offset':offset,'scanned_at':data['scanned_at'],'files':data['files']}


def remove(desk,data,task=None):
    with desk.file_lock:
        job=desk.tasks.jobs.get(data.get('scan'))
        if not job or job['status']!='done' or not job['kind'].startswith('cleaner-'):raise ValueError('Complete a Cleaner scan first')
        rows=job['result']['entries'];selected=data.get('paths')
        if data.get('confirm') is not True or not isinstance(selected,list) or not 1<=len(selected)<=100 or len(set(selected))!=len(selected):raise ValueError('Confirm deleting 1–100 selected files')
        lookup={r['path']:r for r in rows if not r.get('deleted')}
        if any(p not in lookup for p in selected):raise ValueError('Selection changed; refresh the scan')
        if job['result']['mode']=='duplicates':
            from storage_tools import identical
            # Keep a currently unchanged, byte-identical copy for every selected file.
            for name in selected:
                row=lookup[name]
                keep=next((r for r in lookup.values() if r.get('group')==row['group'] and r['path'] not in selected),None)
                if not keep:raise ValueError('Keep at least one copy in each duplicate group')
                a=desk.destination(name,reserve=False);b=desk.destination(keep['path'],reserve=False)
                if task:task['detail']='Verifying '+name;desk.tasks.check(task)
                if stamp(a)!=row['stamp'] or stamp(b)!=keep['stamp'] or not identical(a,b,lambda:desk.tasks.check(task) if task else None) or stamp(b)!=keep['stamp']:raise ValueError('Duplicate files changed; scan again')
        if task:desk.tasks.check(task);task['detail']=f'Deleting {len(selected)} selected files'
        answer=delete_batch(desk,{'confirm':True,'files':[{'path':n,'stamp':lookup[n]['stamp']} for n in selected]},task)
        for n in selected:lookup[n]['deleted']=True
        return answer


def directory_sizes(desk,path):
    """Asynchronous recursive totals cached briefly; never traverse on an HTTP worker."""
    key=str(path)
    with desk.lock,desk.tasks.lock:
        cache=getattr(desk,'directory_size_cache',None)
        if cache is None:cache={};desk.directory_size_cache=cache
        old=cache.get(key)
        if old:
            task=desk.tasks.jobs.get(old['id'])
            if task and task['status'] in ('queued','running'):return {},True,''
            if task and task['status']=='error':return {},False,task['detail']
            if task and task['status']=='done' and time.time()-old['at']<120:return task['result'],False,''
        def work(job):
            totals={};count=0
            for p in visible_files(path):
                desk.tasks.check(job);count+=1
                if count>100000:raise ValueError('Folder scan exceeds 100,000 files')
                rel=p.relative_to(path)
                if len(rel.parts)>1:totals[rel.parts[0]]=totals.get(rel.parts[0],0)+p.stat().st_size
                if count%100==0:job['detail']=f'Checking folder sizes · {count:,} files';time.sleep(.005)
            return totals
        task=desk.tasks.submit('folder-sizes',work);cache[key]={'id':task['id'],'at':time.time()}
        if len(cache)>30:cache.pop(next(iter(cache)))
        return {},True,''
