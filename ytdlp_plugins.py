"""Admin-managed trusted yt-dlp extractors, copied into each matching job.

Domain rules select when a plugin loads. They are NOT a Python sandbox.
Never import uploaded code in the web server.
"""
import ast
import json
import re
import shutil
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

LOCK = threading.RLock()
MAX_BYTES = 512 * 1024
_RECORDS_CACHE = {}


def domains(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError('Use comma-separated domain names')
    result = []
    for host in value.lower().split(','):
        host = host.strip().rstrip('.')
        if not host:
            continue
        if len(host) > 253 or '.' not in host or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in host.split('.')):
            raise ValueError('Use domains such as example.com, without URLs or wildcards')
        if host not in result:
            result.append(host)
    return result


def root(state):
    return Path(state) / 'yt-dlp-plugins'


def records(state):
    directory = root(state)
    cache_key = str(directory)
    try:
        files = sorted(directory.glob('*.json'))
    except OSError:
        with LOCK:
            _RECORDS_CACHE.pop(cache_key, None)
        return []
    sig = []
    for p in files:
        try:
            st = p.stat()
            sig.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    sig_tuple = tuple(sig)
    with LOCK:
        cached = _RECORDS_CACHE.get(cache_key)
        if cached and cached[0] == sig_tuple:
            return [dict(item, domains=list(item.get('domains', []))) for item in cached[1]]
    loaded = [json.loads(p.read_text()) for p in files if p.exists()]
    with LOCK:
        _RECORDS_CACHE[cache_key] = (sig_tuple, loaded)
    return [dict(item, domains=list(item.get('domains', []))) for item in loaded]


def save(directory, item):
    target = directory / (item['id'] + '.json')
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(item))
    temporary.chmod(0o600)
    temporary.replace(target)


def manage(state, data):
    with LOCK:
        directory = root(state)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        items = records(state)
        action = data.get('action', 'list')
        if action == 'upload':
            name = data.get('name', '')
            source = data.get('source', '')
            if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}\.py', name):
                raise ValueError('Choose a standalone .py file with letters, numbers or underscores in its name')
            if not isinstance(source, str) or not 0 < len(source.encode('utf-8')) <= MAX_BYTES:
                raise ValueError('Plugin must contain UTF-8 Python, at most 512 KiB')
            if len(items) >= 20:
                raise ValueError('Remove an unused plugin first (maximum 20)')
            if any(item['name'] == name for item in items):
                raise ValueError('A plugin with this name already exists; remove it before replacing')
            allowed = domains(data.get('domains', ''))
            try:
                compile(ast.parse(source, filename=name), name, 'exec')
            except SyntaxError as exc:
                raise ValueError(f'Invalid Python at line {exc.lineno}: {exc.msg}') from exc
            item = dict(id=uuid.uuid4().hex, name=name, domains=allowed, enabled=False)
            target = directory / (item['id'] + '.py')
            target.write_text(source, encoding='utf-8'); target.chmod(0o600)
            save(directory, item)
        elif action in ('update', 'delete'):
            item = next((i for i in items if i['id'] == data.get('id')), None)
            if not item:
                raise ValueError('Plugin does not exist')
            if action == 'delete':
                if data.get('confirm') is not True:
                    raise ValueError('Confirm removing this plugin')
                (directory / (item['id'] + '.json')).unlink()
                (directory / (item['id'] + '.py')).unlink(missing_ok=True)
            else:
                if 'enabled' in data:
                    if type(data['enabled']) is not bool:
                        raise ValueError('Enabled must be true or false')
                    item['enabled'] = data['enabled']
                if 'domains' in data:
                    item['domains'] = domains(data['domains'])
                save(directory, item)
        elif action == 'inspect':
            item = next((i for i in items if i['id'] == data.get('id')), None)
            if not item:
                raise ValueError('Plugin does not exist')
            source_path = directory / (item['id'] + '.py')
            source = source_path.read_text(encoding='utf-8') if source_path.is_file() else ''
            return {'plugin': item, 'source': source, 'bytes': len(source.encode('utf-8'))}
        elif action == 'match':
            raw_url = str(data.get('url', '')).strip()
            if not raw_url:
                raise ValueError('Enter a sample URL to test domain rules')
            if '://' not in raw_url:
                raw_url = 'https://' + raw_url
            host = (urlsplit(raw_url).hostname or '').lower().rstrip('.')
            if not host:
                raise ValueError('Enter a valid URL or hostname')
            matched = []
            for item in items:
                rules = item.get('domains') or []
                hits = not rules or any(host == d or host.endswith('.' + d) for d in rules)
                if hits:
                    matched.append({**item, 'all_hosts': not rules})
            return {'host': host, 'matched': matched}
        elif action != 'list':
            raise ValueError('Unknown plugin action')
        return {'plugins': records(state)}


def arguments(state, url, destination):
    """Snapshot enabled matching extractors; changes affect the next attempt only."""
    host = (urlsplit(url).hostname or '').lower().rstrip('.')
    with LOCK:
        selected = [item for item in records(state) if item['enabled'] and
                    (not item['domains'] or any(host == d or host.endswith('.' + d) for d in item['domains']))]
        args = ['--no-plugin-dirs']
        if selected:
            directory = Path(destination) / '.yt-plugins'
            # Each attempt owns its staging directory; clear snapshots from an earlier attempt.
            if directory.exists():
                shutil.rmtree(directory)
            for item in selected:
                target = directory / item['id'] / 'yt_dlp_plugins' / 'extractor'
                target.mkdir(mode=0o700, parents=True)
                shutil.copyfile(root(state) / (item['id'] + '.py'), target / item['name'])
            args += ['--plugin-dirs', str(directory)]
        return args
