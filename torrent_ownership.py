"""Keep local file operations independent of Transmission availability."""
from pathlib import Path


def remember(desk, torrents):
    paths=set()
    for t in torrents:
        base=Path(t.get('downloadDir',''))
        if not base.is_absolute():continue
        if t.get('files'):
            paths.update(str((base/f['name']).resolve()) for f in t['files'])
        else:
            # Pending metadata cannot identify individual files yet.
            paths.add(str((base/t['name']).resolve()) if t.get('metadataPercentComplete',1)==1 and t.get('name') else str(base.resolve()))
    paths=sorted(paths)
    if desk.get_setting('torrent_protected_paths',[])!=paths:desk.set_setting('torrent_protected_paths',paths)
    return {Path(p) for p in paths}


def paths(desk):
    error=getattr(desk,'torrent_error','')
    if error and error!='Connecting to torrent engine…':
        return {Path(p) for p in desk.get_setting('torrent_protected_paths',[]) if isinstance(p,str) and Path(p).is_absolute()}
    try:
        torrents=desk.rpc.call('torrent-get',{'fields':['downloadDir','name','files','metadataPercentComplete']}).get('torrents',[])
    except Exception:
        return {Path(p) for p in desk.get_setting('torrent_protected_paths',[]) if isinstance(p,str) and Path(p).is_absolute()}
    return remember(desk,torrents)


def overlaps(path, protected):
    path=path.resolve()
    return any(path==p or path.is_relative_to(p) or p.is_relative_to(path) for p in protected)
