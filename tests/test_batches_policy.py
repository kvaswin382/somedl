import json
import time
from unittest.mock import patch
from test_desk import Fixture
import batches
import instagram_policy
from media import threads_media

class BatchPolicyTests(Fixture):
    def add(self,urls,**kw):
        with patch('server.validate_url'):return self.desk.add_jobs({'urls':urls,'create_batch':True,**kw})['ids']
    def ready(self):return batches.runnable(self.desk,self.desk.rows("SELECT * FROM jobs WHERE status='queued' ORDER BY position"))
    def test_new_batches_sequential_parallel_reorder_and_legacy_unchanged(self):
        first=self.add(['https://example.com/a','https://example.com/b']);second=self.add(['https://example.com/c'])
        a=self.desk.job(first[0])['batch_id'];b=self.desk.job(second[0])['batch_id']
        self.assertEqual(self.desk.job(first[1])['batch_id'],a);self.assertNotEqual(a,b)
        self.assertEqual([j['id'] for j in self.ready()],first)
        batches.action(self.desk,{'id':b,'action':'up'})
        self.assertEqual([j['id'] for j in self.ready()],second)
        batches.action(self.desk,{'id':a,'action':'parallel','value':True})
        self.assertEqual(len(self.ready()),3)
        self.desk.update_job(first[0],batch_id='')
        self.assertEqual(self.desk.job(first[0])['batch_id'],'')
        batches.action(self.desk,{'id':a,'action':'pause'})
        self.assertIn(first[0],[j['id'] for j in self.ready()])
    def test_reorder_skips_deleted_batches(self):
        ids=[self.add(['https://example.com/'+suffix])[0] for suffix in ('first','deleted','last')]
        bids=[self.desk.job(j)['batch_id'] for j in ids]
        batches.action(self.desk,{'id':bids[1],'action':'remove','confirm':True})
        batches.action(self.desk,{'id':bids[2],'action':'up'})
        self.assertEqual([b['id'] for b in batches.snapshot(self.desk)],[bids[2],bids[0]])
    def test_reorder_does_not_interrupt_active_sequential_batch(self):
        a=self.add(['https://example.com/a'])[0];b=self.add(['https://example.com/b'])[0]
        self.desk.workers[a]=object();self.desk.update_job(a,status='running')
        try:
            batches.action(self.desk,{'id':self.desk.job(b)['batch_id'],'action':'up'})
            self.assertEqual(self.ready(),[])
        finally:self.desk.workers.clear()
    def test_pause_resume_remove_confirmation_and_files(self):
        ids=self.add(['https://example.com/a','https://example.com/b']);bid=self.desk.job(ids[0])['batch_id']
        p=self.desk.root/'keep.mp4';p.write_bytes(b'keep')
        batches.action(self.desk,{'id':bid,'action':'pause'})
        self.assertTrue(all(self.desk.job(i)['status']=='paused' for i in ids))
        batches.action(self.desk,{'id':bid,'action':'start'})
        self.assertTrue(all(self.desk.job(i)['status']=='queued' for i in ids))
        with self.assertRaises(ValueError):batches.action(self.desk,{'id':bid,'action':'remove'})
        batches.action(self.desk,{'id':bid,'action':'remove','confirm':True})
        self.assertEqual(p.read_bytes(),b'keep');self.assertFalse(batches.snapshot(self.desk))
    def test_legacy_migration_preserves_queue_fields(self):
        jid=self.add(['https://example.com/old'])[0];self.desk.update_job(jid,batch_id='',attempts=3,status='paused')
        before=self.desk.job(jid)
        batches.initialize(self.desk.db)
        self.assertEqual(self.desk.job(jid),before)
    def test_instagram_story_priority_and_global_cooldown(self):
        a=self.add(['https://www.instagram.com/p/a/'])[0];b=self.add(['https://www.instagram.com/p/b/'])[0]
        self.desk.update_job(b,profile_mode='stories')
        self.assertEqual(self.ready()[0]['id'],b)
        self.desk.set_setting('instagram_next_start',time.time()+300)
        self.assertFalse(instagram_policy.eligible(self.desk,self.desk.job(a)))
        self.assertFalse(instagram_policy.eligible(self.desk,self.desk.job(b)))
        instagram_policy.failure(self.desk,'rate_limit','429 Too Many Requests')
        self.assertFalse(instagram_policy.eligible(self.desk,self.desk.job(b)))
        self.desk.set_setting('instagram_cooldown_until',0)
        instagram_policy.failure(self.desk,'challenge','challenge_required')
        self.assertFalse(instagram_policy.eligible(self.desk,self.desk.job(b)))
    def test_only_one_instagram_worker_across_parallel_batches(self):
        self.add(['https://www.instagram.com/p/a/'],batch_parallel=True)
        self.add(['https://www.instagram.com/p/b/'],batch_parallel=True)
        self.desk.set_setting('simultaneous_downloads',20)
        try:
            with patch('server.threading.Thread') as thread:self.desk.media_tick();self.assertEqual(thread.call_count,1)
        finally:self.desk.workers.clear()
    def test_complete_threads_carousel_wins_over_partial_post(self):
        image=lambda u:{'image_versions2':{'candidates':[{'url':u,'width':100,'height':100}]}}
        docs=[{'code':'wanted',**image('https://cdn/preview.jpg')},{'code':'other',**image('https://cdn/other.jpg')},{'code':'wanted','carousel_media_count':2,'carousel_media':[image('https://cdn/one.jpg'),image('https://cdn/two.jpg')]}]
        raw='<script type="application/json">'+json.dumps(docs)+'</script>'
        self.assertEqual([u for u,e in threads_media(raw,'wanted')],['https://cdn/one.jpg','https://cdn/two.jpg'])
    def test_incomplete_threads_carousel_is_not_success(self):
        raw='<script type="application/json">'+json.dumps({'code':'wanted','carousel_media_count':3,'carousel_media':[{'image_versions2':{'candidates':[{'url':'https://cdn/one','width':1,'height':1}]}}]})+'</script>'
        with self.assertRaises(ValueError):threads_media(raw,'wanted')

    def test_page_markup_is_balanced(self):
        from html.parser import HTMLParser
        from pathlib import Path
        class Markup(HTMLParser):
            def __init__(self):super().__init__();self.stack=[];self.errors=[]
            def handle_starttag(self,tag,attrs):
                if tag not in {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}:self.stack.append(tag)
            def handle_endtag(self,tag):
                if not self.stack or self.stack[-1]!=tag:self.errors.append((self.getpos(),tag))
                else:self.stack.pop()
        page=Markup();page.feed((Path(__file__).resolve().parents[1]/'static/index.html').read_text())
        self.assertEqual(page.errors,[]);self.assertEqual(page.stack,[])

    def test_individual_default_and_optional_named_batch_details(self):
        jobs=self.desk.add_jobs({'urls':['https://example.com/individual']})['ids']
        self.assertEqual(self.desk.job(jobs[0])['batch_id'],'')
        ids=self.add(['https://www.instagram.com/p/test/'],folder='Instagram/custom',filename='photo',batch_name='')
        bid=self.desk.job(ids[0])['batch_id'];detail=batches.details(self.desk,bid)
        self.assertTrue(detail['name'].startswith('Instagram · '))
        self.assertTrue(detail['jobs'][0]['destination'].endswith('Instagram/custom'))
        self.assertEqual(detail['jobs'][0]['filename'],'photo')
        self.assertNotIn('telegram_bot_token',str(detail))
        self.assertEqual(len(batches.snapshot(self.desk)),1)
    def test_automatic_names_are_unique_in_same_minute(self):
        a=self.add(['https://example.com/one']);b=self.add(['https://example.com/two'])
        names=[r['name'] for r in batches.snapshot(self.desk)]
        self.assertEqual(len(set(names)),2);self.assertTrue(names[1].endswith('(2)'))
