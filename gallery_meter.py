"""Worker-local payload metering for gallery-dl HTTP and native yt-dlp transfers."""
import atexit
import contextlib
import functools
import json
import threading
import time

class Meter:
    def __init__(self,emit=None):
        self.pending=0;self.last=time.monotonic();self.lock=threading.RLock()
        self.emit=emit or (lambda n:print('\nZEDBYTES '+str(n),flush=True))
    def add(self,n):
        with self.lock:
            self.pending+=n
            if self.pending>=262144 or time.monotonic()-self.last>=1:self.flush()
    def flush(self):
        with self.lock:
            if self.pending:self.emit(self.pending)
            self.pending=0;self.last=time.monotonic()

_installed = False


def _emit_progress(done, total=0, speed=0, eta=None, filename='', status='downloading'):
    payload = {'downloaded_bytes': int(max(0, done)), 'total_bytes': int(max(0, total)), 'speed': float(max(0, speed or 0)), 'status': status}
    if eta is not None:
        payload['eta'] = eta
    if filename:
        payload['filename'] = filename
    print('\nZEDPROG ' + json.dumps(payload), flush=True)


def install():
    global _installed
    if _installed:
        return
    _installed = True
    import requests
    from pathlib import Path
    from gallery_dl.downloader.http import HttpDownloader
    from yt_dlp import YoutubeDL
    from yt_dlp.downloader.http import HttpFD
    meter = Meter(); local = threading.local(); atexit.register(meter.flush)

    def scope(method, flag):
        @functools.wraps(method)
        def run(*args, **kwargs):
            before = getattr(local, flag, False); setattr(local, flag, True)
            try:
                return method(*args, **kwargs)
            finally:
                setattr(local, flag, before); meter.flush()
        return run

    HttpDownloader._download_impl = scope(HttpDownloader._download_impl, 'gallery')
    HttpFD.real_download = scope(HttpFD.real_download, 'ytdlp')

    original = requests.Response.iter_content
    @functools.wraps(original)
    def chunks(self, *args, **kwargs):
        active = getattr(local, 'gallery', False)
        if active:
            try:
                total = int(self.headers.get('Content-Length') or 0)
            except (TypeError, ValueError):
                total = 0
            done = 0; tick = time.monotonic(); last_bytes = 0
            name = Path((getattr(self, 'url', '') or '').split('?')[0]).name or 'media'
            for block in original(self, *args, **kwargs):
                size = len(block); done += size; meter.add(size)
                now = time.monotonic()
                if now - tick >= 0.8:
                    rate = (done - last_bytes) / max(0.001, now - tick)
                    eta = max(0.0, (total - done) / rate) if total and rate > 0 else None
                    _emit_progress(done, total, rate, eta, name, 'downloading')
                    tick = now; last_bytes = done
                yield block
            if done:
                _emit_progress(done, total or done, 0, None, name, 'finished')
        else:
            for block in original(self, *args, **kwargs):
                yield block
    requests.Response.iter_content = chunks

    # Inject progress hooks into gallery-dl's embedded yt-dlp downloader so video/DASH progress shows live.
    orig_ydl_init = YoutubeDL.__init__
    @functools.wraps(orig_ydl_init)
    def ydl_init(self, params=None, auto_init=True):
        orig_ydl_init(self, params=params, auto_init=auto_init)
        def ytdl_hook(d):
            st = d.get('status')
            if st in ('downloading', 'finished'):
                total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
                done = d.get('downloaded_bytes') if d.get('downloaded_bytes') is not None else (total if st == 'finished' else 0)
                _emit_progress(done, total, d.get('speed') or 0, d.get('eta'), Path(str(d.get('filename') or '')).name, st)
        try:
            self.add_progress_hook(ytdl_hook)
        except Exception:
            pass
    YoutubeDL.__init__ = ydl_init

    original_open = YoutubeDL.urlopen
    @functools.wraps(original_open)
    def urlopen(self, *args, **kwargs):
        response = original_open(self, *args, **kwargs)
        if getattr(local, 'ytdlp', False):
            read = response.read
            def metered(*args, **kwargs):
                block = read(*args, **kwargs); meter.add(len(block)); return block
            response.read = metered
        return response
    YoutubeDL.urlopen = urlopen
    print('\nZEDBYTES 0', flush=True)

if __name__=='__main__':
    install()
    import gallery_dl
    gallery_dl.main()
