"""Tests for Instagram RapidAPI settings, key rotation/cooldowns, redaction, and fallback stages."""
import base64
import contextlib
import http.server
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine_settings
import instagram_fallback as fallback
import instagram_rapidapi as rapidapi
import platforms


def test_settings_validation():
    ok = engine_settings.checked({
        'instagram_rapidapi_mode': 'fallback',
        'instagram_rapidapi_save_thumb': True,
        'instagram_rapidapi_keys': ' key_one \n\nkey_two\nkey_one\n',
    })
    assert ok['instagram_rapidapi_mode'] == 'fallback'
    assert ok['instagram_rapidapi_save_thumb'] is True
    assert ok['instagram_rapidapi_keys'] == 'key_one\nkey_two'

    for bad in ({'instagram_rapidapi_mode': 'always'}, {'instagram_rapidapi_save_thumb': 'yes'}, {'instagram_rapidapi_keys': 'bad key with spaces'}):
        try:
            engine_settings.checked(bad)
            raise AssertionError(f'Expected ValueError for {bad}')
        except ValueError:
            pass


def test_url_eligibility_and_redaction():
    assert rapidapi.eligible({'url': 'https://www.instagram.com/reel/DMB1tfjPjV8/'})
    assert rapidapi.eligible({'url': 'https://www.instagram.com/p/ABC123xyz/'})
    assert rapidapi.eligible({'url': 'https://www.instagram.com/tv/TV999/'})
    assert not rapidapi.eligible({'url': 'https://www.instagram.com/anushka_wanders/'})
    assert not rapidapi.eligible({'url': 'https://www.instagram.com/stories/anushka_wanders/123/'})
    assert not rapidapi.eligible({'url': 'https://www.instagram.com/reel/DMB1tfjPjV8/', 'mode': 'reels'})

    with tempfile.TemporaryDirectory() as tmp:
        redacted = platforms.redact('x-rapidapi-key: supersecretkey1234', tmp)
        assert 'supersecretkey1234' not in redacted


