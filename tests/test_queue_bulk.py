from unittest.mock import patch
from test_desk import Fixture
from server import APIError

class BulkQueueTests(Fixture):
    def prepare(self):
        states=['running','queued','retry','blocked','paused','error','done','cancelled']
        with patch('server.validate_url'):
            jobs={s:self.create_job('https://example.com/'+s) for s in states}
        for s,jid in jobs.items():self.desk.update_job(jid,status=s,attempts=3)
        return jobs

    def test_pause_only_active_preserves_attempts_and_does_not_hold_queue(self):
        jobs=self.prepare()
        result=self.desk.queue_bulk_action('pause-all',{})
        self.assertEqual(result['count'],1)
        for status,jid in jobs.items():
            self.assertEqual(self.desk.job(jid)['status'],'paused' if status=='running' else status)
            self.assertEqual(self.desk.job(jid)['attempts'],3)
        self.assertFalse(self.desk.get_setting('hold',False))

    def test_clear_requires_confirmation_and_keeps_files_and_other_states(self):
        jobs=self.prepare()
        for state in ('queued','blocked'):self.desk.update_job(jobs[state],attempts=0)
        file=self.desk.root/'keep.mp4';file.write_bytes(b'keep')
        with self.assertRaises(APIError):self.desk.queue_bulk_action('clear-waiting',{})
        self.assertEqual(len(self.desk.rows('SELECT id FROM jobs')),8)
        result=self.desk.queue_bulk_action('clear-waiting',{'confirm':True})
        self.assertEqual(result['count'],2)
        remaining={r['status'] for r in self.desk.rows('SELECT status FROM jobs')}
        self.assertEqual(remaining,{'running','error','done','cancelled','retry','paused'})
        self.assertEqual(file.read_bytes(),b'keep')
        self.assertEqual(self.desk.queue_bulk_action('clear-waiting',{'confirm':True})['count'],0)

    def test_stopping_worker_uses_deferred_removal(self):
        jobs=self.prepare();jid=jobs['paused'];self.desk.workers[jid]=object()
        try:
            self.desk.selected_queue_action({'action':'remove','ids':[jid],'confirm':True})
            job=self.desk.job(jid)
            self.assertEqual(job['remove_requested'],1)
            self.assertEqual(job['status'],'cancelled')
        finally:self.desk.workers.clear()

    def test_start_only_paused_preserves_partial_files_attempts_and_hold(self):
        jobs=self.prepare();self.desk.set_setting('hold',True)
        file=self.desk.root/'partial.part';file.write_bytes(b'partial')
        result=self.desk.queue_bulk_action('start-all',{})
        self.assertEqual(result['count'],1);self.assertTrue(result['held'])
        for status,jid in jobs.items():
            self.assertEqual(self.desk.job(jid)['status'],'queued' if status=='paused' else status)
            self.assertEqual(self.desk.job(jid)['attempts'],3)
        self.assertEqual(file.read_bytes(),b'partial')

    def test_start_skips_paused_worker_still_stopping(self):
        jobs=self.prepare();self.desk.workers[jobs['paused']]=object()
        try:
            result=self.desk.queue_bulk_action('start-all',{})
            self.assertEqual(result['count'],0);self.assertEqual(result['skipped'],1)
            self.assertEqual(self.desk.job(jobs['paused'])['status'],'paused')
        finally:self.desk.workers.clear()

    def test_selected_actions_only_touch_eligible_selected_entries(self):
        jobs=self.prepare()
        result=self.desk.selected_queue_action({'action':'pause','ids':[jobs['running'],jobs['running'],jobs['done'],'missing']})
        self.assertEqual((result['count'],result['skipped']),(1,2))
        self.assertEqual(self.desk.job(jobs['queued'])['status'],'queued')
        self.assertEqual(self.desk.job(jobs['done'])['status'],'done')
        self.desk.set_setting('hold',True)
        result=self.desk.selected_queue_action({'action':'start','ids':[jobs['running'],jobs['paused'],jobs['error']]})
        self.assertEqual((result['count'],result['skipped']),(2,1));self.assertTrue(result['held'])
        self.assertEqual(self.desk.job(jobs['paused'])['attempts'],3)
        self.assertEqual(self.desk.job(jobs['error'])['status'],'error')

    def test_selected_retry_is_fresh_and_skips_stopping_worker(self):
        jobs=self.prepare();self.desk.workers[jobs['retry']]=object()
        try:
            result=self.desk.selected_queue_action({'action':'retry','ids':[jobs['error'],jobs['retry'],jobs['done']]})
            self.assertEqual((result['count'],result['skipped']),(1,2))
            self.assertEqual(self.desk.job(jobs['error'])['restart_pending'],1)
            self.assertEqual(self.desk.job(jobs['error'])['attempts'],3)
        finally:self.desk.workers.clear()

    def test_selected_remove_confirmation_and_files(self):
        jobs=self.prepare();file=self.desk.root/'keep.mp4';file.write_bytes(b'keep')
        data={'action':'remove','ids':[jobs['done'],jobs['paused']]}
        with self.assertRaises(APIError):self.desk.selected_queue_action(data)
        data['confirm']=True
        self.assertEqual(self.desk.selected_queue_action(data)['count'],2)
        self.assertEqual(len(self.desk.rows('SELECT id FROM jobs')),6)
        self.assertEqual(file.read_bytes(),b'keep')

    def test_selected_validation_before_any_mutation(self):
        jobs=self.prepare()
        for ids in (None,[],[jobs['running'],123],['x']*501):
            with self.assertRaises(APIError):self.desk.selected_queue_action({'action':'pause','ids':ids})
        self.assertEqual(self.desk.job(jobs['running'])['status'],'running')
        with self.assertRaises(APIError):self.desk.selected_queue_action({'action':'oops','ids':[jobs['running']]})

    def test_selected_priority_does_not_resume_paused(self):
        jobs=self.prepare();old=self.desk.job(jobs['paused'])['position']
        result=self.desk.selected_queue_action({'action':'first','ids':[jobs['paused'],jobs['done']]})
        self.assertEqual((result['count'],result['skipped']),(1,1))
        self.assertEqual(self.desk.job(jobs['paused'])['status'],'paused')
        self.assertLess(self.desk.job(jobs['paused'])['position'],old)
