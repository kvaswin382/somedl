"""Conservative shared Instagram pacing; never switch accounts to evade a block."""
import random
import re
import time


def eligible(desk,job,platform="instagram"):
    prefix=platform+"_"
    if desk.get_setting(prefix+'review_required',False):return False
    if time.time()<desk.get_setting(prefix+'cooldown_until',0):return False
    return job.get('profile_mode')=='stories' or time.time()>=desk.get_setting(prefix+'next_start',0)


def finish(desk,platform="instagram"):
    prefix=platform+"_"
    delay=random.randint(*sorted((desk.get_setting(prefix+'gap_min',120),desk.get_setting(prefix+'gap_max',300))))
    desk.set_setting(prefix+'next_start',time.time()+delay)


def failure(desk,category,error,platform="instagram"):
    prefix=platform+"_";label=platform.title()
    text=error.lower()
    if category=='auth' or any(k in text for k in ('challenge','checkpoint','login_required','suspicious','consent_required')):
        desk.set_setting(prefix+'review_required',True);return label+' needs account verification. Work for this platform is held; check the account before resuming.'
    if category=='rate_limit' or any(k in text for k in ('429','too many requests','please wait a few minutes','feedback_required')):
        delay=desk.get_setting(prefix+'cooldown_hours',6)*3600
        waits=re.findall(r'retry-after:\s*(\d+)',text)
        if waits:delay=max(delay,max(int(n) for n in waits))
        desk.set_setting(prefix+'cooldown_until',time.time()+delay)
        return label+' rate limit: all work for this platform is cooling down, including stories.'
    return None
