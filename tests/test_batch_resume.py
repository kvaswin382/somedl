from unittest.mock import patch
from test_desk import Fixture
import batches

class BatchResume(Fixture):
    def create_batch(self):
        with patch('server.validate_url'):
            ids=self.desk.add_jobs({'urls':['https://instagram.com/p/a/','https://instagram.com/p/b/'],'create_batch':True})['ids']
        bid=self.desk.job(ids[0])['batch_id']
        batches.action(self.desk,{'id':bid,'action':'pause'})
        return ids,bid
    def test_individual_start_preserves_paused_sibling(self):
        ids,bid=self.create_batch()
        self.desk.job_action(ids[0],'resume')
        self.assertFalse(self.desk.rows('SELECT paused FROM batches WHERE id=?',(bid,))[0]['paused'])
        self.assertEqual(self.desk.job(ids[1])['status'],'paused')
        try:
            with patch('server.threading.Thread.start'):self.desk.media_tick()
            self.assertEqual(list(self.desk.workers),[ids[0]])
        finally:self.desk.workers.clear()
    def test_repair_old_queued_child_only(self):
        ids,bid=self.create_batch()
        self.desk.update_job(ids[0],status='queued')
        try:
            with patch('server.threading.Thread.start'):self.desk.media_tick()
            self.assertEqual(list(self.desk.workers),[ids[0]])
            self.assertEqual(self.desk.job(ids[1])['status'],'paused')
        finally:self.desk.workers.clear()
    def test_intentionally_paused_batch_stays_paused(self):
        ids,bid=self.create_batch()
        with patch('server.threading.Thread.start') as start:self.desk.media_tick()
        start.assert_not_called()
        self.assertTrue(self.desk.rows('SELECT paused FROM batches WHERE id=?',(bid,))[0]['paused'])
    def test_storage_failure_is_visible(self):
        jid=self.create_job()
        with patch.object(self.desk,'storage',return_value={'ready':False,'reason':'Storage reserve reached'}):self.desk.media_tick()
        self.assertEqual(self.desk.job(jid)['status'],'blocked')
        self.assertEqual(self.desk.job(jid)['detail'],'Storage reserve reached')
