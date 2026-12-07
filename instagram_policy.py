"""Conservative shared Instagram pacing; never switch accounts to evade a block."""
import random
import re
import time


def eligible(desk,job,platform="instagram"):
    prefix=platform+"_"
    if desk.get_setting(prefix+'review_required',False):return False
    if time.time()<desk.get_setting(prefix+'cooldown_until',0):return False
    return (job.get('profile_mode')=='stories' and job.get('queue_lane','base')=='base') or time.time()>=desk.get_setting(prefix+'next_start',0)


def finish(desk,platform="instagram"):
    prefix=platform+"_"
    delay=random.randint(*sorted((desk.get_setting(prefix+'gap_min',120),desk.get_setting(prefix+'gap_max',300))))
    desk.set_setting(prefix+'next_start',time.time()+delay)


def failure(desk,category,error,platform="instagram"):
    prefix=platform+"_";label=platform.title()
    text=error.lower()
    if category=='auth' or any(k in text for k in ('challenge_required','checkpoint_required','/challenge/','login_required','suspicious activity','consent_required')):
        desk.set_setting(prefix+'review_required',True);return label+' needs account verification. Work for this platform is held; check the account before resuming.'
    if category=='rate_limit' or any(k in text for k in ('429','too many requests','please wait a few minutes','feedback_required')):
        delay=desk.get_setting('threads_cooldown_minutes',15)*60 if platform=='threads' else desk.get_setting(prefix+'cooldown_hours',6)*3600
        waits=re.findall(r'retry-after:\s*(\d+)',text)
        if waits:delay=max(delay,max(int(n) for n in waits))
        desk.set_setting(prefix+'cooldown_until',time.time()+delay)
        if platform=='threads':desk.set_setting('threads_cooldown_policy',2)
        return label+' rate limit: all work for this platform is cooling down, including stories.'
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
