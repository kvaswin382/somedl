import time
from unittest.mock import patch
from test_desk import Fixture
from server import Desk
import instagram_policy

class SimpleQueues(Fixture):
    def test_upgrade_preserves_jobs_and_files_and_removes_grouping(self):
        with patch('server.validate_url'):
            ids=self.desk.add_jobs({'urls':['https://instagram.com/p/a/','https://threads.com/@a/post/b','https://example.org/c']})['ids']
        self.desk.write('ALTER TABLE jobs ADD COLUMN batch_id TEXT DEFAULT ""')
        self.desk.write('CREATE TABLE batches(id TEXT,paused INTEGER,parallel INTEGER)')
        self.desk.write('INSERT INTO batches VALUES("old",1,0)')
        self.desk.write('UPDATE jobs SET batch_id="old",queue_lane="base"')
        self.desk.update_job(ids[1],status='paused',attempts=3)
        self.desk.update_job(ids[2],status='done',progress=100)
        before={j['id']:j for j in self.desk.rows('SELECT * FROM jobs')}
        saved=self.desk.root/'keep.mp4';saved.write_bytes(b'keep')
        self.desk.write("DELETE FROM settings WHERE key='simple_queues_v249'")
        self.desk.close();self.desk=Desk(self.config)
        for jid,lane in zip(ids,['instagram','threads','base']):
            expected=before[jid];expected.pop('batch_id');expected['queue_lane']=lane
            self.assertEqual(self.desk.job(jid),expected)
        self.assertFalse(self.desk.rows("SELECT name FROM sqlite_master WHERE name='batches'"))
        self.assertEqual(saved.read_bytes(),b'keep')
        self.assertNotIn('batches',self.desk.snapshot())
        self.desk.set_setting('reserve_gib',0)
        try:
            with patch('server.threading.Thread.start'):self.desk.media_tick()
            self.assertEqual(list(self.desk.workers),[ids[0]])
        finally:self.desk.workers.clear()
        self.desk.close();self.desk=Desk(self.config)
        self.assertEqual(self.desk.job(ids[1])['status'],'paused')

    def test_gaps_are_independent_and_expire(self):
        with patch('server.validate_url'):
            ids=self.desk.add_jobs({'urls':['https://instagram.com/p/a/','https://threads.com/@a/post/b','https://example.org/c']})['ids']
        with patch('instagram_policy.random.randint',return_value=120) as rng:
            instagram_policy.finish(self.desk,'instagram')
            rng.assert_called_once()
        try:
            with patch('server.threading.Thread.start'):self.desk.media_tick();self.desk.media_tick()
            self.assertEqual(set(self.desk.workers),set(ids[1:]))
            self.desk.set_setting('instagram_next_start',time.time()-1)
            with patch('server.threading.Thread.start'):self.desk.media_tick()
            self.assertEqual(set(self.desk.workers),set(ids))
        finally:self.desk.workers.clear()

    def test_storage_failure_is_visible(self):
        jid=self.create_job()
        with patch.object(self.desk,'storage',return_value={'ready':False,'reason':'Storage reserve reached'}):self.desk.media_tick()
        self.assertEqual(self.desk.job(jid)['status'],'blocked')
        self.assertEqual(self.desk.job(jid)['detail'],'Storage reserve reached')

    def test_instagram_cooldown_minutes_and_retry_after(self):
        import engine_settings
        self.assertEqual(engine_settings.schema()['instagram_cooldown_minutes'],{'min':1,'max':360,'step':1})
        for value in (1,15,360):
            self.assertEqual(engine_settings.checked({'instagram_cooldown_minutes':value})['instagram_cooldown_minutes'],value)
        for value in (0,361):
            with self.assertRaises(ValueError):engine_settings.checked({'instagram_cooldown_minutes':value})
        self.desk.set_setting('instagram_cooldown_minutes',1)
        with patch('instagram_policy.time.time',return_value=1000):
            instagram_policy.failure(self.desk,'rate_limit','HTTP 429 Retry-After: 0')
            self.assertEqual(self.desk.get_setting('instagram_cooldown_until'),1060)
            instagram_policy.failure(self.desk,'rate_limit','HTTP 429 Retry-After: 7200')
            self.assertEqual(self.desk.get_setting('instagram_cooldown_until'),8200)

    def test_old_long_waits_shorten_and_setting_changes_apply_to_pending_jobs(self):
        jid=self.create_job('https://instagram.com/p/cooling/')
        self.desk.set_setting('instagram_cooldown_hours',6)
        self.desk.set_setting('instagram_cooldown_until',22600)
        self.desk.update_job(jid,status='retry',next_try=22600,last_error='HTTP 429')
        with patch('instagram_policy.time.time',return_value=1000):
            instagram_policy.reconcile_instagram_cooldown(self.desk,migration=True)
            self.assertEqual(self.desk.get_setting('instagram_cooldown_until'),1900)
            self.assertEqual(self.desk.job(jid)['next_try'],1900)
            self.assertIsNone(self.desk.get_setting('instagram_cooldown_hours'))
            self.desk.set_setting('instagram_cooldown_minutes',1)
            instagram_policy.reconcile_instagram_cooldown(self.desk)
            self.assertEqual(self.desk.job(jid)['next_try'],1060)
            self.desk.update_job(jid,next_try=8200,last_error='HTTP 429 Retry-After: 7200')
            self.desk.set_setting('instagram_cooldown_until',8200)
            instagram_policy.reconcile_instagram_cooldown(self.desk)
            self.assertEqual(self.desk.job(jid)['next_try'],8200)
            self.assertEqual(self.desk.get_setting('instagram_cooldown_until'),8200)
