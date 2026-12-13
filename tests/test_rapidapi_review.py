import unittest
from test_desk import Fixture
from rapidapi_config import checked, normalize
from publishing import publish
from schedules import backup_options

class ReviewTests(Fixture):
    def test_new_urls_follow_existing_positions(self):
        old=self.create_job()
        self.desk.update_job(old,position=99999999999)
        ids=self.desk.add_jobs({'urls':['https://example.com/one','https://example.com/two']})['ids']
        self.assertGreater(self.desk.job(ids[0])['position'],99999999999)
        self.assertGreater(self.desk.job(ids[1])['position'],self.desk.job(ids[0])['position'])

    def test_deleted_published_file_is_not_success(self):
        jid=self.create_job();stage=self.desk.staging(jid);(stage/'video.mp4').write_bytes(b'fixture media')
        target=self.desk.destination('Published',create=True)
        publish(self.desk,self.desk.job(jid),stage,target)
        next(target.iterdir()).unlink()
        with self.assertRaisesRegex(ValueError,'missing'):publish(self.desk,self.desk.job(jid),stage,target)

    def test_selected_backup_paths(self):
        self.desk.remotes.target=lambda *args:'Remote:backup'
        (self.desk.root/'photo.jpg').write_bytes(b'image')
        result=backup_options(self.desk,{'remote':'Remote','scope':'selected','selected':['photo.jpg','photo.jpg']})
        self.assertEqual(result['selected'],['photo.jpg'])
        with self.assertRaises(Exception):backup_options(self.desk,{'remote':'Remote','scope':'selected','selected':['../private']})

class MappingTests(unittest.TestCase):
    def test_nested_mapping(self):
        c=checked({'method':'POST','media_path':'result.items','url_path':'source.url','video_path':'kind','owner_path':'user.name'})
        self.assertEqual(normalize({'result':{'items':[{'source':{'url':'https://cdn.example/video.mp4'},'kind':'video'}]},'user':{'name':'creator'}},c),{'media':[{'url':'https://cdn.example/video.mp4','is_video':True,'thumb':None}],'owner':{'username':'creator'}})
        with self.assertRaises(ValueError):normalize({'result':{'items':[{}]}},c)
    def test_provider_cannot_receive_secrets_on_arbitrary_host(self):
        for endpoint in ('http://api.p.rapidapi.com/test','https://evil.example/test','https://api.p.rapidapi.com.evil.example/test'):
            with self.assertRaises(ValueError):checked({'endpoint':endpoint})

class UsageRangeTests(Fixture):
    def test_custom_dates_include_local_midnights_and_uploads(self):
        self.desk.set_setting('timezone','Asia/Kolkata')
        for stamp,count in [('2025-01-01T18:29',1),('2025-01-01T18:30',2),('2025-01-02T18:29',4),('2025-01-02T18:30',8)]:
            self.desk.write('INSERT INTO usage_hourly(hour,domain,bytes,uploaded) VALUES(?,?,?,?)',(stamp,'example.com',count,count*2))
        result=self.desk.usage_summary('custom','2025-01-02','2025-01-02')
        self.assertEqual((result['total'],result['uploaded']),(6,12))
        self.assertEqual(result['granularity'],'hour')
        self.assertEqual(len(result['series']),24)
        self.assertEqual(result['until'],'2025-01-02')
    def test_ranges_validate_and_aggregate_long_periods(self):
        for start,end in [('invalid','2025-01-01'),('2025-01-03','2025-01-01'),('2025-01-01','9999-01-01')]:
            with self.assertRaises(ValueError):self.desk.usage_summary('custom',start,end)
        result=self.desk.usage_summary('custom','2024-01-01','2025-12-31')
        self.assertEqual(len(result['series']),24)
        self.assertEqual(result['granularity'],'month')
    def test_presets(self):
        import datetime
        from app_time import zone
        today=datetime.datetime.now(zone(self.desk)).date()
        yesterday=self.desk.usage_summary('yesterday')
        self.assertEqual(yesterday['since'],(today-datetime.timedelta(days=1)).isoformat())
        self.assertEqual(yesterday['since'],yesterday['until'])
        self.assertEqual(len(self.desk.usage_summary('last7')['series']),7)
        self.assertEqual(len(self.desk.usage_summary('last30')['series']),30)
