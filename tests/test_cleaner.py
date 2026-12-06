import threading
import time
from unittest.mock import patch
from test_desk import Fixture
import cleaner
import batches
import instagram_policy

class CleanerTests(Fixture):
    def job(self):return {'cancel':threading.Event(),'bytes':0,'detail':''}
    def test_recursive_large_scan_hidden_and_thresholds(self):
        p=self.desk.root/'nested'/'deeper';p.mkdir(parents=True)
        for name,mb in [('big',201),('smaller',101),('boundary',100)]:
            with (p/name).open('wb') as f:f.truncate(mb*1024**2)
        (p/'.hidden').write_bytes(b'hidden')
        result=cleaner.scan(self.desk,self.job(),'large')
        self.assertEqual([r['path'].split('/')[-1] for r in result['entries']],['big','smaller'])
        self.desk.tasks.jobs['scan']={'id':'scan','kind':'cleaner-large','status':'done','result':result}
        self.assertEqual(cleaner.result(self.desk,'scan',200)['total'],1)
        with self.assertRaises(ValueError):cleaner.result(self.desk,'scan',600)
    def test_duplicate_delete_keeps_one_and_rechecks(self):
        for name in ('a.jpg','b.jpg','c.jpg'):(self.desk.root/name).write_bytes(b'identical')
        result=cleaner.scan(self.desk,self.job(),'duplicates')
        self.desk.tasks.jobs['scan']={'kind':'cleaner-duplicates','status':'done','result':result}
        with self.assertRaises(ValueError):cleaner.remove(self.desk,{'scan':'scan','confirm':True,'paths':['a.jpg','b.jpg','c.jpg']})
        with patch('fileops.torrent_paths',return_value=[]):
            r=cleaner.remove(self.desk,{'scan':'scan','confirm':True,'paths':['b.jpg','c.jpg']},self.job())
        self.assertEqual(r['removed'],2);self.assertEqual((self.desk.root/'a.jpg').read_bytes(),b'identical')
    def test_changed_duplicate_and_unconfirmed_delete_preserved(self):
        for name in ('a','b'):(self.desk.root/name).write_bytes(b'identical')
        result=cleaner.scan(self.desk,self.job(),'duplicates')
        self.desk.tasks.jobs['scan']={'kind':'cleaner-duplicates','status':'done','result':result}
        with self.assertRaises(ValueError):cleaner.remove(self.desk,{'scan':'scan','paths':['a']})
        (self.desk.root/'b').write_bytes(b'changed')
        with self.assertRaises(ValueError):cleaner.remove(self.desk,{'scan':'scan','confirm':True,'paths':['a']})
        self.assertTrue((self.desk.root/'a').exists())
    def test_torrent_exact_common_parent_and_single_file(self):
        base=self.desk.root/'Torrents';(base/'Actual Name'/'sub').mkdir(parents=True)
        torrent={'downloadDir':str(base),'name':'Unrelated display name','files':[{'name':'Actual Name/sub/a'},{'name':'Actual Name/b'}]}
        self.assertEqual(cleaner.torrent_folder(self.desk,torrent),'Torrents/Actual Name')
        torrent['files']=[{'name':'video.mp4'}]
        self.assertEqual(cleaner.torrent_folder(self.desk,torrent),'Torrents')
        torrent['files']=[{'name':'../../escape'}]
        with self.assertRaises(ValueError):cleaner.torrent_folder(self.desk,torrent)
    def test_directory_sizes_are_queued_and_cached(self):
        (self.desk.root/'a'/'sub').mkdir(parents=True);(self.desk.root/'a'/'sub'/'data').write_bytes(b'12345')
        sizes,pending,error=cleaner.directory_sizes(self.desk,self.desk.root);self.assertTrue(pending)
        key,work=self.desk.tasks.pending.pop();job=self.desk.tasks.jobs[key]
        job.update(status='done',result=work(job))
        sizes,pending,error=cleaner.directory_sizes(self.desk,self.desk.root)
        self.assertEqual(sizes,{'a':5});self.assertFalse(pending)
    def test_threads_serial_across_batches_and_global_limit(self):
        with patch('server.validate_url'):
            a=self.desk.add_jobs({'urls':['https://www.threads.com/@a/post/a','https://www.threads.com/@a/post/b'],'create_batch':True,'batch_parallel':True})['ids']
            b=self.desk.add_jobs({'urls':['https://example.org/a','https://example.org/b'],'create_batch':True,'batch_parallel':True})['ids']
        self.desk.set_setting('simultaneous_downloads',2)
        try:
            with patch('server.threading.Thread.start'):self.desk.media_tick()
            self.assertEqual(len(self.desk.workers),3)
            self.assertEqual(len(set(a)&set(self.desk.workers)),1)
            self.assertEqual(len(set(b)&set(self.desk.workers)),2)
        finally:self.desk.workers.clear()
        instagram_policy.failure(self.desk,'rate_limit','429',platform='threads')
        self.assertFalse(instagram_policy.eligible(self.desk,self.desk.job(a[0]),'threads'))
        self.assertTrue(instagram_policy.eligible(self.desk,{}))

    def test_new_scan_replaces_old_results_and_deduplicates_pending(self):
        self.desk.tasks.jobs['old']={'kind':'cleaner-large','status':'done','result':{'entries':[]}}
        first=cleaner.start(self.desk,'large')
        self.assertNotIn('old',self.desk.tasks.jobs)
        self.assertEqual(cleaner.start(self.desk,'large'),first)

    def test_server_retry_after_is_not_shortened(self):
        before=time.time()
        instagram_policy.failure(self.desk,'rate_limit','HTTP 429 Retry-After: 28800',platform='threads')
        self.assertGreaterEqual(self.desk.get_setting('threads_cooldown_until'),before+28800)
