"""Small persisted batches. Existing jobs keep their empty batch_id."""
import secrets
import time
import datetime as dt
import app_time
import platforms

ACTIVE=('queued','running','retry','blocked')


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,name TEXT,position REAL,parallel INTEGER DEFAULT 0,paused INTEGER DEFAULT 0,created REAL)')


def create(desk,data):
    requested=data.get('create_batch',False)
    if type(requested) is not bool:raise ValueError('Create batch must be true or false')
    if not requested:return ''
    name=data.get('batch_name','')
    if not isinstance(name,str):raise ValueError('Batch name must be text')
    name=name.strip()
    if len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('Use a batch name of at most 80 characters')
    parallel=data.get('batch_parallel',False)
    if type(parallel) is not bool:raise ValueError('Parallel batch must be true or false')
    bid=secrets.token_hex(6)
    if not name:
        urls=data.get('urls',[])
        if not isinstance(urls,list):urls=[urls] if isinstance(urls,str) else []
        keys={platforms.platform_for(u) for u in urls if isinstance(u,str)}
        names={'youtube':'YouTube','instagram':'Instagram','facebook':'Facebook','reddit':'Reddit','threads':'Threads','x':'X'}
        label=names.get(next(iter(keys)),'Downloads') if len(keys)==1 else 'Downloads'
        stamp=dt.datetime.now(app_time.zone(desk)).strftime('%d %b · %I:%M %p').replace('· 0','· ')
        base=f'{label} · {stamp}';name=base;number=2
        while desk.rows('SELECT id FROM batches WHERE name=?',(name,)):
            name=f'{base} ({number})';number+=1
    desk.db.execute('INSERT INTO batches VALUES(?,?,?,?,0,?)',(bid,name,time.time(),int(parallel),time.time()))
    return bid


def snapshot(desk):
    with desk.lock:
        rows=desk.rows('SELECT b.*,COUNT(j.id) AS total,SUM(j.status="running") AS active,SUM(j.status="done") AS done FROM batches b JOIN jobs j ON j.batch_id=b.id AND j.remove_requested=0 GROUP BY b.id ORDER BY b.position,b.created,b.id')
        busy=set(desk.workers)|set(desk.processes)
        finishing={r['batch_id'] for r in desk.rows('SELECT DISTINCT j.batch_id FROM jobs j JOIN published p ON p.job=j.id WHERE p.complete=0')}
        for jid in busy:
            job=desk.job(jid)
            if job:finishing.add(job.get('batch_id',''))
        for row in rows:row['finished']=bool(row['total'] and row['done']==row['total'] and row['id'] not in finishing)
        return rows


def runnable(desk,rows):
    batches={b['id']:b for b in desk.rows('SELECT * FROM batches ORDER BY position,created,id')}
    pending={r['batch_id'] for r in desk.rows("SELECT batch_id FROM jobs WHERE remove_requested=0 AND queue_lane='base' AND status IN ('queued','running','retry','blocked')")}
    # An already-running sequential batch keeps its turn even if the list is reordered.
    running={desk.job(jid).get('batch_id','') for jid in desk.workers if desk.job(jid).get('queue_lane','base')=='base'}
    sequential=[bid for bid,b in batches.items() if not b['paused'] and not b['parallel'] and bid in pending]
    leader=next((bid for bid in sequential if bid in running),sequential[0] if sequential else None)
    result=[]
    for row in rows:
        bid=row.get('batch_id','');b=batches.get(bid)
        if row.get('queue_lane','base')=='base' and b and (b['paused'] or (not b['parallel'] and bid!=leader and row.get('profile_mode')!='stories')):continue
        result.append(row)
    # Share global slots fairly between eligible batches and individual work.
    # Parallel only changes eligibility; it never creates additional worker slots.
    result.sort(key=lambda r:(batches.get(r.get('batch_id'),{}).get('position',r['position']),r['position'],r['id']))
    counts={}
    for jid in desk.workers:
        bid=desk.job(jid).get('batch_id','');counts[bid]=counts.get(bid,0)+1
    ranked=[]
    for index,row in enumerate(result):
        bid=row.get('batch_id','');turn=counts.get(bid,0);counts[bid]=turn+1
        ranked.append((row.get('profile_mode')!='stories',turn,index,row))
    return [r[-1] for r in sorted(ranked,key=lambda r:r[:3])]


