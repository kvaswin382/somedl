"""Conservative shared Instagram pacing; never switch accounts to evade a block."""
import random
import re
import time


def eligible(desk,job,platform="instagram"):
    prefix=platform+"_"
    if desk.get_setting(prefix+'review_required',False):return False
    if time.time()<desk.get_setting(prefix+'cooldown_until',0):return False
    return time.time()>=desk.get_setting(prefix+'next_start',0)


def finish(desk,platform="instagram"):
    prefix=platform+"_"
    delay=random.randint(*sorted((desk.get_setting(prefix+'gap_min',120),desk.get_setting(prefix+'gap_max',300))))
    desk.set_setting(prefix+'next_start',time.time()+delay)


def failure(desk,category,error,platform="instagram"):
    prefix=platform+"_";label=platform.title()
    text=error.lower()
    if category=='challenge' or explicit_challenge(text):
        already=bool(desk.get_setting(prefix+'review_required',False))
        desk.set_setting(prefix+'review_required',True)
        if not already and hasattr(desk,'critical_notices'):
            from notifications import format_verification_alert
            try:desk.critical_notices.put_nowait((format_verification_alert(label,error),None))
            except Exception:pass
        return label+' · account verification required.'
    if category=='rate_limit' or any(k in text for k in ('429','too many requests','please wait a few minutes','feedback_required')):
        delay=desk.get_setting(prefix+'cooldown_minutes',15)*60
        waits=re.findall(r'retry-after:\s*(\d+)',text)
        if waits:delay=max(delay,max(int(n) for n in waits))
        desk.set_setting(prefix+'cooldown_until',time.time()+delay)
        if platform=='threads':desk.set_setting('threads_cooldown_policy',2)
        return label+' · rate limited.'
    return None


def migrate_threads_cooldown(desk):
    """One-time correction for old unspecified six-hour delays, without moving jobs."""
    if desk.get_setting('threads_cooldown_policy',0)==2:return
    old=desk.get_setting('threads_cooldown_until',0)
    rows=desk.rows("SELECT id,last_error,next_try FROM jobs WHERE kind='threads'")
    explicit=any(any(int(n)>0 for n in re.findall(r'retry-after:\s*(\d+)',(r['last_error'] or '').lower())) for r in rows if r['next_try']>=old and old>time.time())
    if not explicit and old>time.time():
        corrected=min(old,time.time()+desk.get_setting('threads_cooldown_minutes',15)*60)
        desk.set_setting('threads_cooldown_until',corrected)
        for row in rows:
            if row['next_try']>=old:
                desk.write("UPDATE jobs SET next_try=? WHERE id=? AND status='retry'",(corrected,row['id']))
    desk.set_setting('threads_cooldown_policy',2)


def reconcile_instagram_cooldown(desk, migration=False):
    """Shorten app-generated waits; preserve explicit server Retry-After delays."""
    if migration and desk.get_setting('instagram_cooldown_policy',0)==3:return
    with desk.lock:
        current=time.time()
        limit=current+desk.get_setting('instagram_cooldown_minutes',15)*60
        old=desk.get_setting('instagram_cooldown_until',0)
        rows=desk.rows("SELECT id,last_error,next_try FROM jobs WHERE queue_lane='instagram' AND status IN ('retry','error')")
        def explicit(row):
            return any(int(n)>0 for n in re.findall(r'retry-after:\s*(\d+)',(row['last_error'] or '').lower()))
        server_wait=any(explicit(r) and r['next_try']>=old for r in rows) if old>current else False
        corrected=old if server_wait else min(old,limit)
        desk.set_setting('instagram_cooldown_until',corrected)
        for row in rows:
            if row['next_try']>limit and not explicit(row):
                desk.write("UPDATE jobs SET next_try=? WHERE id=? AND status='retry'",(max(limit,corrected),row['id']))
        if migration:
            desk.write("DELETE FROM settings WHERE key='instagram_cooldown_hours'")
            desk.set_setting('instagram_cooldown_policy',3)


def explicit_challenge(error):
    return any(k in error.lower() for k in ('challenge_required','checkpoint_required','/challenge/','/checkpoint/','suspicious activity','consent_required','/accounts/suspended'))


def session_replaced(desk,platform):
    if platform in ('instagram','threads'):
        desk.set_setting(platform+'_review_required',False)
        # Keep pacing and server rate-limit waits. Failed jobs remain retryable.


def migrate_auth_review(desk):
    """Clear legacy login-error holds only when the last failure proves their cause."""
    if desk.get_setting('social_auth_review_policy',0)==1:return
    for platform in ('instagram','threads'):
        rows=desk.rows("SELECT last_error,error_kind FROM jobs WHERE kind=? AND error_kind!='' ORDER BY updated DESC LIMIT 1",(platform,))
        if rows and rows[0]['error_kind']=='auth' and not explicit_challenge(rows[0]['last_error'] or ''):
            desk.set_setting(platform+'_review_required',False)
    desk.set_setting('social_auth_review_policy',1)
