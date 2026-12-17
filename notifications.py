"""Optional Telegram diagnostics. Never include cookies or signed URL queries."""
from html import escape
import json
import re
import urllib.request
import urllib.error
import urllib.parse
import uuid
from urllib.parse import urlsplit

HTML_PREFIXES = ('✅ ', '❌ ', '⚠️ ', '🧹 ', '🧪 ', '🔄 ', '🚨 ')


def _clean(value):
    return escape(' '.join(sanitized(str(value or '')).split()))


def _human_bytes(count):
    size = float(max(0, int(count or 0)))
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if size < 1024 or unit == 'TiB':
            return f'{int(size)} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024
    return '0 B'


def format_test_message():
    return '🧪 <b>ZDL · Telegram test</b>\nYour Telegram alert routing is active and ready.'


def format_download_failure(job, error):
    dest = '/'.join(p for p in (job.get('folder') or '', job.get('subdir') or '') if p) or 'Root'
    engine = job.get('engine') or job.get('kind') or 'auto'
    lines = [
        '❌ <b>ZDL · Download failed</b>',
        '',
        f'<b>Item:</b> {_clean(job.get("name") or job.get("url") or job.get("id"))}',
        f'<b>Engine:</b> {_clean(engine)} · <b>Folder:</b> {_clean(dest)}',
        f'<b>URL:</b> {_clean(job.get("url", ""))}',
    ]
    if error:
        lines.extend(['', f'<b>Reason:</b> {_clean(error)[:900]}'])
    return '\n'.join(lines)


def format_verification_alert(platform, detail=''):
    lines = [
        '⚠️ <b>ZDL · Account verification required</b>',
        '',
        f'<b>Platform:</b> {_clean(platform)}',
        'Queue items for this platform are paused until you confirm verification in Queue.',
    ]
    if detail:
        lines.extend(['', f'<b>Details:</b> {_clean(detail)[:500]}'])
    return '\n'.join(lines)


def format_backup_alert(ok, *, remote='', path='', scope='', archive_format='', bytes_sent=0, error=''):
    scope_labels = {'system': 'System & settings', 'ssd': 'External Storage', 'both': 'System + External Storage', 'selected': 'Selected paths'}
    if ok:
        parts = [
            '✅ <b>ZDL · Backup completed</b>',
            '',
            f'<b>Remote:</b> {_clean(remote)}',
            f'<b>Scope:</b> {_clean(scope_labels.get(scope, scope or "backup"))} · <b>Format:</b> {_clean(archive_format or "tar")}',
            f'<b>Size:</b> {_clean(_human_bytes(bytes_sent))}',
        ]
        if path:
            parts.append(f'<b>Destination:</b> <code>{_clean(path)}</code>')
        return '\n'.join(parts)
    parts = [
        '🚨 <b>ZDL · Critical backup failure</b>',
        '',
        f'<b>Remote:</b> {_clean(remote or "Unknown")}',
    ]
    if path:
        parts.append(f'<b>Target:</b> <code>{_clean(path)}</code>')
    parts.extend(['', f'<b>Error:</b> {_clean(error or "Backup upload failed")[:900]}', 'Open Settings → Rclone to review logs and retry.'])
    return '\n'.join(parts)


def format_cleaner_alert(mode, checked, matches):
    label = 'Duplicate finder' if mode == 'duplicates' else 'Large files (>100 MiB)'
    return (
        '🧹 <b>ZDL · Cleaner scan completed</b>\n\n'
        f'<b>Scan:</b> {_clean(label)}\n'
        f'<b>Files checked:</b> {int(checked):,} · <b>Matches:</b> {int(matches):,}\n'
        'Open Settings → Cleaner to review thumbnails and reclaim space.'
    )


