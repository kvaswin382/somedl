"""Declarative RapidAPI request and response mapping; never executes provider code."""
import json
import re
from urllib.parse import urlsplit
DEFAULT={'endpoint':'https://instagram-downloader-v2-scraper-reels-igtv-posts-stories.p.rapidapi.com/get-post','method':'GET','url_parameter':'url','media_path':'media','url_path':'url','video_path':'is_video','thumbnail_path':'thumb','owner_path':'owner.username'}
def checked(raw):
    value=json.loads(raw) if isinstance(raw,str) and raw.strip() else raw or {}
    if not isinstance(value,dict) or set(value)-set(DEFAULT):raise ValueError('Unknown provider configuration field')
    c={**DEFAULT,**value};u=urlsplit(c['endpoint'])
    if u.scheme!='https' or not (u.hostname or '').endswith('.p.rapidapi.com') or u.username or u.password or u.port not in (None,443) or u.fragment or u.query:raise ValueError('Use an HTTPS p.rapidapi.com endpoint without query parameters')
    if c['method'] not in ('GET','POST'):raise ValueError('Choose GET or POST')
    for key in ('url_parameter','media_path','url_path','video_path','thumbnail_path','owner_path'):
        if not isinstance(c[key],str) or len(c[key])>200 or not re.fullmatch(r'[A-Za-z0-9_.]*',c[key]):raise ValueError('Use dot-separated field paths')
    if not c['url_parameter'] or not c['url_path']:raise ValueError('URL parameter and media URL field are required')
    return c

def field(data,path):
    for part in path.split('.') if path else []:
        if isinstance(data,dict):data=data.get(part)
        elif isinstance(data,list) and part.isdigit():data=data[int(part)] if int(part)<len(data) else None
        else:return None
    return data

def normalize(data,c):
    items=field(data,c['media_path'])
    if isinstance(items,dict):items=[items]
    if not isinstance(items,list) or not items:raise ValueError('Provider response contains no media at the configured path')
    media=[]
    for item in items:
        url=field(item,c['url_path'])
        if not isinstance(url,str) or not url.startswith(('https://','http://')):raise ValueError('Provider media URL mapping is incomplete; refusing a partial carousel')
        flag=field(item,c['video_path']) if c['video_path'] else None
        media.append({'url':url,'is_video':flag in (True,1,'true','video'),'thumb':field(item,c['thumbnail_path']) if c['thumbnail_path'] else None})
    return {'media':media,'owner':{'username':field(data,c['owner_path']) if c['owner_path'] else ''}}
