import json
from test_desk import Fixture
from media import threads_media

class QueuePolicyTests(Fixture):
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
