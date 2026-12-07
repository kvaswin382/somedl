import json
import unittest
from pathlib import Path
from unittest.mock import patch
from test_desk import Fixture
from media import instagram_ytdlp, build_command
from gallery_dl.downloader.ytdl import YoutubeDLDownloader
from yt_dlp import YoutubeDL

MPD='''<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" mediaPresentationDuration="PT1S" type="static"><Period>
<AdaptationSet mimeType="video/mp4" codecs="avc1.640028">
<Representation id="low" width="1280" height="720" bandwidth="500000"><BaseURL>https://cdn.example/low.mp4</BaseURL></Representation>
<Representation id="high" width="1920" height="1080" bandwidth="1500000"><BaseURL>https://cdn.example/high.mp4</BaseURL></Representation>
<Representation id="best" width="1920" height="1080" bandwidth="3000000"><BaseURL>https://cdn.example/best.mp4</BaseURL></Representation>
</AdaptationSet><AdaptationSet mimeType="audio/mp4" codecs="mp4a.40.2"><Representation id="audio" bandwidth="128000" audioSamplingRate="48000"><BaseURL>https://cdn.example/audio.m4a</BaseURL></Representation></AdaptationSet>
</Period></MPD>'''

class DashSelection(unittest.TestCase):
    def test_gallery_uses_real_ytdlp_to_select_highest_video_and_audio(self):
        downloader=YoutubeDLDownloader.__new__(YoutubeDLDownloader)
        for quality,expected in [('best','best'),('720','low')]:
            with self.subTest(quality=quality),YoutubeDL({**instagram_ytdlp(quality)['options'],'quiet':True,'cachedir':False}) as ydl:
                result=downloader._extract_manifest(ydl,'https://cdn.example/post.mpd',{'_ytdl_manifest':'dash','_ytdl_manifest_data':MPD})
                selected=result['requested_formats']
                self.assertEqual(selected[0]['url'],'https://cdn.example/'+expected+'.mp4')
                self.assertEqual(selected[1]['url'],'https://cdn.example/audio.m4a')
    def test_transfer_limit_and_single_fragment(self):
        cfg=instagram_ytdlp('best',{'media_kib':100})
        self.assertEqual(cfg['module'],'yt_dlp')
        self.assertTrue(cfg['forward-cookies'])
        self.assertEqual(cfg['options']['ratelimit'],102400)
        self.assertEqual(cfg['options']['concurrent_fragment_downloads'],1)

class JobConfiguration(Fixture):
    def test_saved_merged_preference_cannot_downgrade_highest_quality(self):
        prefs=self.desk.platform_settings();prefs['instagram']['videos']='merged'
        with patch('server.validate_url'):
            jid=self.desk.add_jobs({'urls':['https://instagram.com/reel/Quality/'],'quality':'720'})['ids'][0]
        settings={**self.desk.settings(),'platforms':prefs}
        build_command(self.desk.job(jid),self.desk.staging(jid),None,settings,self.desk.state)
        config=json.loads((self.desk.state/('gallery-'+jid+'.json')).read_text())
        self.assertEqual(config['extractor']['instagram']['videos'],'dash')
        self.assertIn('[height<=720]',config['downloader']['ytdl']['options']['format'])
        self.assertFalse(config['extractor']['instagram']['previews'])