def format_reboot_alert(status, detail=''):
    if status == 'skipped':
        body = f'🔄 <b>ZDL · Scheduled reboot skipped</b>\n{_clean(detail or "Active tasks prevented reboot.")}'
    elif status == 'failed':
        body = f'🚨 <b>ZDL · Scheduled reboot alert</b>\n{_clean(detail or "Reboot did not complete.")}'
    else:
        body = f'🔄 <b>ZDL · Scheduled reboot</b>\n{_clean(detail or "Host reboot requested.")}'
    return body


def sanitized(text):
    text=re.sub(r'https?://[^\s<>\"\']+',lambda m: urlsplit(m[0]).scheme+'://'+(urlsplit(m[0]).hostname or '')+urlsplit(m[0]).path, str(text))
    text=re.sub(r'(?i)(token|cookie|authorization|sessionid|csrf)[=: ]+\S+',r'\1=[redacted]',text)
    return text[:3000]


class TelegramError(Exception):
    """A bounded, sanitized Bot API error, never a request URL or raw exception."""
    def __init__(self, payload, token, code=None):
        self.code=payload.get('error_code',code)
        params=payload.get('parameters',{})
        self.parameters=params if isinstance(params,dict) else {}
        description=str(payload.get('description') or 'Telegram rejected the request')
        # Redact the exact credential before URL sanitization, including escaped forms.
        for secret in (token,urllib.parse.quote(token,safe='')):
            if secret:description=description.replace(secret,'[redacted]')
        description=re.sub(r'(?i)bot\d+:[A-Za-z0-9_-]+','bot[redacted]',description)
        try:description=sanitized(description)
        except ValueError:description='Telegram returned an invalid error description'
        self.description=' '.join(description.split())[:600]
        super().__init__(self.description)

    def explain(self):
        text=(f'HTTP {self.code} · ' if self.code else '')+self.description
        lower=self.description.lower()
        if 'chat not found' in lower:
            text+=' · Check the group ID and that this bot is a member of that group.'
        elif self.code==401:
            text+=' · Check the saved bot token.'
        elif self.code==403 or any(x in lower for x in ('not enough rights','chat_write_forbidden','have no rights')):
            text+=' · Allow this bot to send messages in the group; an admin must start the bot privately for direct alerts.'
        elif 'thread' in lower or 'topic' in lower:
            text+=' · Check that the group’s General topic is open and available to the bot.'
        retry=self.parameters.get('retry_after')
        if type(retry) is int and retry>0:text+=f' · Retry after {retry} seconds.'
        return text


def _call(token,method,fields,photo=None):
    if photo is None:
        data=json.dumps(fields).encode();mime='application/json'
    else:
        boundary='zedair'+uuid.uuid4().hex
        data=b''.join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k,v in fields.items())
        data+=f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="page.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode()+photo+f'\r\n--{boundary}--\r\n'.encode()
        mime='multipart/form-data; boundary='+boundary
    req=urllib.request.Request('https://api.telegram.org/bot'+token+'/'+method,data,{'Content-Type':mime})
    code=None
    try:
        with urllib.request.urlopen(req,timeout=12) as response:raw=response.read(16384)
    except urllib.error.HTTPError as exc:
        code=exc.code
        try:raw=exc.read(16384)
        finally:exc.close()
    try:
        result=json.loads(raw)
        if not isinstance(result,dict):raise ValueError()
    except (ValueError,UnicodeError):
        raise TelegramError({'description':'Telegram returned a non-JSON response'},token,code) from None
    if code or result.get('ok') is not True:raise TelegramError(result,token,code)
    return result


def _safe_error(exc):
    if isinstance(exc,TelegramError):return exc.explain()
    if isinstance(exc,(TimeoutError,urllib.error.URLError)):
        return type(exc).__name__+' · Could not reach Telegram. Check the host’s network, DNS and TLS connection.'
    return type(exc).__name__+' · Could not send the notification.'


