import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch
from test_desk import Fixture
from server import APIError
import instagram_policy
import ytdlp_plugins as plugins


class SocialQueueTests(Fixture):
    def add(self, urls, **options):
        with patch('server.validate_url'):
            return self.desk.add_jobs(dict(urls=urls, **options))['ids']

    def test_three_lanes_parallel_batches_and_repeated_ticks(self):
        ids=self.add(['https://example.org/a','https://example.org/b',
                      'https://instagram.com/p/a/','https://instagram.com/p/b/',
                      'https://threads.com/@a/post/a','https://threads.com/@a/post/b'],
                     create_batch=True,batch_parallel=True)
        self.desk.set_setting('simultaneous_downloads',2)
        try:
            with patch('server.threading.Thread.start'):
                self.desk.media_tick();self.desk.media_tick()
            lanes=[self.desk.job(j)['queue_lane'] for j in self.desk.workers]
            self.assertEqual(sorted(lanes),['base','base','instagram','threads'])
            self.desk.set_setting('simultaneous_downloads',1)
            with patch.object(self.desk,'job_action') as action:self.desk.enforce_media_limit()
            self.assertTrue(all(self.desk.job(c.args[0])['queue_lane']=='base' for c in action.call_args_list))
        finally:self.desk.workers.clear()

    def test_legacy_social_does_not_overlap_new_lane(self):
        old,new=self.add(['https://instagram.com/p/old/','https://instagram.com/p/new/'])
        self.desk.update_job(old,queue_lane='base',status='running')
        self.desk.workers[old]=object()
        try:
            with patch('server.threading.Thread.start') as start:self.desk.media_tick()
            start.assert_not_called()
            self.assertEqual(self.desk.job(old)['queue_lane'],'base')
        finally:self.desk.workers.clear()

    def test_lane_actions_and_gap(self):
        a,b=self.add(['https://instagram.com/p/a/','https://threads.com/@a/post/b'])
        self.desk.queue_bulk_action('pause-waiting',{'lane':'instagram'})
        self.assertEqual(self.desk.job(a)['status'],'paused')
        self.assertEqual(self.desk.job(b)['status'],'queued')
        self.desk.set_setting('threads_next_start',time.time()+200)
        with patch('server.threading.Thread.start') as start:self.desk.media_tick()
        start.assert_not_called()
        self.desk.set_setting('threads_next_start',0)
        try:
            with patch('server.threading.Thread.start'):self.desk.media_tick()
            self.assertEqual(list(self.desk.workers),[b])
        finally:self.desk.workers.clear()

    def test_500_urls_and_501_rejected(self):
        self.assertEqual(len(self.add(['https://example.org/'+str(i) for i in range(500)])),500)
        with self.assertRaises(APIError):self.add(['https://example.org/'+str(i) for i in range(501)])

    def test_retry_after_zero_and_legacy_cooldown_migration(self):
        jid=self.add(['https://threads.com/share/abc'])[0]
        old=time.time()+21600
        self.desk.set_setting('threads_cooldown_until',old)
        self.desk.update_job(jid,status='retry',next_try=old,last_error='HTTP 429 Retry-After: 0')
        instagram_policy.migrate_threads_cooldown(self.desk)
        self.assertLess(self.desk.job(jid)['next_try'],time.time()+901)
        self.assertEqual(self.desk.job(jid)['queue_lane'],'threads')
        instagram_policy.failure(self.desk,'rate_limit','HTTP 429 Retry-After: 3600','threads')
        self.assertGreater(self.desk.get_setting('threads_cooldown_until'),time.time()+3599)


class PluginTests(Fixture):
    def upload(self,source='raise RuntimeError("must never execute in server")',**kw):
        return plugins.manage(self.desk.state,dict(action='upload',name='fixture.py',source=source,domains='example.org',**kw))['plugins'][0]

    def test_disabled_domain_scoping_and_snapshot(self):
        item=self.upload();dest=self.base/'job';dest.mkdir()
        self.assertEqual(plugins.arguments(self.desk.state,'https://example.org/a',dest),['--no-plugin-dirs'])
        plugins.manage(self.desk.state,dict(action='update',id=item['id'],enabled=True))
        self.assertEqual(plugins.arguments(self.desk.state,'https://notexample.org/a',dest),['--no-plugin-dirs'])
        args=plugins.arguments(self.desk.state,'https://www.example.org/a',dest)
        self.assertIn('--plugin-dirs',args)
        copied=list((dest/'.yt-plugins').rglob('fixture.py'))[0]
        plugins.manage(self.desk.state,dict(action='delete',id=item['id'],confirm=True))
        self.assertTrue(copied.exists())

    def test_real_ytdlp_plugin_discovery(self):
        item=self.upload(source='from yt_dlp.extractor.common import InfoExtractor\nclass ZedFixtureIE(InfoExtractor):\n    IE_NAME="zed-fixture"\n    _VALID_URL=r"https://example.org/(?P<id>.+)"\n    def _real_extract(self,url):\n        return {"id":"fixture","title":"Fixture","url":"https://example.org/video.mp4"}\n')
        plugins.manage(self.desk.state,dict(action='update',id=item['id'],enabled=True))
        dest=self.base/'job';dest.mkdir()
        args=plugins.arguments(self.desk.state,'https://example.org/a',dest)
        result=subprocess.run([sys.executable,'-m','yt_dlp',*args,'--skip-download','--dump-json','https://example.org/a'],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['extractor'],'zed-fixture')

    def test_invalid_uploads_never_write(self):
        for name,source,domain in [('../evil.py','pass','example.org'),('evil.zip','pass','example.org'),('ok.py','invalid syntax :','example.org'),('ok.py','pass','https://example.org')]:
            with self.subTest(name=name,source=source,domain=domain),self.assertRaises((ValueError,SyntaxError)):
                plugins.manage(self.desk.state,dict(action='upload',name=name,source=source,domains=domain))
        self.assertEqual(plugins.records(self.desk.state),[])
