"""Predefined domain-set to External Storage folder routing rules."""
import re
import secrets
from urllib.parse import urlsplit

import platforms

SETTING_KEY = 'domain_folder_rules'
MAX_RULES = 200
MAX_DOMAINS_PER_RULE = 50
_HOST_LABEL = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')


def normalize_domain(raw):
    """Normalize a domain, hostname, or URL fragment to a validated lowercase hostname."""
    if not isinstance(raw, str):
        raise ValueError('Each domain entry must be text')
    text = raw.strip().lower()
    if not text:
        return ''
    if '://' in text:
        text = urlsplit(text).hostname or ''
    else:
        text = text.split('/', 1)[0].split('?', 1)[0].split('#', 1)[0]
        if ':' in text:
            text = text.split(':', 1)[0]
    while text.startswith('*.'):
        text = text[2:]
    text = text.lstrip('.').rstrip('.').removeprefix('www.')
    if not text or len(text) > 253 or '.' not in text:
        raise ValueError(f'Use valid domain names such as example.com (got "{raw.strip()}")')
    labels = text.split('.')
    if any(not _HOST_LABEL.fullmatch(label) for label in labels):
        raise ValueError(f'Invalid domain hostname: "{raw.strip()}"')
    return text


def normalize_domains(raw):
    """Parse comma/newline/space-separated domains or a list into unique normalized hosts."""
    if isinstance(raw, str):
        if len(raw) > 8000:
            raise ValueError('Domain list is too long')
        tokens = [t for t in re.split(r'[\s,;]+', raw) if t.strip()]
    elif isinstance(raw, list):
        tokens = raw
    else:
        raise ValueError('Provide comma-separated domains or a list of domains')
    result = []
    for item in tokens:
        host = normalize_domain(item)
        if host and host not in result:
            result.append(host)
    if not result:
        raise ValueError('Add at least one valid domain')
    if len(result) > MAX_DOMAINS_PER_RULE:
        raise ValueError(f'Use at most {MAX_DOMAINS_PER_RULE} domains per rule')
    return result


def list_rules(desk):
    """Return validated persisted domain-folder rules."""
    raw = desk.get_setting(SETTING_KEY, [])
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        rid = str(item.get('id') or '').strip()
        folder = str(item.get('folder') or '').strip()
        doms = item.get('domains') if isinstance(item.get('domains'), list) else []
        doms = [str(d).strip().lower() for d in doms if str(d).strip()]
        if not rid or not folder or not doms:
            continue
        out.append({
            'id': rid,
            'name': str(item.get('name') or folder)[:80],
            'domains': doms,
            'folder': folder,
            'drive': str(item.get('drive') or '').strip(),
        })
    return out


def manage(desk, data, safe_relative):
    """List, save, delete, or test domain-to-folder routing rules."""
    if not isinstance(data, dict):
        raise ValueError('Invalid folder rule request')
    action = data.get('action', 'list')
    with desk.lock:
        rules = list_rules(desk)
        if action == 'list':
            return {'rules': rules}
        if action == 'delete':
            rid = str(data.get('id') or '').strip()
            if not any(r['id'] == rid for r in rules):
                raise ValueError('Folder rule does not exist')
            rules = [r for r in rules if r['id'] != rid]
            desk.set_setting(SETTING_KEY, rules)
            return {'ok': True, 'rules': rules}
        if action == 'save':
            rid = str(data.get('id') or '').strip()
            folder = safe_relative(str(data.get('folder') or '').strip())
            if not folder:
                raise ValueError('Choose a predefined destination folder path')
            doms = normalize_domains(data.get('domains', ''))
            raw_name = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(data.get('name') or '')).strip()
            if len(raw_name) > 80:
                raise ValueError('Rule label must be at most 80 characters')
            name = raw_name
            drive_id = str(data.get('drive') or '').strip()
            if drive_id in ('', 'auto'):
                drive_id = ''
            else:
                drive_id = desk.resolve_drive(drive_id).id
            for existing in rules:
                if rid and existing['id'] == rid:
                    continue
                overlap = [d for d in doms if d in existing['domains']]
                if overlap:
                    raise ValueError(f"Domain {overlap[0]} is already assigned to preset \"{existing['folder']}\"")
            entry = {
                'id': rid or secrets.token_hex(6),
                'name': name or folder,
                'domains': doms,
                'folder': folder,
                'drive': drive_id,
            }
            if rid:
                if not any(r['id'] == rid for r in rules):
                    raise ValueError('Folder rule does not exist')
                rules = [entry if r['id'] == rid else r for r in rules]
            else:
                if len(rules) >= MAX_RULES:
                    raise ValueError(f'Remove an unused rule first (maximum {MAX_RULES})')
                rules.append(entry)
            desk.set_setting(SETTING_KEY, rules)
            return {'ok': True, 'rule': entry, 'rules': rules}
        if action == 'match':
            url = str(data.get('url') or '').strip()
            if not url:
                raise ValueError('Enter a sample URL or domain')
            if '://' not in url:
                url = 'https://' + url
            return {'ok': True, **resolve_preset(desk, url, safe_relative)}
        raise ValueError('Unknown folder rule action')


