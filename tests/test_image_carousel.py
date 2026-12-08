from test_desk import Fixture
import instagram_browser as ig

class ImageCarouselTests(Fixture):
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
