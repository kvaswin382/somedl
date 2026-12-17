import io
import json
import threading
from unittest.mock import patch
from test_desk import Fixture
import cleaner
import facebook_profile
import instagram_policy
import maintenance
import media
import notifications
import ytdlp_plugins


class V3UpgradesTests(Fixture):
    def test_threads_carousel_and_for_prefix_and_dash(self):
        payload = {
            'code': 'abc123',
            'carousel_media_count': 2,
            'carousel_media': [
                {'image_versions2': {'candidates': [{'url': 'https://cdn.example/one.jpg', 'width': 1080, 'height': 1080}]}},
                {'video_versions': [{'url': 'https://cdn.example/two.mp4', 'width': 720, 'height': 1280}]},
            ],
        }
        raw = '<script type="application/json">for (;;);' + json.dumps(payload) + '</script>'
        items = media.threads_media_items(raw, 'abc123')
        self.assertEqual(items[0]['url'], 'https://cdn.example/one.jpg')
        self.assertEqual(items[0]['ext'], 'jpg')
        self.assertEqual(items[1]['url'], 'https://cdn.example/two.mp4')
        self.assertEqual(items[1]['ext'], 'mp4')
        self.assertEqual(media.threads_media(raw, 'abc123'), [('https://cdn.example/one.jpg', 'jpg'), ('https://cdn.example/two.mp4', 'mp4')])

    def test_threads_dash_manifest_and_video_thumbnail_guard(self):
        mpd = '<MPD><Period><AdaptationSet mimeType="video/mp4"><Representation width="720" height="1280" bandwidth="1500000"><BaseURL>https://cdn.example/v720.mp4</BaseURL></Representation></AdaptationSet><AdaptationSet mimeType="audio/mp4"><Representation bandwidth="128000"><BaseURL>https://cdn.example/a.m4a</BaseURL></Representation></AdaptationSet></Period></MPD>'
        post = {'code': 'vidonly', 'media_type': 2, 'video_dash_manifest': mpd, 'image_versions2': {'candidates': [{'url': 'https://cdn.example/thumb.jpg', 'width': 1080, 'height': 1920}]}}
        raw = '<script type="application/json">' + json.dumps(post) + '</script>'
        items = media.threads_media_items(raw, 'vidonly')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['url'], 'https://cdn.example/v720.mp4')
        self.assertEqual(items[0]['audio_url'], 'https://cdn.example/a.m4a')

    def test_facebook_photos_extraction(self):
        doc = 'for (;;);' + json.dumps({
            'data': {
                'post_id': 'xyz123',
                'attachments': [{
                    'all_subattachments': {'nodes': [
                        {'media': {'image': {'uri': 'https://scontent.xx.fbcdn.net/photo1.jpg', 'width': 1200, 'height': 900}}},
                        {'media': {'full_res_image': {'uri': 'https://scontent.xx.fbcdn.net/photo2.jpg', 'width': 1400, 'height': 1000}}},
                    ]}
                }]
            }
        })
        urls = facebook_profile.facebook_photos([doc], 'https://www.facebook.com/user/posts/xyz123')
        self.assertEqual(urls, ['https://scontent.xx.fbcdn.net/photo1.jpg', 'https://scontent.xx.fbcdn.net/photo2.jpg'])

        styled_doc = {
            'data': {
                'id': 'pfbidStyled1',
                'attachments': [{'styles': {'attachment': {'all_subattachments': {'nodes': [
                    {'media': {'viewer_image': {'uri': 'https://scontent.xx.fbcdn.net/s1.jpg', 'width': 800, 'height': 600}}},
                ]}}}}],
            }
        }
        self.assertEqual(facebook_profile.facebook_photos([styled_doc], 'https://www.facebook.com/user/posts/pfbidStyled1'), ['https://scontent.xx.fbcdn.net/s1.jpg'])

    def test_plugin_indeterminate_progress_and_ytdlp_fallback(self):
        jid = self.desk.add_jobs({'urls': ['https://example.com/plugin-video']})['ids'][0]
        self.desk.update_job(jid, status='running', progress=None)
        self.desk.consume(io.BytesIO(b'ZEDBYTES 1048576\n'), jid)
        snap = next(j for j in self.desk.snapshot()['jobs'] if j['id'] == jid)
        self.assertTrue(snap.get('progress_unknown'))
        self.assertEqual(snap.get('bytes'), 1048576)

        self.desk.consume(io.BytesIO(b'[download]  42.5% of   10.00MiB at    1.00MiB/s ETA 00:05\n'), jid)
        snap2 = next(j for j in self.desk.snapshot()['jobs'] if j['id'] == jid)
        self.assertAlmostEqual(snap2.get('progress'), 42.5, places=1)
        self.assertFalse(snap2.get('progress_unknown'))

    def test_notifications_html_and_critical_alerts(self):
        settings = {'telegram_bot_token': '123:secret', 'telegram_chat_id': '-1001', 'telegram_admin_id': '42', 'telegram_pin_critical': True}
        resp = lambda *a, **k: io.BytesIO(json.dumps({'ok': True, 'result': {'message_id': 9}}).encode())
        with patch('notifications.urllib.request.urlopen', side_effect=resp) as req:
            msg = notifications.format_cleaner_alert('duplicates', 50, 4)
            res = notifications.send(settings, msg, html=True)
        self.assertTrue(res['ok'])
        calls = [(c.args[0].full_url.rsplit('/', 1)[1], json.loads(c.args[0].data)) for c in req.call_args_list]
        self.assertEqual(calls[0][0], 'sendMessage')
        self.assertEqual(calls[0][1]['parse_mode'], 'HTML')
        self.assertEqual(len(calls), 1)

        msg = instagram_policy.failure(self.desk, 'challenge', 'challenge_required', 'instagram')
        self.assertIn('verification required', msg)
        alert, photo = self.desk.critical_notices.get_nowait()
        self.assertIsNone(photo)
        self.assertIn('verification required', alert)

    def test_cleaner_dates_sort_and_cache_inspect(self):
        a = self.desk.root / 'FolderA' / 'alpha.mp4'
        b = self.desk.root / 'FolderB' / 'beta.mp4'
        a.parent.mkdir(parents=True)
        b.parent.mkdir(parents=True)
        a.write_bytes(b'x' * (200 * 1024))
        b.write_bytes(b'x' * (200 * 1024))
        scan = cleaner.scan(self.desk, {'cancel': threading.Event(), 'bytes': 0, 'detail': ''}, 'duplicates')
        self.desk.tasks.jobs['dup'] = {'id': 'dup', 'kind': 'cleaner-duplicates', 'status': 'done', 'result': scan}
        res = cleaner.result(self.desk, 'dup', 100, 0, sort='name', q='alpha')
        self.assertEqual(len(res['entries']), 2)
        self.assertRegex(res['entries'][0]['created_label'], r'^\d{2} [A-Z][a-z]{2} \d{2}$')

        jid = self.desk.add_jobs({'urls': ['https://example.com/orphan']})['ids'][0]
        stage = self.desk.staging(jid)
        (stage / '.browser-error.jpg').write_bytes(b'\xff\xd8\xff\xd9')
        (stage / 'partial.part').write_bytes(b'12345')
        self.desk.update_job(jid, status='cancelled')
        inv = maintenance.inspect_cache(self.desk)
        self.assertEqual(inv['safe_count'], 1)
        self.assertEqual(inv['incomplete_count'], 1)
        raw, mime, name = maintenance.preview_cache_file(self.desk, 'incomplete', '.browser-error.jpg', stage=jid)
        self.assertEqual(mime, 'image/jpeg')
        with self.assertRaises(ValueError):
            maintenance.preview_cache_file(self.desk, 'incomplete', 'partial.part', stage=jid)

    def test_plugin_inspect_and_domain_match(self):
        uploaded = ytdlp_plugins.manage(self.desk.state, {
            'action': 'upload', 'name': 'sample_ie.py', 'source': 'class X: pass\n', 'domains': 'example.org',
        })
        pid = uploaded['plugins'][0]['id']
        inspected = ytdlp_plugins.manage(self.desk.state, {'action': 'inspect', 'id': pid})
        self.assertEqual(inspected['source'], 'class X: pass\n')
        matched = ytdlp_plugins.manage(self.desk.state, {'action': 'match', 'url': 'https://cdn.example.org/watch/1'})
        self.assertEqual(len(matched['matched']), 1)
        missed = ytdlp_plugins.manage(self.desk.state, {'action': 'match', 'url': 'https://other.net/watch/1'})
        self.assertEqual(len(missed['matched']), 0)
