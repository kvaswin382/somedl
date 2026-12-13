"""Final-stage RapidAPI fallback for Instagram posts, reels, and carousels."""
import hashlib
import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import download_http as http
from download_engine import diagnostic, finish_media
from engine_settings import DEFAULTS
from publishing import MEDIA

RAPIDAPI_URL = 'https://instagram-downloader-v2-scraper-reels-igtv-posts-stories.p.rapidapi.com/get-post'
RAPIDAPI_HOST = 'instagram-downloader-v2-scraper-reels-igtv-posts-stories.p.rapidapi.com'
POST_PATH_RE = re.compile(r'/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)')
QUOTA_WORDS = ('quota', 'rate limit', 'too many requests', 'exceeded', 'limit reached', 'not subscribed')
DEFAULT_RATE_COOLDOWN = 3600
DEFAULT_FORBIDDEN_COOLDOWN = 600


def parse_keys(raw):
    """Return deduplicated, stripped API keys from a newline-separated string."""
    if not isinstance(raw, str):
        return []
    seen = set()
    keys = []
    for line in raw.splitlines():
        key = line.strip()
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def mask_key(key):
    return ('…' + key[-4:]) if len(key) >= 4 else '…'


def redact_keys(text, keys):
    out = str(text)
    for key in sorted(set(keys), key=len, reverse=True):
        if len(key) >= 4:
            out = out.replace(key, '[redacted-rapidapi-key]')
    return out


def shortcode_for(url):
    parsed = urllib.parse.urlsplit(str(url or ''))
    host = (parsed.hostname or '').lower().removeprefix('www.')
    if not (host == 'instagram.com' or host.endswith('.instagram.com')):
        return None
    match = POST_PATH_RE.search(parsed.path)
    return match.group(1) if match else None


def eligible(spec):
    """Only direct posts, reels, and carousels (never profile, story, or highlight jobs)."""
    if spec.get('mode'):
        return False
    return bool(shortcode_for(spec.get('url', '')))


def _key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _cooldown_path(state):
    return Path(state) / 'rapidapi-cooldowns.json'


def _load_cooldowns(state):
    path = _cooldown_path(state)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            return {}
        now = time.time()
        return {k: float(v) for k, v in data.items() if isinstance(v, (int, float)) and v > now}
    except (OSError, ValueError):
        return {}


def _save_cooldowns(state, cooldowns):
    try:
        http.atomic_json(_cooldown_path(state), cooldowns)
    except OSError:
        pass


def _retry_after_seconds(headers, fallback):
    raw = (headers.get('Retry-After') or '').strip() if headers else ''
    if raw.isdigit():
        return max(60, min(86400, int(raw)))
    return fallback


def _is_quota_body(body_text):
    low = body_text.lower()
    return any(word in low for word in QUOTA_WORDS)


