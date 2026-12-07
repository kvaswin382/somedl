import unittest
from unittest.mock import patch
from test_desk import Fixture
import browser_capture
import page_media
import instagram_policy

class QualityRegression(unittest.TestCase):
    def test_low_manifest_does_not_override_4k_same_player(self):
        low=dict(url='https://cdn.test/144p.m3u8',kind='manifest',height=144,dom=True,group='player')
        high=dict(url='https://cdn.test/2160p.mp4',kind='video',height=2160,dom=True,group='player')
        for choose in (page_media.choose,lambda items:browser_capture.select(items,{low['url']})):
            self.assertEqual(choose([low,high])['height'],2160)
        self.assertEqual(browser_capture.select([low,high],set(),'720')['height'],144)
    def test_resolution_sort_overrides_extractor_preference(self):
        import yt_dlp
        formats=[dict(format_id='low',url='https://cdn.test/low.mp4',height=144,preference=10),dict(format_id='high',url='https://cdn.test/high.mp4',height=2160,preference=-1)]
        with yt_dlp.YoutubeDL({'quiet':True,'format_sort':['res','fps','vcodec:h264','vbr','abr'],'format_sort_force':True}) as ydl:
            info={'formats':formats};ydl.sort_formats(info)
        self.assertEqual(formats[-1]['height'],2160)
    def test_url_resolution_parsed_when_height_missing(self):
        parser=page_media.PlayerHTML('https://example.org')
        parser.add('https://cdn.test/2160p.mp4',1)
        self.assertEqual(parser.media[0]['height'],2160)

class QueueRegression(Fixture):
    def test_queued_items_never_truncated_by_snapshot(self):
        with patch('server.validate_url'):
            ids=[]
            for n in range(3):ids+=self.desk.add_jobs({'urls':['https://example.org/%s/%s'%(n,i) for i in range(300)]})['ids']
        self.assertEqual({j['id'] for j in self.desk.snapshot()['jobs']},set(ids))
    def test_generic_challenge_word_does_not_hold_platform(self):
        self.assertIsNone(instagram_policy.failure(self.desk,'transient','No challenge detected, video omitted'))
        self.assertFalse(self.desk.get_setting('instagram_review_required',False))
        instagram_policy.failure(self.desk,'challenge','checkpoint_required')
        self.assertTrue(self.desk.get_setting('instagram_review_required',False))

    def test_instagram_rate_limit_retries_and_cleanup_survives_pacing_failure(self):
        import sys
        with patch('server.validate_url'):
            jid=self.desk.add_jobs({'urls':['https://instagram.com/p/test/']})['ids'][0]
        prefs=self.desk.platform_settings();prefs['instagram']['require_cookies']=False;self.desk.set_setting('platforms',prefs)
        self.desk.update_job(jid,layout=1)
        self.desk.workers[jid]=object()
        command=[sys.executable,'-c',"print('HTTP 429 Too Many Requests');raise SystemExit(1)"]
        with patch('server.validate_url'),patch('server.build_command',return_value=command),patch('instagram_policy.finish',side_effect=OSError('disk error')):
            self.desk.run_job(self.desk.job(jid))
        self.assertEqual(self.desk.job(jid)['status'],'retry')
        self.assertGreaterEqual(self.desk.job(jid)['next_try'],self.desk.get_setting('instagram_cooldown_until'))
        self.assertNotIn(jid,self.desk.workers)
