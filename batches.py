"""Small persisted batches. Existing jobs keep their empty batch_id."""
import secrets
import time

ACTIVE=('queued','running','retry','blocked')


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,name TEXT,position REAL,parallel INTEGER DEFAULT 0,paused INTEGER DEFAULT 0,created REAL)')


def create(desk,data):
    name=data.get('batch_name','')
    if not isinstance(name,str):raise ValueError('Batch name must be text')
    name=name.strip()
    if len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('Use a batch name of at most 80 characters')
    parallel=data.get('batch_parallel',False)
    if type(parallel) is not bool:raise ValueError('Parallel batch must be true or false')
    bid=secrets.token_hex(6)
    if not name:
        while True:
            name=secrets.choice(('Amber','Cedar','Coral','Maple','Ocean','Silver'))+' '+secrets.token_hex(3).upper()
            if not desk.rows('SELECT id FROM batches WHERE name=?',(name,)):break
    desk.db.execute('INSERT INTO batches VALUES(?,?,?,?,0,?)',(bid,name,time.time(),int(parallel),time.time()))
    return bid


def snapshot(desk):
    return desk.rows('SELECT b.*,COUNT(j.id) AS total,SUM(j.status="running") AS active,SUM(j.status="done") AS done FROM batches b JOIN jobs j ON j.batch_id=b.id AND j.remove_requested=0 GROUP BY b.id ORDER BY b.position,b.created,b.id')


def runnable(desk,rows):
    batches={b['id']:b for b in desk.rows('SELECT * FROM batches ORDER BY position,created,id')}
    pending={r['batch_id'] for r in desk.rows("SELECT batch_id FROM jobs WHERE remove_requested=0 AND status IN ('queued','running','retry','blocked')")}
    # An already-running sequential batch keeps its turn even if the list is reordered.
    running={desk.job(jid).get('batch_id','') for jid in desk.workers}
    sequential=[bid for bid,b in batches.items() if not b['paused'] and not b['parallel'] and bid in pending]
    leader=next((bid for bid in sequential if bid in running),sequential[0] if sequential else None)
    result=[]
    for row in rows:
        bid=row.get('batch_id','');b=batches.get(bid)
        if b and (b['paused'] or (not b['parallel'] and bid!=leader and row.get('profile_mode')!='stories')):continue
        result.append(row)
    return sorted(result,key=lambda r:(r.get('profile_mode')!='stories',batches.get(r.get('batch_id'),{}).get('position',r['position']),r['position'],r['id']))


def action(desk,data):
    with desk.lock:
        bid=data.get('id');rows=desk.rows('SELECT * FROM batches WHERE id=?',(bid,))
        if not rows:raise ValueError('Batch no longer exists')
        op=data.get('action');b=rows[0]
        if op=='rename':
            name=data.get('name','').strip()
            if not name or len(name)>80 or any(ord(c)<32 for c in name):raise ValueError('Use a batch name of 1–80 characters')
            desk.db.execute('UPDATE batches SET name=? WHERE id=?',(name,bid))
        elif op=='parallel':
            value=data.get('value')
            if type(value) is not bool:raise ValueError('Choose whether this batch may run in parallel')
            desk.db.execute('UPDATE batches SET parallel=? WHERE id=?',(int(value),bid))
        elif op in ('up','down'):
            ordered=snapshot(desk);ids=[r['id'] for r in ordered];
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