def fetch_post(url, keys, state, timeout=30, provider=None):
    from rapidapi_config import checked, normalize
    config=checked(provider)
    """Call the configured provider using available keys in rotation."""
    if not keys:
        raise ValueError('No RapidAPI keys configured')
    cooldowns = _load_cooldowns(state)
    now = time.time()
    available = [k for k in keys if cooldowns.get(_key_hash(k), 0) <= now]
    if not available:
        earliest = min((cooldowns.get(_key_hash(k), now) for k in keys), default=now)
        wait_min = max(1, int((earliest - now + 59) // 60))
        raise ValueError(f'All {len(keys)} RapidAPI key(s) are currently in quota/rate-limit cooldown (~{wait_min} min remaining)')

    cursor=Path(state)/'rapidapi-rotation.json'
    try:offset=int(json.loads(cursor.read_text()).get("next",0))%len(available)
    except (OSError,ValueError,TypeError):offset=0
    available=available[offset:]+available[:offset]
    http.atomic_json(cursor,{"next":offset+1})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise ValueError('Provider redirects are not allowed')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    endpoint = config['endpoint']
    params={config['url_parameter']:url}
    if config['method']=='GET':endpoint+='?'+urllib.parse.urlencode(params)
    errors = []

    for index, key in enumerate(available, 1):
        label = f'key {index}/{len(available)} ({mask_key(key)})'
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(params).encode() if config['method']=='POST' else None,
            headers={
                'x-rapidapi-key': key,
                'x-rapidapi-host': urllib.parse.urlsplit(config['endpoint']).hostname,
                'Content-Type':'application/json',
                'Accept': 'application/json',
                'User-Agent': http.UA,
            },
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw_bytes = resp.read(4 * 1024 * 1024)
            text = raw_bytes.decode('utf-8', 'replace')
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError('Unexpected RapidAPI response format')
            if isinstance(data.get('message'), str) and _is_quota_body(data['message']) and not data.get('media'):
                cooldowns[_key_hash(key)] = time.time() + DEFAULT_RATE_COOLDOWN
                _save_cooldowns(state, cooldowns)
                msg = f'RapidAPI {label} hit quota/rate limit; trying next key'
                print('ZEDPROFILE ' + msg, flush=True)
                errors.append(msg)
                continue
            return normalize(data,config)
        except urllib.error.HTTPError as exc:
            body = ''
            try:
                body = exc.read(4096).decode('utf-8', 'replace')
            except Exception:
                pass
            if exc.code in (429, 403) or (exc.code == 401 and _is_quota_body(body)):
                delay = _retry_after_seconds(
                    exc.headers,
                    DEFAULT_RATE_COOLDOWN if exc.code == 429 else DEFAULT_FORBIDDEN_COOLDOWN,
                )
                cooldowns[_key_hash(key)] = time.time() + delay
                _save_cooldowns(state, cooldowns)
                msg = f'RapidAPI {label} rejected (HTTP {exc.code}); cooling down and trying next key'
                print('ZEDPROFILE ' + msg, flush=True)
                errors.append(f'HTTP {exc.code} on {mask_key(key)}')
                continue
            raise ValueError(redact_keys(f'RapidAPI HTTP {exc.code}: {exc.reason}', keys)) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise ValueError(redact_keys(diagnostic(exc), keys)) from None

    raise ValueError('All attempted RapidAPI keys failed due to quota/rate limits: ' + '; '.join(errors))


def _outputs(dest):
    return [
        p for p in Path(dest).iterdir()
        if p.is_file() and not p.is_symlink() and not p.name.startswith('.')
        and p.suffix.lower() in MEDIA and p.stat().st_size
    ]


def download(spec):
    """Resolve an Instagram post/reel/carousel via RapidAPI and transfer media to staging."""
    settings = {**DEFAULTS, **spec.get('settings', {})}
    keys = parse_keys(settings.get('instagram_rapidapi_keys', ''))
    if not keys:
        raise ValueError('No RapidAPI keys configured')
    code = shortcode_for(spec.get('url', ''))
    if not code:
        raise ValueError('RapidAPI fallback only supports direct Instagram post, reel, or carousel URLs')

    state = Path(spec['state'])
    dest = Path(spec['dest'])
    timeout = settings.get('http_timeout', 30)
    rate_kib = settings.get('media_kib', 0)
    save_thumb = bool(settings.get('instagram_rapidapi_save_thumb', False))

    print('ZEDENGINE rapidapi', flush=True)
    print('ZEDPROFILE Resolving Instagram media via RapidAPI.', flush=True)
    payload = fetch_post(spec['url'], keys, state, timeout=timeout,provider=settings.get('instagram_rapidapi_provider'))

    owner = ''
    if isinstance(payload.get('owner'), dict):
        raw_owner = str(payload['owner'].get('username') or '').strip()
        if re.fullmatch(r'[A-Za-z0-9_.]{1,30}', raw_owner):
            owner = raw_owner

    raw_items = [item for item in payload.get('media', []) if isinstance(item, dict) and str(item.get('url', '')).startswith(('http://', 'https://'))]
    if spec.get('images_only'):
        raw_items = [item for item in raw_items if not item.get('is_video')]
    if not raw_items:
        raise ValueError('RapidAPI returned no matching downloadable media URLs')

    client = http.opener()
    stage = dest / '.instagram-rapidapi'
    if stage.is_symlink():
        raise ValueError('Unsafe Instagram RapidAPI staging directory')
    stage.mkdir(mode=0o700, exist_ok=True)

    completed = []
    for index, item in enumerate(raw_items, 1):
        key_name = f'{code}_{index:02d}'
        print(f'ZEDPROFILE RapidAPI downloading {key_name}', flush=True)
        candidate = http.inspect(client, item['url'], None, timeout)
        if candidate['kind'] not in ('video', 'image'):
            raise ValueError(f'RapidAPI media URL returned {candidate["kind"]} instead of image/video')
        if item.get('is_video') and candidate['kind']!='video':
            raise ValueError('Provider returned an image for a video; refusing thumbnail substitution')
        if spec.get('images_only') and candidate['kind'] != 'image':
            continue
        path = http.transfer(client, candidate, stage, key_name, rate_kib, timeout, identity=f'rapidapi-{key_name}')
        if candidate['kind'] == 'video':
            finish_media(path, spec)
            if not path.exists():
                remuxed = [p for p in stage.iterdir() if p.is_file() and p.stem == path.stem and p.suffix.lower() in MEDIA]
                if remuxed:
                    path = remuxed[0]
        completed.append(path)

        if save_thumb and candidate['kind'] == 'video' and str(item.get('thumb', '')).startswith(('http://', 'https://')):
            try:
                thumb_cand = http.inspect(client, item['thumb'], None, timeout)
                if thumb_cand['kind'] == 'image':
                    thumb_path = http.transfer(
                        client, thumb_cand, stage, f'{key_name}_thumb', rate_kib, timeout, identity=f'rapidapi-{key_name}-thumb'
                    )
                    completed.append(thumb_path)
            except Exception as exc:
                print('ZEDPROFILE RapidAPI cover thumbnail skipped: ' + redact_keys(diagnostic(exc), keys), flush=True)

        if owner:
            print('ZEDOWNER ' + owner, flush=True)
        print('ZEDITEM ' + key_name, flush=True)

    if not completed:
        raise ValueError('RapidAPI produced no verified media files')

    for old in _outputs(dest):
        old.unlink()
    for path in completed:
        target = dest / path.name
        path.replace(target)
        http.output_register(dest, target.name)
    print('ZEDITEMTOTAL ' + str(len(completed)), flush=True)
    return 0
