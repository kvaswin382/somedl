"""Download adapters. No web framework; download engines run in separate processes."""
import html
import http.cookiejar
import ipaddress
import json
import os
import re
import socket
import sys
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
import platforms
import profiles


def normalize_url(url):
    if not isinstance(url,str):raise ValueError('Invalid URL')
    p=urllib.parse.urlsplit(url)
    # Mobile HQPorner links use the same video paths as its desktop site.
    if p.hostname and p.hostname.lower() in ('m.hqporner.com','www.hqporner.com'):
        if p.username or p.password or p.port not in (None,80,443):return url
        p=p._replace(netloc='hqporner.com')
    return urllib.parse.urlunsplit(p._replace(fragment=''))


def url_key(url):
    p=urllib.parse.urlsplit(normalize_url(url));host=(p.hostname or '').lower()
    if host.startswith('www.'):host=host[4:]
    query=urllib.parse.parse_qsl(p.query,keep_blank_values=True)
    query=[(k,v) for k,v in query if not k.lower().startswith('utm_') and k.lower() not in ('fbclid','igsh','igshid','si')]
    if host in ('youtu.be','youtube.com','m.youtube.com'):
        vid=p.path.strip('/').split('/')[0] if host=='youtu.be' else dict(query).get('v')
        if not vid and p.path.startswith(('/shorts/','/live/','/embed/')):vid=p.path.split('/')[2]
        if vid:return 'youtube:'+vid+(':list='+dict(query)['list'] if 'list' in dict(query) else '')
    return host+(':'+str(p.port) if p.port not in (None,80,443) else '')+p.path.rstrip('/')+'?'+urllib.parse.urlencode(sorted(query))


def validate_url(url, dns=True):
    if not isinstance(url, str) or len(url) > 8000:
        raise ValueError('Invalid or overly long URL')
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ('https', 'http') or not p.hostname or p.username or p.password:
        raise ValueError('Use an http(s) link without embedded login credentials')
    if p.port not in (None, 80, 443):
        raise ValueError('Only standard web ports are supported')
    if p.hostname.lower() in ('localhost', 'localhost.localdomain'):
        raise ValueError('Local network download URLs are not allowed')
    try:
        addresses = [ipaddress.ip_address(p.hostname)]
    except ValueError:
        if not dns:
            return url
        for attempt in range(3):
            try:
                addresses=[ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(p.hostname,p.port or 443,type=socket.SOCK_STREAM)]
                break
            except socket.gaierror as exc:
                if exc.errno==socket.EAI_AGAIN and attempt<2:time.sleep(0.3*(attempt+1));continue
                raise ValueError(f'DNS lookup failed for {p.hostname} on this server ({exc.errno}). Other sites may still work. Check this domain with getent ahosts and resolvectl query on the host; extraction has not started.') from exc
    if any(not a.is_global for a in addresses):
        raise ValueError('Local and reserved network destinations are not allowed')
    return url


def engine_for(url):
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    if host == 'instagram.com' or host.endswith('.instagram.com'):
        return 'instagram'
    if host in ('threads.net', 'threads.com') or host.endswith(('.threads.net', '.threads.com')):
        return 'threads'
    return 'video'


def video_format(quality='best', mp4=False):
    if quality == 'audio':
        return 'ba/b'
    ceiling = f'[height<={quality}]' if quality in ('4320', '2160', '1080', '720', '480') else ''
    return f'bv*{ceiling}+ba/b{ceiling}'


def instagram_ytdlp(quality='best',settings=None):
    """DASH selection shared by posts, profiles, stories and highlights."""
    settings=settings or {}
    return {'module':'yt_dlp','forward-cookies':True,'options':{
        'format':video_format(quality), 'format_sort':['res','fps','br','size'],
        'format_sort_force':True,'noplaylist':True,'concurrent_fragment_downloads':1,
        'ratelimit':int(settings.get('media_kib',0))*1024 or None,
        'postprocessor_args':{'ffmpeg':['-threads','1']}}}


