"""Private, bounded diagnostic output; progress packets stay in live telemetry."""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

LIMIT = 512 * 1024
TOTAL = 32 * 1024 * 1024


def path(state, jid):
    if not re.fullmatch(r'[a-f0-9]{12}', jid):
        raise ValueError('Invalid download ID')
    root = Path(state) / 'download-logs'
    root.mkdir(mode=0o700, exist_ok=True)
    return root / (jid + '.log')


def clean(text):
    # Strip request headers entirely: verbose FFmpeg can include cookie values.
    text = re.sub(r"(?i)(-headers\s+)(?:\"[^\"]*\"|'[^']*')", r'\1[redacted]', text)
    text = re.sub(r'https?://[^\s<>\"\']+', lambda m: urlsplit(m[0]).scheme+'://'+(urlsplit(m[0]).hostname or '')+urlsplit(m[0]).path, text)
    return text


def append(state, jid, text):
    if text.startswith(('ZEDPROG ', 'ZEDBYTES ')):
        return
    target = path(state, jid)
    data = (clean(text) + '\n').encode('utf-8')[:65536]
    if target.exists() and target.stat().st_size + len(data) > LIMIT:
        os.replace(target, target.with_suffix('.previous'))
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'ab') as stream:
        stream.write(data)


def read(state, jid):
    target = path(state, jid)
    chunks = []
    for entry in (target.with_suffix('.previous'), target):
        try:
            fd = os.open(entry, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as stream:
                chunks.append(stream.read(LIMIT))
        except FileNotFoundError:
            pass
    return b''.join(chunks) or b'No diagnostic log recorded. Retry this download after updating.\n'


def prune(state, active=()):
    root = Path(state) / 'download-logs'
    entries = sorted((p for p in root.glob('*') if not p.is_symlink() and p.is_file()), key=lambda p:p.stat().st_mtime)
    total = sum(p.stat().st_size for p in entries)
    for entry in entries:
        if total <= TOTAL:
            break
        if entry.stem not in active:
            total -= entry.stat().st_size
            entry.unlink(missing_ok=True)
