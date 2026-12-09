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


def unavailable(log):
    """The post itself is gone/private: another client will not change that."""
    text=log.lower()
    return any(word in text for word in ('http error 404','404 not found','page isn\'t available','post is unavailable','content is not available','is private','you must be following','does not exist','has been removed'))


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


def run(spec):
    code,log=execute(spec['args'])
    # Profile checkpoint and intentionally empty image-only feeds have their own
    # protocol. An archived, already-published collection can also finish empty.
    if code in (75,79):return code
    if any(word in log.lower() for word in ('http error 429','too many requests','checkpoint_required','challenge_required','consent_required','login_required','feedback_required','please wait a few minutes','suspicious','login required','loginrequired')):
        if code:return code
        raise ValueError('Instagram requires a cooldown or account verification; '+log[-1500:])
    if code==0 and (outputs(spec['dest']) or spec.get('published')):return 0
    reason='gallery-dl failed (exit '+str(code)+')' if code else 'gallery-dl returned success without producing media'
    if not spec.get('enabled',True):raise ValueError(reason+'; browser fallback is disabled')
    if code and unavailable(log):
        raise ValueError('Instagram reports this post is unavailable or private (404 not found); extra clients were not tried. '+log[-600:])
    if not spec.get('browser_ok',True):
        raise ValueError('No accessible media found: gallery-dl failed and today\'s browser-fallback budget is used up, so no further Instagram requests were made. Retry tomorrow night. '+log[-600:])
    print('ZEDPROFILE '+reason+'. Trying authenticated Instagram browser fallback.',flush=True)
    settings={**DEFAULTS,**spec.get('settings',{})};spec={**spec,'settings':settings}
    session=Session(Path(spec['state']),spec['url'],spec.get('cookie',''),settings['auto_cookies'])
    # Never move a queue lease into a browser-only helper: it must cover transfers
    # too, including ffmpeg, and be shared with other browser download workers.
    with browser_download_lease(Path(spec['state'])):
        print('ZEDENGINE browser',flush=True)
        try:
            from instagram_browser import discover
            try:items=discover(spec,session.jar)
            except Exception as browser_error:
                from instagram_browser import target
                if blocked(browser_error) or target(spec)['kind']!='post' or spec.get('images_only'):raise
                print('ZEDPROFILE Instagram browser could not resolve full media. Trying authenticated video extractor for this exact post.',flush=True)
                try:items=extractor_video(spec,session.jar)
                except Exception as extractor_error:
                    raise ValueError('Browser: '+diagnostic(browser_error)+'; video extractor: '+diagnostic(extractor_error)) from extractor_error
            client=http.opener(session.jar);dest=Path(spec['dest'])
            # Gallery may have succeeded on only part of a carousel. Keep its
            # outputs; publish from a separate verified batch only after ALL
            # selected browser items have downloaded successfully.
            stage=dest/'.instagram-browser'
            if stage.is_symlink():raise ValueError('Unsafe Instagram staging directory')
            stage.mkdir(mode=0o700,exist_ok=True)
            completed=[]
            for index,item in enumerate(items):
                if index:
                    delay=random.uniform(*sorted((settings.get('instagram_media_min',90),settings.get('instagram_media_max',180))))
                    print('ZEDPROFILE Instagram pacing: resting between media',flush=True);time.sleep(delay)
                print('ZEDPROFILE Instagram browser downloading '+item['key'],flush=True)
                candidate=http.inspect(client,item['url'],item.get('headers'),settings['http_timeout'])
                expected='video' if item['video'] else 'image'
                if candidate['kind']!=expected:raise ValueError('Instagram returned '+candidate['kind']+' instead of the requested '+expected)
                path=http.transfer(client,candidate,stage,item['key'],settings.get('media_kib',0),settings['http_timeout'],identity=item['key'])
                if item.get('audio_url'):
                    tracks=stage/'.tracks';tracks.mkdir(mode=0o700,exist_ok=True)
                    audio=http.inspect(client,item['audio_url'],item.get('headers'),settings['http_timeout'])
                    if audio['kind'] not in ('audio','video'):raise ValueError('Instagram audio track did not return media')
                    sound=http.transfer(client,audio,tracks,item['key']+'-audio',settings.get('media_kib',0),settings['http_timeout'],identity=item['key']+'-audio')
                    merged=tracks/(item['key']+'.mp4')
                    result=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y','-i',str(path),'-i',str(sound),
                        '-map','0:v:0','-map','1:a:0','-c','copy','-threads','1','-movflags','+faststart',str(merged)],capture_output=True,text=True,timeout=300)
                    if result.returncode:raise ValueError('Instagram video/audio merge failed: '+result.stderr[-1000:])
                    merged.replace(path);sound.unlink()
                if item['video']:finish_media(path,spec)
                completed.append(path)
                if item.get('owner'):print('ZEDOWNER '+item['owner'],flush=True)
                print('ZEDITEM '+item['key'],flush=True)
            if not completed:raise ValueError('Instagram browser produced no verified media')
            # Only job-private staging is replaced. Existing published SSD files
            # are never removed. Avoid mixing partial gallery results with the
            # complete browser collection (duplicates or lower renditions).
            for p in outputs(dest):p.unlink()
            for p in completed:p.replace(dest/p.name);http.output_register(dest,p.name)
            print('ZEDITEMTOTAL '+str(len(completed)),flush=True)
            if spec.get('cookie'):
                session.jar.save(spec['cookie'],ignore_discard=True,ignore_expires=False)
            return 0
        except Exception as exc:
            raise ValueError(reason+'; primary details: '+log[-2000:]+'; Instagram browser fallback: '+diagnostic(exc)) from exc
        finally:session.save()


if __name__=='__main__':
    try:raise SystemExit(run(json.loads(Path(sys.argv[1]).read_text())))
    except Exception as exc:print('ERROR '+diagnostic(exc),flush=True);raise SystemExit(1)