def build_command(job, dest, cookie, settings, state):
    """Use argument arrays only. Every job owns one resumable destination directory."""
    url, kind = job['url'], job['kind']
    key = platforms.platform_for(url)
    prefs = platforms.preferences(settings.get('platforms'))[key]
    if job.get('profile_mode') and key=='facebook':
        return profiles.facebook_command(job,dest,cookie,settings,state)
    if kind == 'threads':
        return [sys.executable, str(Path(__file__).resolve()), '--threads', url, str(dest), str(cookie or '')]
    if kind == 'instagram':
        config = {
            'extractor': {
                'base-directory': str(dest), 'directory': [],
                'path-restrict': 'windows', 'path-replace': '_',
                'retries': 3, 'timeout': 30, 'cookies-update': True,
                'instagram': {'videos': 'dash', 'previews': False, 'max-posts': 1,
                              'filename': '{post_shortcode}_{num:>02}.{extension}',
                              'warn-images': prefs['warn_images'], 'wd': False, 'sleep-request': prefs['sleep_request']},
            },
            'downloader': {'http': {'rate': str(settings['media_kib']) + 'k' if settings['media_kib'] else None},
                           'ytdl': instagram_ytdlp(job.get('quality','best'),settings)},
            'cache': {'file': str(dest / '.gallery-cache.sqlite3')},
            'output': {'progress': False},
        }
        lo, hi = sorted((settings.get('instagram_media_min', 90), settings.get('instagram_media_max', 180)))
        ig = config['extractor']['instagram']
        ig.update({'sleep-request': '10-25', 'sleep-download': f'{lo}-{hi}', 'retries': 1, 'sleep-retries': '60-120'})
        if job.get('profile_mode'):
            minimum = max(10, prefs['sleep_request'])
            ig.update({
                'max-posts': None,
                'include': {'posts': ['photos'], 'reels': ['reels'], 'everything': ['posts', 'reels'], 'avatar': ['avatar']}[job['profile_mode']],
                'sleep-request': f'{minimum}-{minimum + 15}',
                'sleep-429': 60,
                'timeout': 45,
                'videos': False if job.get('images_only') or job['profile_mode'] == 'avatar' else 'dash',
            })
            config['extractor']['archive'] = str(dest / '.profile-downloads-v2.sqlite3')
            config['extractor']['archive-event'] = ['file']
            config['extractor']['archive-pragma'] = ['journal_mode=WAL']
            config['extractor']['postprocessors'] = [{'name': 'metadata', 'mode': 'json'}]
            if cookie:
                ig['cookies'] = str(cookie)
            path = state / ('profile-' + job['id'] + '.json')
            path.write_text(json.dumps({
                'url': url, 'dest': str(dest), 'mode': job['profile_mode'],
                'images_only': bool(job.get('images_only')), 'config': config,
            }))
            path.chmod(0o600)
            return [sys.executable, str(Path(__file__).with_name('instagram_profile.py')), str(path)]
        # A single post/reel is intentional; it prevents an accidental whole-account crawl.
        if not re.search(r'/(p|reel|reels|tv)/[^/]+', urllib.parse.urlsplit(url).path):
            raise ValueError('For Instagram, paste a single post, carousel or reel link')
        config_path = state / ('gallery-' + job['id'] + '.json')
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o600)
        args = [sys.executable, str(Path(__file__).with_name('gallery_meter.py')), '--config-ignore', '--config', str(config_path),
                '--directory', str(dest), '--write-metadata']
        if cookie:
            args += ['--cookies', str(cookie)]
        return args + ['--', url]
    quality = job['quality']
    mp4 = job.get('container')=='mp4' and quality!='audio'
    fmt = video_format(quality,mp4)
    args = [sys.executable, '-m', 'yt_dlp', '--ignore-config', '--no-cache-dir',
            '--newline', '--progress', '--no-colors', '--windows-filenames', '--trim-filenames', '160',
            '--embed-thumbnail', '--convert-thumbnails', 'jpg',
            '--continue', '--write-info-json', '--no-overwrites', '--retries', '3', '--fragment-retries', '3',
            '--socket-timeout', str(settings.get('http_timeout',30)), '--concurrent-fragments', '1', '--format-sort-force', '--format-sort', 'res,fps,vcodec:h264,vbr,abr',
            '--progress-delta', '1', '--progress-template',
            'download:ZEDPROG %(progress)j', '--print', 'before_dl:ZEDTITLE %(title)s',
            '--no-simulate', '-f', fmt, '-P', str(dest), '-P', f'temp:{dest}',
            '-o', '%(title).120B [%(id)s].%(ext)s',
            '--postprocessor-args', 'ffmpeg:-threads 1',
            '--downloader', 'm3u8:ffmpeg', '--no-hls-use-mpegts' if key == 'youtube' else '--hls-use-mpegts',
            '--downloader-args', 'ffmpeg_i:-live_start_index 0',
            '--yes-playlist' if job['playlist'] else '--no-playlist',
            '--playlist-end', str(prefs.get('playlist_limit',settings['playlist_limit']))]
    if mp4:
        args += ['--merge-output-format','mp4','--remux-video','mp4']
    if key == 'youtube':
        # Preserve FFmpeg's command and stderr when a postprocessor fails.
        args += ['--verbose']
    if key == 'x':
        args += ['--extractor-args', 'twitter:api='+prefs['api']]
    if quality == 'audio':
        args += ['-x', '--audio-format', 'best']
    if job.get('subtitles'):
        args += ['--write-subs', '--write-auto-subs', '--sub-langs', 'en.*,ml.*', '--sub-format', 'srt/vtt/best']
    if settings['media_kib']:
        args += ['--limit-rate', str(settings['media_kib']) + 'K']
    if cookie:
        args += ['--cookies', str(cookie)]
    from ytdlp_plugins import arguments
    args += arguments(state, job['url'], dest)
    args += ['--',url]
    return args


class JSONScripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.inside = False
        self.current = []
        self.documents = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('type') in ('application/json', 'application/ld+json'):
            self.inside = True
            self.current = []

    def handle_data(self, data):
        if self.inside:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.inside:
            try:
                raw = ''.join(self.current).lstrip()
                if raw.startswith('for (;;);'):
                    raw = raw[9:].lstrip()
                self.documents.append(json.loads(raw))
            except (ValueError, RecursionError):
                pass
            self.inside = False


def _dash_variants(manifest_xml):
    """Extract video and audio Representation URLs from an inline Meta DASH MPD."""
    import xml.etree.ElementTree as ET
    if not isinstance(manifest_xml, str) or '<' not in manifest_xml:
        return [], ''
    try:
        root = ET.fromstring(manifest_xml.strip())
    except ET.ParseError:
        return [], ''
    videos = []
    audios = []
    for adapt in root.iter():
        if not adapt.tag.lower().endswith('adaptationset'):
            continue
        parent_mime = (adapt.attrib.get('mimeType') or adapt.attrib.get('contentType') or '').lower()
        for rep in adapt.iter():
            if not rep.tag.lower().endswith('representation'):
                continue
            mime = (rep.attrib.get('mimeType') or parent_mime).lower()
            base = next((el.text.strip() for el in rep.iter() if el.tag.lower().endswith('baseurl') and el.text and el.text.strip()), '')
            if not base.startswith(('http://', 'https://')):
                continue
            try:
                width = int(rep.attrib.get('width') or 0)
                height = int(rep.attrib.get('height') or 0)
                bandwidth = int(rep.attrib.get('bandwidth') or 0)
            except (ValueError, TypeError):
                width, height, bandwidth = 0, 0, 0
            if 'audio' in mime or (not width and not height and 'video' not in mime):
                audios.append({'url': base, 'bandwidth': bandwidth})
            elif 'video' in mime or width or height:
                videos.append({'url': base, 'width': width, 'height': height, 'bandwidth': bandwidth})
    best_audio = max(audios, key=lambda a: a['bandwidth'], default={}).get('url', '')
    if best_audio:
        for v in videos:
            v['audio_url'] = best_audio
    return videos, best_audio