def test_end_to_end_rotation_and_modes():
    has_ffmpeg = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))
    with tempfile.TemporaryDirectory() as root_str:
        root = Path(root_str)
        assets = root / 'assets'
        assets.mkdir()
        if has_ffmpeg:
            subprocess.run(
                ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                 '-i', 'color=c=blue:s=320x240:d=0.25', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.25',
                 '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', '-shortest', str(assets / 'reel.mp4')],
                check=True,
            )
        else:
            # Minimal MP4 ftyp box so download_http.identify() classifies it as video/.mp4
            (assets / 'reel.mp4').write_bytes(b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom')
        png_bytes = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jM1sAAAAASUVORK5CYII=')
        (assets / 'slide.png').write_bytes(png_bytes)
        (assets / 'thumb.png').write_bytes(png_bytes)

        seen_keys = []
        fail_all = {'value': False}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith('/get-post'):
                    key = self.headers.get('x-rapidapi-key', '')
                    seen_keys.append(key)
                    if fail_all['value'] or key == 'KEY_RATE_LIMIT_1':
                        self.send_response(429)
                        self.send_header('Retry-After', '120')
                        self.end_headers()
                        self.wfile.write(b'{"message":"You have exceeded the MONTHLY quota"}')
                        return
                    if key == 'KEY_FORBIDDEN_2':
                        self.send_response(403)
                        self.end_headers()
                        self.wfile.write(b'{"message":"You are not subscribed to this API."}')
                        return
                    payload = {
                        'media': [
                            {'url': f'{base}/reel.mp4', 'thumb': f'{base}/thumb.png', 'is_video': True, 'caption': 'Test reel'},
                            {'url': f'{base}/slide.png', 'is_video': False},
                        ],
                        'owner': {'username': 'anushka_wanders'},
                    }
                    raw = json.dumps(payload).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                file_path = assets / self.path.lstrip('/')
                data = file_path.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', {'.mp4': 'video/mp4', '.png': 'image/png'}[file_path.suffix])
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'

        def validate(url):
            if not url.startswith(base + '/'):
                raise ValueError('External request forbidden in test')
            return url

        keys_str = 'KEY_RATE_LIMIT_1\nKEY_FORBIDDEN_2\nKEY_WORKING_3'
        base_spec = {
            'args': [sys.executable, '-c', 'raise SystemExit(1)'],
            'state': str(root),
            'url': 'https://www.instagram.com/reel/DMB1tfjPjV8/',
            'container': 'mp4' if has_ffmpeg else 'auto',
            'quality': 'best',
        }

        try:
            with patch.object(rapidapi, 'RAPIDAPI_URL', base + '/get-post'), \
                 patch('download_http.validate_url', side_effect=validate):

                # 1. Mode 'off': must NOT call RapidAPI even if gallery-dl and browser fail.
                dest_off = root / 'dest_off'
                dest_off.mkdir()
                try:
                    with patch('instagram_browser.discover', side_effect=ValueError('browser failed')):
                        fallback.run({**base_spec, 'dest': str(dest_off), 'settings': {'instagram_rapidapi_mode': 'off', 'instagram_rapidapi_keys': keys_str}})
                    raise AssertionError('Expected failure when RapidAPI mode is off')
                except ValueError:
                    pass
                assert seen_keys == [], seen_keys

                # 2. Mode 'fallback': gallery-dl fails -> browser fails -> RapidAPI runs last, rotates keys, downloads video + image + optional thumb.
                dest_fb = root / 'dest_fb'
                dest_fb.mkdir()
                out = io.StringIO()
                with patch('instagram_browser.discover', side_effect=ValueError('browser failed')), \
                     patch.object(fallback, 'extractor_video', side_effect=ValueError('yt-dlp failed')), \
                     patch('instagram_rapidapi.random.shuffle', lambda seq: None), \
                     contextlib.redirect_stdout(out):
                    rc = fallback.run({
                        **base_spec,
                        'dest': str(dest_fb),
                        'settings': {
                            'instagram_rapidapi_mode': 'fallback',
                            'instagram_rapidapi_keys': keys_str,
                            'instagram_rapidapi_save_thumb': True,
                        },
                    })
                assert rc == 0
                assert (dest_fb / 'DMB1tfjPjV8_01.mp4').is_file()
                assert (dest_fb / 'DMB1tfjPjV8_01_thumb.png').is_file()
                assert (dest_fb / 'DMB1tfjPjV8_02.png').is_file()
                text = out.getvalue()
                assert 'ZEDENGINE rapidapi' in text
                assert 'ZEDOWNER anushka_wanders' in text
                assert 'ZEDITEMTOTAL 3' in text
                assert 'KEY_WORKING_3' not in text
                assert 'KEY_RATE_LIMIT_1' not in text
                assert 'KEY_WORKING_3' in seen_keys

                # 3. Cooldown persistence: next call skips previously cooled-down keys and picks KEY_WORKING_3 directly.
                seen_keys.clear()
                dest_cool = root / 'dest_cool'
                dest_cool.mkdir()
                with patch.object(fallback, 'execute', return_value=(1, 'HTTP Error 429: Too Many Requests')):
                    rc = fallback.run({
                        **base_spec,
                        'dest': str(dest_cool),
                        'images_only': True,
                        'settings': {
                            'instagram_rapidapi_mode': 'fallback',
                            'instagram_rapidapi_keys': keys_str,
                        },
                    })
                assert rc == 0
                assert seen_keys == ['KEY_WORKING_3'] or all(k == 'KEY_WORKING_3' for k in seen_keys), seen_keys
                assert not list(dest_cool.glob('*.mp4'))
                assert (dest_cool / 'DMB1tfjPjV8_01.png').is_file()

                # 4. Mode 'first': skips gallery-dl completely when RapidAPI succeeds.
                dest_first = root / 'dest_first'
                dest_first.mkdir()
                with patch.object(fallback, 'execute', side_effect=AssertionError('gallery-dl must not run when RapidAPI first succeeds')):
                    rc = fallback.run({
                        **base_spec,
                        'dest': str(dest_first),
                        'settings': {
                            'instagram_rapidapi_mode': 'first',
                            'instagram_rapidapi_keys': keys_str,
                        },
                    })
                assert rc == 0
                assert (dest_first / 'DMB1tfjPjV8_01.mp4').is_file()

                # 5. All keys exhausted: fails cleanly without leaking keys.
                fail_all['value'] = True
                dest_exhaust = root / 'dest_exhaust'
                dest_exhaust.mkdir()
                try:
                    rapidapi.download({
                        **base_spec,
                        'dest': str(dest_exhaust),
                        'settings': {
                            'instagram_rapidapi_mode': 'first',
                            'instagram_rapidapi_keys': 'KEY_EXHAUST_A\nKEY_EXHAUST_B',
                        },
                    })
                    raise AssertionError('Expected quota exhaustion error')
                except ValueError as exc:
                    assert 'KEY_EXHAUST_A' not in str(exc)
                    assert 'KEY_EXHAUST_B' not in str(exc)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    test_settings_validation()
    test_url_eligibility_and_redaction()
    test_end_to_end_rotation_and_modes()
    print('PASS: Instagram RapidAPI settings, rotation, cooldowns, redaction, and fallback modes verified.')