def send(settings,message,photo=None,*,critical=False,html=False):
    token=str(settings.get('telegram_bot_token','')).strip()
    group=str(settings.get('telegram_chat_id','')).strip()
    keys=('telegram_chat_id','telegram_admin_id') if critical else ('telegram_chat_id',)
    ids=list(dict.fromkeys(str(settings.get(k,'')).strip() for k in keys if str(settings.get(k,'')).strip()))
    if not token or not ids:return {'ok':False,'errors':['Configure a bot token and '+('a group or admin ID' if critical else 'a group chat ID')]}
    if critical:photo=None
    use_html=bool(critical or html)
    errors=[];warnings=[];migrations={};delivered=set()
    for original_id in ids:
        cid=original_id
        body=sanitized(message)[:950 if photo else 3000]
        if use_html:body=re.sub(r'&[A-Za-z0-9#]*$','',body)
        fields={'chat_id':cid,'caption' if photo else 'text':body}
        if use_html:fields['parse_mode']='HTML'
        method='sendPhoto' if photo else 'sendMessage'
        try:
            try:result=_call(token,method,fields,photo)
            except TelegramError as exc:
                migrated=exc.parameters.get('migrate_to_chat_id')
                # Only follow a server-reported migration of the configured group, once.
                if original_id==group and type(migrated) is int and -(2**52)<migrated<0 and str(migrated)!=cid:
                    cid=str(migrated);fields['chat_id']=cid
                    result=_call(token,method,fields,photo)
                    migrations[original_id]=cid
                    warnings.append('Telegram migrated the group; its new chat ID has been detected.')
                elif photo and exc.code==400 and any(x in exc.description.lower() for x in ('photo','image','media_empty')):
                    # A rejected image should not suppress the actual diagnostic text.
                    fallback={'chat_id':cid,'text':sanitized(message)[:3000]}
                    if use_html:fallback['parse_mode']='HTML'
                    result=_call(token,'sendMessage',fallback)
                    warnings.append('Text delivered without screenshot: '+exc.explain())
                else:raise
        except Exception as exc:
            errors.append(f'{cid}: '+_safe_error(exc));continue
        delivered.add(cid)
        if critical and settings.get('telegram_pin_critical') and original_id==group:
            mid=result.get('result',{}).get('message_id')
            if mid:
                try:_call(token,'pinChatMessage',{'chat_id':cid,'message_id':mid,'disable_notification':False})
                except Exception as exc:warnings.append('Alert delivered; could not pin it: '+_safe_error(exc))
    return {'ok':not errors,'errors':errors,'warnings':warnings,'migrations':migrations,'delivered':sorted(delivered)}


def test_delivery(settings):
    """One explicit group test; diagnose access errors without guessing recipients."""
    result=send(settings,format_test_message(),html=True)
    if result.get('ok') or not any('chat not found' in e.lower() for e in result.get('errors',[])):return result
    token=str(settings.get('telegram_bot_token','')).strip()
    cid=str(settings.get('telegram_chat_id','')).strip()
    diagnostics=[]
    try:
        bot=_call(token,'getMe',{}).get('result',{})
        identity='@'+str(bot['username']) if bot.get('username') else 'bot ID '+str(bot.get('id','unknown'))
        diagnostics.append('Saved token belongs to '+identity+'. Verify this is the bot added to your group.')
    except Exception as exc:
        diagnostics.append('Bot identity check: '+_safe_error(exc))
    try:
        chat=_call(token,'getChat',{'chat_id':cid}).get('result',{})
        diagnostics.append('Chat '+cid+' is visible to the bot ('+str(chat.get('type','unknown'))+'). Check its permission to post there.')
    except Exception as exc:
        diagnostics.append('Chat access check for '+cid+': '+_safe_error(exc))
    diagnostics.append('Use the complete group ID exactly as provided. A -100 prefix is valid for supergroups; never prepend it twice. A private user chat uses its user ID, and that user must start this bot.')
    result['diagnostics']=diagnostics
    return result