def action(desk,data):
    with desk.lock:
        bid=data.get('id');rows=desk.rows('SELECT * FROM batches WHERE id=?',(bid,))
        if not rows:raise ValueError('Batch no longer exists')
        op=data.get('action');b=rows[0]
        if op in ('pause','start','parallel','up','down') and any(r['id']==bid and r['finished'] for r in snapshot(desk)):
            raise ValueError('This batch is finished; its downloads remain in Finished history')
        if op=='rename':
            name=data.get('name','').strip()
            if not name or len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('Use a batch name of 1–80 characters')
            desk.db.execute('UPDATE batches SET name=? WHERE id=?',(name,bid))
        elif op=='parallel':
            value=data.get('value')
            if type(value) is not bool:raise ValueError('Choose whether this batch may run in parallel')
            desk.db.execute('UPDATE batches SET parallel=? WHERE id=?',(int(value),bid))
        elif op in ('up','down'):
            ordered=snapshot(desk);ids=[r['id'] for r in ordered if not r['finished']];
            if bid not in ids:raise ValueError('Batch has no queue entries')
            i=ids.index(bid);other=i+(-1 if op=='up' else 1)
            if 0<=other<len(ids):ids[i],ids[other]=ids[other],ids[i]
            for pos,key in enumerate(ids):desk.db.execute('UPDATE batches SET position=? WHERE id=?',(pos,key))
        elif op in ('pause','start','remove'):
            if op=='remove' and data.get('confirm') is not True:raise ValueError('Confirm deleting this batch; downloaded files stay')
            jobs=desk.rows('SELECT id,status FROM jobs WHERE batch_id=? AND remove_requested=0',(bid,))
            if op=='start' and any(j['id'] in desk.workers or j['id'] in desk.processes for j in jobs):raise ValueError('Batch workers are still stopping; start again shortly')
            if op!='remove':desk.db.execute('UPDATE batches SET paused=? WHERE id=?',(int(op=='pause'),bid))
            for j in jobs:
                if op=='remove':desk.job_action(j['id'],'remove')
                elif op=='pause' and j['status'] in ACTIVE:desk.job_action(j['id'],'pause')
                elif op=='start' and j['status']=='paused' and j['id'] not in desk.workers and j['id'] not in desk.processes:desk.job_action(j['id'],'resume')
        else:raise ValueError('Unknown batch action')
        desk.db.commit()
    return {'ok':True}


def details(desk,bid):
    with desk.lock:
        rows=desk.rows('SELECT * FROM batches WHERE id=?',(bid,))
        if not rows:raise ValueError('Batch no longer exists')
        # Return queue metadata, never cookie values, tokens or engine spec files.
        jobs=desk.rows("SELECT id,url,name,kind,folder,subdir,filename,status,created,updated,attempts,quality,container,playlist,subtitles,cookie_profile,browser_fallback,profile_mode,profile_username,items,progress,images_only,engine,detail,last_error,next_try,remote,remote_path FROM jobs WHERE batch_id=? AND remove_requested=0 ORDER BY position,id",(bid,))
        for job in jobs:
            job.update(desk.live_progress(job['id']))
            job['destination']=str(desk.root.joinpath(job['folder'],job['subdir'])) if not job['remote'] else job['remote']+':'+job['remote_path']
        return {**rows[0],'finished':any(b['id']==bid and b['finished'] for b in snapshot(desk)),'jobs':jobs}
