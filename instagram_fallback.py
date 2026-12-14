"""Keep gallery-dl first; use the authenticated browser on failed/empty output."""
import json
import sys
import os
import random
import time
import subprocess
import tempfile
from pathlib import Path
import download_http as http
from download_engine import execute, diagnostic, finish_media
from engine_settings import DEFAULTS
from publishing import MEDIA
from web_session import Session, browser_download_lease


def outputs(dest):
    return [p for p in Path(dest).iterdir() if p.is_file() and not p.is_symlink() and not p.name.startswith('.') and p.suffix.lower() in MEDIA and p.stat().st_size]


def blocked(error):
    text=str(error).lower()
    return any(word in text for word in ('429','too many requests','checkpoint','challenge','consent_required','login_required','feedback_required','suspicious','verification','requires login','cooldown'))


def extractor_video(spec,jar):
    """One alternative authenticated extraction for an exact single video post.
    No profile traversal, account rotation, thumbnails or external proxy services.
    """
    from instagram_browser import target, best
    from yt_dlp import YoutubeDL
    scope=target(spec)
    if scope['kind']!='post' or spec.get('images_only'):raise ValueError('Video extractor fallback only accepts exact video posts')
    fd,name=tempfile.mkstemp(prefix='.instagram-video-',suffix='.cookies',dir=spec['dest']);os.close(fd);cookie=Path(name)
    try:
        jar.save(str(cookie),ignore_discard=True,ignore_expires=False)
        options={'cookiefile':str(cookie),'cachedir':False,'noplaylist':True,'skip_download':True,
                 'retries':0,'extractor_retries':0,'socket_timeout':spec['settings']['http_timeout'],
                 'quiet':True,'no_warnings':False}
        with YoutubeDL(options) as ydl:
            info=ydl.extract_info(scope['url'],download=False,process=False)
        if not isinstance(info,dict) or str(info.get('id'))!=scope['code'] or info.get('_type') in ('playlist','multi_video','url','url_transparent'):
            raise ValueError('Video extractor did not return this exact single post; refusing partial or unrelated media')
        formats=[f for f in info.get('formats',[]) if isinstance(f,dict) and str(f.get('url','')).startswith('https://') and not f.get('fragments') and f.get('protocol','https') in ('http','https')]
        videos=[f for f in formats if f.get('vcodec')!='none' and (f.get('height') or f.get('width'))]
        selected=best([{**f,'bandwidth':(f.get('tbr') or f.get('vbr') or 0)*1000} for f in videos],spec.get('quality','best'))
        if not selected:raise ValueError('Video extractor did not expose a complete progressive video')
        item={'key':scope['code']+'_01','url':selected['url'],'video':True,'owner':info.get('channel') or '',
              'headers':{**info.get('http_headers',{}),**selected.get('http_headers',{})}}
        if selected.get('acodec')=='none':
            audio=max((f for f in formats if f.get('vcodec')=='none' and f.get('acodec')!='none'),key=lambda f:f.get('abr') or f.get('tbr') or 0,default=None)
            if not audio:raise ValueError('Video extractor exposed video-only media without an audio track')
            item['audio_url']=audio['url']
        return [item]
    finally:cookie.unlink(missing_ok=True)


def _rapidapi_ready(spec, settings):
    import instagram_rapidapi as rapidapi
    mode = settings.get('instagram_rapidapi_mode', 'off')
    return mode, bool(rapidapi.eligible(spec) and rapidapi.parse_keys(settings.get('instagram_rapidapi_keys', '')))


def _try_rapidapi(spec, reason):
    import instagram_rapidapi as rapidapi
    spec.setdefault('_rapidapi_state',{})['attempted']=True
    print('ZEDPROFILE ' + reason + '. Trying Instagram RapidAPI fallback.', flush=True)
    return rapidapi.download(spec)


