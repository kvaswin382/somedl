"""Conservative shared Instagram pacing; never switch accounts to evade a block."""
import random
import time


def eligible(desk,job):
    if desk.get_setting('instagram_review_required',False):return False
    if time.time()<desk.get_setting('instagram_cooldown_until',0):return False
    return job.get('profile_mode')=='stories' or time.time()>=desk.get_setting('instagram_next_start',0)


def finish(desk):
    delay=random.randint(*sorted((desk.get_setting('instagram_gap_min',120),desk.get_setting('instagram_gap_max',300))))
    desk.set_setting('instagram_next_start',time.time()+delay)


def failure(desk,category,error):
    text=error.lower()
    if category=='auth' or any(k in text for k in ('challenge','checkpoint','login_required','suspicious','consent_required')):
        desk.set_setting('instagram_review_required',True);return 'Instagram needs account verification. All Instagram work is held; check the account before resuming in Settings.'
    if category=='rate_limit' or any(k in text for k in ('429','too many requests','please wait a few minutes','feedback_required')):
        desk.set_setting('instagram_cooldown_until',time.time()+desk.get_setting('instagram_cooldown_hours',6)*3600)
        return 'Instagram rate limit: all Instagram work is cooling down, including stories.'
    return None