def threads_media_items(page, shortcode, quality='best'):
    """Extract structured media dicts for the exact Threads post, preserving video+audio and carousels."""
    parser = JSONScripts()
    parser.feed(page)
    matches = []
    stack = list(parser.documents)
    visited = 0
    while stack and visited < 150000:
        node = stack.pop()
        visited += 1
        if isinstance(node, dict):
            if node.get('code') == shortcode or node.get('shortcode') == shortcode:
                target = node.get('media') if isinstance(node.get('media'), dict) and not any(
                    k in node for k in ('carousel_media', 'video_versions', 'video_dash_manifest', 'image_versions2')
                ) else node
                matches.append(target)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str) and len(node) < 2 * 1024 * 1024:
            stripped = node.lstrip()
            if stripped.startswith('for (;;);'):
                stripped = stripped[9:].lstrip()
            if stripped.startswith(('{', '[')):
                try:
                    stack.append(json.loads(stripped))
                except ValueError:
                    pass
    found = []
    found_score = (-1, -1)
    matches.sort(key=lambda p: len(p.get('carousel_media') or []), reverse=True)
    for post in matches:
        carousel = post.get('carousel_media') or []
        expected = post.get('carousel_media_count', len(carousel) or 1)
        if isinstance(expected, int) and expected > len(carousel or [post]):
            continue
        if post.get('media_type') == 8 and not carousel:
            continue
        current = []
        items = carousel or [post]
        for item in items:
            raw_videos = [c for c in (item.get('video_versions') or []) if isinstance(c, dict) and isinstance(c.get('url'), str)]
            dash_videos, _ = ([], '') if raw_videos else _dash_variants(item.get('video_dash_manifest'))
            videos = raw_videos or dash_videos
            is_video = bool(videos or item.get('video_dash_manifest') or item.get('is_video') or item.get('media_type') == 2)
            if is_video and not videos:
                continue  # Never substitute a poster/thumbnail for an unresolved video item.
            images = [c for c in ((item.get('image_versions2') or {}).get('candidates') or []) if isinstance(c, dict) and isinstance(c.get('url'), str)]
            candidates = videos if is_video else images
            if is_video and quality.isdigit():
                capped = [c for c in candidates if int(c.get('height') or 0) <= int(quality)]
                candidates = capped or [min(candidates, key=lambda c: int(c.get('height') or 0))]
            if candidates:
                best = max(candidates, key=lambda c: (int(c.get('width') or 0) * int(c.get('height') or 0), int(c.get('bandwidth') or c.get('bitrate') or 0)))
                entry = {'url': html.unescape(best['url']), 'ext': 'mp4' if is_video else 'jpg'}
                if best.get('audio_url'):
                    entry['audio_url'] = html.unescape(best['audio_url'])
                if not any(x['url'] == entry['url'] for x in current):
                    current.append(entry)
        score = (len(current), sum(1 for x in current if x['ext'] == 'mp4'))
        if len(current) == len(items) and score > found_score:
            found = current
            found_score = score
    if not found:
        raise ValueError('Threads structured data did not contain media for this post; rendered-player discovery is needed (this does not establish that cookies expired).')
    return found


def threads_media(page, shortcode, quality='best'):
    """Only read the requested post's structured media, never recommendations or OG thumbnails."""
    return [(item['url'], item['ext']) for item in threads_media_items(page, shortcode, quality)]


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_threads(url, dest, cookies):
    match = re.search(r'/(?:post|t)/([\w-]+)', urllib.parse.urlsplit(url).path)
    if not match:
        raise ValueError('Use a direct Threads post URL, not a profile or feed')
    validate_url(url)
    jar = http.cookiejar.MozillaCookieJar()
    if cookies:
        jar.load(cookies, ignore_discard=True, ignore_expires=False)
    opener = urllib.request.build_opener(SafeRedirect(), urllib.request.HTTPCookieProcessor(jar))
    headers = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36',
               'Accept-Language': 'en-US,en;q=0.8'}
    with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as response:
        raw = response.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise ValueError('Threads page exceeds the safe parsing limit')
    entries = threads_media(raw.decode('utf-8', 'replace'), match[1])
    print(f'ZEDTITLE Threads {match[1]} · {len(entries)} items', flush=True)
    for i, (media_url, ext) in enumerate(entries, 1):
        validate_url(media_url)
        target = Path(dest) / f'threads_{match[1]}_{i:03}.{ext}'
        if target.exists():
            continue
        temp = target.with_suffix(target.suffix + '.part')
        # CDN links can change between retries; restart this one file rather than append wrong bytes.
        start = time.monotonic()
        done = 0
        with opener.open(urllib.request.Request(media_url, headers=headers), timeout=30) as response, temp.open('wb') as out:
            content_type = response.headers.get('Content-Type', '')
            if not content_type.startswith(('image/', 'video/', 'application/octet-stream')):
                raise ValueError('Threads returned a non-media response')
            total = int(response.headers.get('Content-Length', 0))
            while block := response.read(128 * 1024):
                out.write(block)
                done += len(block)
                # Every file reports bytes; the main worker still owns disk checks/cancellation.
                if time.monotonic() - start > 1:
                    print('ZEDPROG ' + json.dumps({'downloaded_bytes': done, 'total_bytes': total,
                          'filename': target.name, 'status': 'downloading'}), flush=True)
                    start = time.monotonic()
        if total and done != total:
            raise ValueError('Incomplete Threads media response; retrying is safe')
        os.replace(temp, target)
        print(f'Completed item {i}/{len(entries)}', flush=True)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 5 or sys.argv[1] != '--threads':
            raise ValueError('Internal Threads worker arguments are invalid')
        download_threads(sys.argv[2], sys.argv[3], sys.argv[4])
    except Exception as exc:
        print('ERROR: ' + str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
