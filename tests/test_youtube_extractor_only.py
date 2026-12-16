import unittest
from unittest.mock import patch
from download_engine import run

class YouTubeRoutingTests(unittest.TestCase):
    def test_youtube_never_enters_discovery_even_when_forced(self):
        for url in ('https://www.youtube.com/watch?v=JmrZp3rD88E','https://youtu.be/JmrZp3rD88E','https://m.youtube.com/shorts/JmrZp3rD88E'):
            spec={'url':url,'args':['python','-m','yt_dlp','--',url],'dest':'/unused','force':True,'enabled':True}
            with patch('download_engine.Session',side_effect=AssertionError('No discovery session')),patch('download_engine.execute',return_value=(0,'')) as execute:
                self.assertEqual(run(spec),0);execute.assert_called_once_with(spec['args'])
    def test_postprocessing_failure_preserves_diagnostic_without_fallback(self):
        spec={'url':'https://www.youtube.com/watch?v=JmrZp3rD88E','args':['yt-dlp'],'dest':'/unused'}
        with patch('download_engine.Session',side_effect=AssertionError('No discovery session')),patch('download_engine.execute',return_value=(1,'ERROR: Postprocessing: Error opening output files: Invalid argument')) as execute:
            with self.assertRaisesRegex(ValueError,'YouTube yt-dlp failed.*Postprocessing'):run(spec)
            execute.assert_called_once()

class YouTubeRepairTests(unittest.TestCase):
    def test_repair_preserves_valid_files_and_unrelated_outputs(self):
        import tempfile,json
        from pathlib import Path
        from types import SimpleNamespace
        from download_engine import repair_youtube_intermediates
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('bad.f628.mp4','valid.f137.mp4','completed.mp4','audio.f251.webm'):
                (root/name).write_bytes(b'preserve')
            def probe(args,**kwargs):
                data='bad.f628.mp4' in args[-1]
                return SimpleNamespace(returncode=0,stdout=json.dumps({'format':{'format_name':'mpegts'},'streams':[{'codec_type':'data' if data else 'video','codec_name':'bin_data' if data else 'h264'}]}))
            with patch('download_engine.subprocess.run',side_effect=probe):
                repair_youtube_intermediates(root)
            self.assertEqual(sorted(p.name for p in root.iterdir()),['audio.f251.webm','completed.mp4','valid.f137.mp4'])
