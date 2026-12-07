from unittest.mock import patch
from test_desk import Fixture
import batches
import instagram_browser as ig

class BatchHistoryTests(Fixture):
    def test_finished_requires_every_item_and_publication_cleanup(self):
        with patch('server.validate_url'):
            ids=self.desk.add_jobs({'urls':['https://example.org/a','https://example.org/b'],'create_batch':True})['ids']
        bid=self.desk.job(ids[0])['batch_id']
        for status in ('queued','retry','error','paused','cancelled','running'):
            self.desk.update_job(ids[0],status='done');self.desk.update_job(ids[1],status=status)
            self.assertFalse(batches.snapshot(self.desk)[0]['finished'],status)
        self.desk.update_job(ids[1],status='done')
        self.desk.workers[ids[1]]=object()
        try:self.assertFalse(batches.snapshot(self.desk)[0]['finished'])
        finally:self.desk.workers.clear()
        self.desk.write('INSERT INTO published VALUES(?,?,?,?,?)',(ids[1],'part','file','signature',0))
        self.assertFalse(batches.snapshot(self.desk)[0]['finished'])
        self.desk.write('UPDATE published SET complete=1')
        self.assertTrue(batches.snapshot(self.desk)[0]['finished'])
        self.assertEqual(len(batches.details(self.desk,bid)['jobs']),2)
        self.assertEqual(len(self.desk.snapshot()['jobs']),2)
        for action in ('pause','start','parallel','up','down'):
            with self.assertRaisesRegex(ValueError,'finished'):batches.action(self.desk,{'id':bid,'action':action})

    def test_image_only_carousel_does_not_require_video_bytes(self):
        node={'shortcode':'Mixed','media_type':8,'carousel_media_count':2,'carousel_media':[
            {'media_type':1,'image_versions2':{'candidates':[{'url':'https://cdn.example/photo.jpg','height':1080,'width':1080}]}},
            {'media_type':2,'image_versions2':{'candidates':[{'url':'https://cdn.example/poster.jpg'}]}}]}
        selection=ig.Selection({'kind':'post','code':'Mixed'},images_only=True)
        selection.ingest(node)
        self.assertTrue(selection.complete)
        self.assertEqual([i['url'] for i in selection.result()],['https://cdn.example/photo.jpg'])
        normal=ig.Selection({'kind':'post','code':'Mixed'})
        normal.ingest(node)
        with self.assertRaisesRegex(ValueError,'full video'):normal.result()
