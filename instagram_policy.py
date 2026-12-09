"""Conservative shared Instagram pacing; never switch accounts to evade a block.

Instagram "night mode" (on by default) makes the queue behave like one small
overnight batch instead of a 24/7 crawler. It only ever REDUCES traffic:

* work starts only inside a nightly window (default 23:00-06:30, app timezone);
* a rolling 24-hour cap on job starts, retries included (default 250, max 300);
* the gap between jobs is spread over the rest of the window and randomised;
* a hard rate-limit / verification signal halts the queue for hours-to-days
  (6 h -> 24 h -> 48 h -> 72 h while signals keep recurring) instead of
  resuming after a short cooldown;
* several consecutive failures halt the queue for 3 h (a degraded session
  must not be hammered);
* the heavy browser fallback has its own small daily budget.

Nothing here rotates accounts, proxies, user agents or fingerprints.
"""
import datetime
import random
import re
import time

HALT_LADDER_HOURS=(6,24,48,72)
HARD_CAP=300
_verdicts={}


def _cfg(desk,key):
    from engine_settings import DEFAULTS
    return desk.get_setting(key,DEFAULTS[key])


def reset_cache():
    _verdicts.clear()


def _minutes(text,fallback):
    match=re.fullmatch(r'(\d{1,2}):(\d{2})',str(text).strip())
    if not match or int(match[1])>23 or int(match[2])>59:return fallback
    return int(match[1])*60+int(match[2])


def window(desk,at=None):
    """Return (is_open, seconds_left_if_open, opening_epoch).

    opening_epoch is the start of the current window when open, otherwise the
    start of the next one. Overnight windows (start > end) are supported.
    """
    from app_time import zone
    now=datetime.datetime.fromtimestamp(time.time() if at is None else at,zone(desk))
    start=_minutes(_cfg(desk,'instagram_window_start'),23*60)
    end=_minutes(_cfg(desk,'instagram_window_end'),6*60+30)
    if start==end:return True,86400.0,now.timestamp()
    day=now.replace(hour=0,minute=0,second=0,microsecond=0)
    one=datetime.timedelta(days=1)
    at_=lambda base,minutes:base+datetime.timedelta(minutes=minutes)
    minute=now.hour*60+now.minute
    if start<end:
        opens,closes=at_(day,start),at_(day,end)
        if minute>=end:opens,closes=opens+one,closes+one
    elif minute>=start:opens,closes=at_(day,start),at_(day+one,end)
    elif minute<end:opens,closes=at_(day-one,start),at_(day,end)
    else:opens,closes=at_(day,start),at_(day+one,end)
    if opens<=now<closes:return True,(closes-now).total_seconds(),opens.timestamp()
    return False,0.0,opens.timestamp()


def _recent(desk,key):
    cutoff=time.time()-86400
    return [t for t in desk.get_setting(key,[]) if isinstance(t,(int,float)) and t>cutoff]


def daily_cap(desk):
    return max(1,min(HARD_CAP,int(_cfg(desk,'instagram_daily_cap'))))


def mark_start(desk,platform="instagram"):
    """Record one job start (retries included) against the rolling 24 h budget."""
    if platform!='instagram':return
    with desk.lock:
        desk.set_setting('instagram_starts',(_recent(desk,'instagram_starts')+[time.time()])[-1000:])
        desk.set_setting('instagram_job_started',time.time())
    reset_cache()


def browser_allowed(desk):
    """The headless-browser fallback is the most conspicuous client; ration it."""
    return len(_recent(desk,'instagram_browser_uses'))<int(_cfg(desk,'instagram_browser_daily_cap'))


def note_browser(desk):
    with desk.lock:
        desk.set_setting('instagram_browser_uses',(_recent(desk,'instagram_browser_uses')+[time.time()])[-200:])


def retry_limit(desk):
    """Automatic retries for one Instagram post. Every retry is another request."""
    return max(0,min(int(desk.get_setting('retry_count',3)),int(_cfg(desk,'instagram_max_attempts'))-1))


def _halt(desk,hours=None):
    """Escalating stop. Repeated hard signals within a week climb the ladder."""
    now=time.time()
    with desk.lock:
        if hours is None:
            level=desk.get_setting('instagram_halt_level',0)
            if now-desk.get_setting('instagram_last_hard',0)>7*86400:level=0
            hours=HALT_LADDER_HOURS[min(level,len(HALT_LADDER_HOURS)-1)]
            desk.set_setting('instagram_halt_level',level+1)
            desk.set_setting('instagram_last_hard',now)
        desk.set_setting('instagram_halt_until',max(desk.get_setting('instagram_halt_until',0),now+hours*3600))
    reset_cache()