def _run(spec):
    settings = {**DEFAULTS, **spec.get('settings', {})}
    spec = {**spec, 'settings': settings}
    rapidapi_mode, rapidapi_ok = _rapidapi_ready(spec, settings)
    code, log = execute(spec['args'])
    # Profile checkpoint and intentionally empty image-only feeds have their own
    # protocol. An archived, already-published collection can also finish empty.
    if code in (75, 79):
        return code

    ig_blocked = any(
        word in log.lower()
        for word in (
            'http error 429', 'too many requests', 'checkpoint_required', 'challenge_required',
            'consent_required', 'login_required', 'feedback_required', 'please wait a few minutes',
            'suspicious', 'login required', 'loginrequired',
        )
    )
    if ig_blocked:
        if rapidapi_mode == 'fallback' and rapidapi_ok:
            try:
                return _try_rapidapi(spec, 'gallery-dl hit an Instagram block/rate limit')
            except Exception as rapid_exc:
                raise ValueError('Instagram requires a cooldown or account verification; ' + log[-1500:] + '; RapidAPI fallback: ' + diagnostic(rapid_exc)) from rapid_exc
        if code:
            return code
        raise ValueError('Instagram requires a cooldown or account verification; ' + log[-1500:])

    if code == 0 and (outputs(spec['dest']) or spec.get('published')):
        return 0

    reason = 'gallery-dl failed (exit ' + str(code) + ')' if code else 'gallery-dl returned success without producing media'
    if not spec.get('enabled', True):
        if rapidapi_mode == 'fallback' and rapidapi_ok:
            try:
                return _try_rapidapi(spec, reason + '; browser fallback is disabled')
            except Exception as rapid_exc:
                raise ValueError(reason + '; browser fallback is disabled; RapidAPI fallback: ' + diagnostic(rapid_exc)) from rapid_exc
        raise ValueError(reason + '; browser fallback is disabled')

    print('ZEDPROFILE ' + reason + '. Trying authenticated Instagram browser fallback.', flush=True)
    session = Session(Path(spec['state']), spec['url'], spec.get('cookie', ''), settings['auto_cookies'])
    browser_failure = None
    # Never move a queue lease into a browser-only helper: it must cover transfers
    # too, including ffmpeg, and be shared with other browser download workers.
    with browser_download_lease(Path(spec['state'])):
        print('ZEDENGINE browser', flush=True)
        try:
            from instagram_browser import discover
            try:
                items = discover(spec, session.jar)
            except Exception as browser_error:
                from instagram_browser import target
                if blocked(browser_error) or target(spec)['kind'] != 'post' or spec.get('images_only'):
                    raise
                print('ZEDPROFILE Instagram browser could not resolve full media. Trying authenticated video extractor for this exact post.', flush=True)
                try:
                    items = extractor_video(spec, session.jar)
                except Exception as extractor_error:
                    raise ValueError('Browser: ' + diagnostic(browser_error) + '; video extractor: ' + diagnostic(extractor_error)) from extractor_error
            client = http.opener(session.jar)
            dest = Path(spec['dest'])
            stage = dest / '.instagram-browser'
            if stage.is_symlink():
                raise ValueError('Unsafe Instagram staging directory')
            stage.mkdir(mode=0o700, exist_ok=True)
            completed = []
            for index, item in enumerate(items):
                if index:
                    delay = random.uniform(*sorted((settings.get('instagram_media_min', 90), settings.get('instagram_media_max', 180))))
                    print('ZEDPROFILE Instagram pacing: resting between media', flush=True)
                    time.sleep(delay)
                print('ZEDPROFILE Instagram browser downloading ' + item['key'], flush=True)
                candidate = http.inspect(client, item['url'], item.get('headers'), settings['http_timeout'])
                expected = 'video' if item['video'] else 'image'
                if candidate['kind'] != expected:
                    raise ValueError('Instagram returned ' + candidate['kind'] + ' instead of the requested ' + expected)
                path = http.transfer(client, candidate, stage, item['key'], settings.get('media_kib', 0), settings['http_timeout'], identity=item['key'])
                if item.get('audio_url'):
                    tracks = stage / '.tracks'
                    tracks.mkdir(mode=0o700, exist_ok=True)
                    audio = http.inspect(client, item['audio_url'], item.get('headers'), settings['http_timeout'])
                    if audio['kind'] not in ('audio', 'video'):
                        raise ValueError('Instagram audio track did not return media')
                    sound = http.transfer(client, audio, tracks, item['key'] + '-audio', settings.get('media_kib', 0), settings['http_timeout'], identity=item['key'] + '-audio')
                    merged = tracks / (item['key'] + '.mp4')
                    result = subprocess.run(
                        ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(path), '-i', str(sound),
                         '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy', '-threads', '1', '-movflags', '+faststart', str(merged)],
                        capture_output=True, text=True, timeout=300,
                    )
                    if result.returncode:
                        raise ValueError('Instagram video/audio merge failed: ' + result.stderr[-1000:])
                    merged.replace(path)
                    sound.unlink()
                if item['video']:
                    finish_media(path, spec)
                completed.append(path)
                if item.get('owner'):
                    print('ZEDOWNER ' + item['owner'], flush=True)
                print('ZEDITEM ' + item['key'], flush=True)
            if not completed:
                raise ValueError('Instagram browser produced no verified media')
            for p in outputs(dest):
                p.unlink()
            for p in completed:
                p.replace(dest / p.name)
                http.output_register(dest, p.name)
            print('ZEDITEMTOTAL ' + str(len(completed)), flush=True)
            if spec.get('cookie'):
                session.jar.save(spec['cookie'], ignore_discard=True, ignore_expires=False)
            return 0
        except Exception as exc:
            browser_failure = exc
        finally:
            session.save()

    # Final-stage fallback: runs outside browser_download_lease so it does not hold the browser lock.
    if rapidapi_mode == 'fallback' and rapidapi_ok:
        try:
            return _try_rapidapi(spec, 'Instagram browser fallback failed')
        except Exception as rapid_exc:
            raise ValueError(
                reason + '; primary details: ' + log[-2000:]
                + '; Instagram browser fallback: ' + diagnostic(browser_failure)
                + '; RapidAPI fallback: ' + diagnostic(rapid_exc)
            ) from rapid_exc

    raise ValueError(reason + '; primary details: ' + log[-2000:] + '; Instagram browser fallback: ' + diagnostic(browser_failure)) from browser_failure


def run(spec):
    state={};spec={**spec,'_rapidapi_state':state}
    settings={**DEFAULTS,**spec.get('settings',{})}
    mode,ready=_rapidapi_ready(spec,settings)
    if mode!='fallback':print('ZEDPROFILE RapidAPI fallback disabled in settings.',flush=True)
    elif not ready:print('ZEDPROFILE RapidAPI unavailable: requires saved keys and a direct post/reel URL; profile, story and highlight jobs are not supported by this provider.',flush=True)
    try:return _run(spec)
    except Exception as exc:
        if mode=='fallback' and ready and not state.get('attempted'):
            try:return _try_rapidapi(spec,'Instagram extraction setup failed: '+diagnostic(exc))
            except Exception as api_error:raise ValueError('Instagram extraction: '+diagnostic(exc)+'; RapidAPI fallback: '+diagnostic(api_error)) from api_error
        raise


if __name__=='__main__':
    try:raise SystemExit(run(json.loads(Path(sys.argv[1]).read_text())))
    except Exception as exc:print('ERROR '+diagnostic(exc),flush=True);raise SystemExit(1)