def resolve_preset(desk, url, safe_relative_fn=None, _rules=None, _platforms=None):
    """Resolve predefined folder & drive for a URL from domain rules or platform defaults."""
    raw = str(url or '').strip()
    if '://' not in raw:
        raw = 'https://' + raw
    host = (urlsplit(raw).hostname or '').lower().rstrip('.').removeprefix('www.')
    if not host:
        return {'has_preset': False, 'source': 'none', 'folder': '', 'drive': '', 'rule_id': '', 'label': '', 'matched_domain': ''}

    best = None
    best_domain = ''
    rules_list = _rules if _rules is not None else list_rules(desk)
    for rule in rules_list:
        for dom in rule['domains']:
            if host == dom or host.endswith('.' + dom):
                if len(dom) > len(best_domain):
                    best = rule
                    best_domain = dom
    if best:
        return {
            'has_preset': True,
            'source': 'rule',
            'folder': best['folder'],
            'drive': best.get('drive', ''),
            'rule_id': best['id'],
            'label': best.get('name') or best['folder'],
            'matched_domain': best_domain,
        }

    key = platforms.platform_for(raw)
    plat_map = _platforms if _platforms is not None else desk.platform_settings()
    prefs = plat_map.get(key, {})
    plat_folder = str(prefs.get('folder') or '').strip()
    if safe_relative_fn and plat_folder:
        plat_folder = safe_relative_fn(plat_folder)
    if plat_folder:
        return {
            'has_preset': True,
            'source': 'platform',
            'folder': plat_folder,
            'drive': '',
            'rule_id': '',
            'label': key.title(),
            'matched_domain': key,
        }
    return {'has_preset': False, 'source': 'none', 'folder': '', 'drive': '', 'rule_id': '', 'label': '', 'matched_domain': host}


def resolve_batch(desk, urls, safe_relative_fn=None):
    """Summarize preset folder resolution across a batch of URLs."""
    items = [resolve_preset(desk, u, safe_relative_fn) for u in (urls or [])]
    all_matched = bool(items) and all(i['has_preset'] for i in items)
    unique_folders = list(dict.fromkeys(i['folder'] for i in items if i['folder']))
    unique_drives = list(dict.fromkeys(i['drive'] for i in items if i['drive']))
    missing_hosts = list(dict.fromkeys(i['matched_domain'] for i in items if not i['has_preset'] and i['matched_domain']))
    return {
        'all_matched': all_matched,
        'single_folder': unique_folders[0] if all_matched and len(unique_folders) == 1 else '',
        'single_drive': unique_drives[0] if all_matched and len(unique_drives) == 1 else '',
        'folders': unique_folders,
        'missing_hosts': missing_hosts,
        'items': items,
    }