def _night_allows(desk):
    if not _cfg(desk,'instagram_night_mode'):return True
    now=time.time()
    if now<desk.get_setting('instagram_halt_until',0):return False
    is_open,_,opens=window(desk)
    if not is_open:
        # Show the countdown in the queue UI, and make the first start of each
        # window land at an unpredictable 1-25 minutes after it opens.
        if desk.get_setting('instagram_next_start',0)<opens:
            desk.set_setting('instagram_next_start',opens+random.randint(60,1500))
        return False
    return len(_recent(desk,'instagram_starts'))<daily_cap(desk)


def eligible(desk,job,platform="instagram"):
    prefix=platform+"_"
    if desk.get_setting(prefix+'review_required',False):return False
    if time.time()<desk.get_setting(prefix+'cooldown_until',0):return False
    if platform=='instagram':
        # media_tick asks once per queued row every second; answer from a short cache.
        cached=_verdicts.get(platform);now=time.time()
        if cached and cached[0] is desk and 0<=now-cached[1]<0.5:allowed=cached[2]
        else:
            allowed=_night_allows(desk);_verdicts[platform]=(desk,now,allowed)
        if not allowed:return False
    return time.time()>=desk.get_setting(prefix+'next_start',0)


def next_gap(desk):
    """Seconds to rest after an Instagram job.

    Night mode spreads what is left of the window across the jobs still allowed
    today, then randomises +-45 % with an occasional longer pause, so 250 posts
    take the whole night rather than a burst. Never below the configured floor.
    """
    if not _cfg(desk,'instagram_night_mode'):
        return random.randint(*sorted((desk.get_setting('instagram_gap_min',120),desk.get_setting('instagram_gap_max',300))))
    floor=int(_cfg(desk,'instagram_night_gap_min'))
    waiting=desk.rows("SELECT count(*) n FROM jobs WHERE queue_lane='instagram' AND remove_requested=0 AND status IN ('queued','retry','blocked')")[0]['n']
    budget=max(1,min(waiting,daily_cap(desk)-len(_recent(desk,'instagram_starts'))))
    is_open,left,_=window(desk)
    spare=0.9*left/budget-float(desk.get_setting('instagram_job_seconds',30))   # cycle = job + gap
    target=min(600.0,max(float(floor),spare)) if is_open else floor*2.0
    # The floor itself jitters (floor..1.5x floor) so a tight schedule never degenerates into identical gaps.
    gap=max(floor*random.uniform(1.0,1.5),target*random.uniform(0.55,1.45))
    if random.random()<0.08:gap+=random.uniform(120,420)
    return int(min(gap,1800))


def finish(desk,platform="instagram",jid=None):
    prefix=platform+"_"
    if platform=='instagram':
        started=desk.get_setting('instagram_job_started',0)
        if started:
            took=min(900.0,max(0.0,time.time()-started))
            old=desk.get_setting('instagram_job_seconds',took)
            desk.set_setting('instagram_job_seconds',0.7*old+0.3*took)   # moving average of real job runtime
            desk.set_setting('instagram_job_started',0)
    delay=next_gap(desk) if platform=='instagram' else random.randint(*sorted((desk.get_setting(prefix+'gap_min',120),desk.get_setting(prefix+'gap_max',300))))
    desk.set_setting(prefix+'next_start',time.time()+delay)
    if platform=='instagram' and jid:
        saved=desk.rows('SELECT status FROM jobs WHERE id=?',(jid,))
        if saved and saved[0]['status']=='done':desk.set_setting('instagram_fail_streak',0)
    reset_cache()


def failure(desk,category,error,platform="instagram"):
    prefix=platform+"_";label=platform.title()
    text=error.lower()
    if category=='auth' or any(k in text for k in ('challenge_required','checkpoint_required','/challenge/','login_required','suspicious activity','consent_required')):
        desk.set_setting(prefix+'review_required',True)
        if platform=='instagram':_halt(desk)
        return label+' · account verification required.'
    if category=='rate_limit' or any(k in text for k in ('429','too many requests','please wait a few minutes','feedback_required')):
        delay=desk.get_setting(prefix+'cooldown_minutes',15)*60
        waits=re.findall(r'retry-after:\s*(\d+)',text)
        if waits:delay=max(delay,max(int(n) for n in waits))
        desk.set_setting(prefix+'cooldown_until',time.time()+delay)
        if platform=='threads':desk.set_setting('threads_cooldown_policy',2)
        if platform=='instagram':_halt(desk)
        return label+' · rate limited.'
    if platform=='instagram' and category!='unsupported':
        # Unavailable/private/deleted posts say nothing about account health; anything else does.
        streak=desk.get_setting('instagram_fail_streak',0)+1
        if streak>=int(_cfg(desk,'instagram_streak_limit')):streak=0;_halt(desk,3)
        desk.set_setting('instagram_fail_streak',streak)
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
