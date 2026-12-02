from unittest.mock import patch
from test_desk import Fixture
from web_session import available_memory

MIB=1024**2

class AdmissionTests(Fixture):
    def test_low_memory_waits_without_changing_queue_or_attempts(self):
        with patch('server.validate_url'):
            jid=self.create_job('https://example.com/file')
        with patch('server.available_memory',return_value=200*MIB),patch('server.threading.Thread') as thread:
            self.desk.media_tick()
            thread.assert_not_called()
        self.assertEqual(self.desk.job(jid)['status'],'queued')
        self.assertEqual(self.desk.job(jid)['attempts'],0)
        self.assertIn('memory',self.desk.queue_resource_notice)
        try:
            with patch('server.available_memory',return_value=600*MIB),patch('server.threading.Thread') as thread:
                self.desk.media_tick()
                self.assertEqual(thread.call_count,1)
                self.assertEqual(self.desk.queue_resource_notice,'')
        finally:self.desk.workers.clear()

    def test_launch_reservations_prevent_burst_before_rss_catches_up(self):
        with patch('server.validate_url'):
            for i in range(50):self.create_job(f'https://example.com/{i}')
        self.desk.set_setting('simultaneous_downloads',50)
        try:
            with patch('server.available_memory',return_value=650*MIB),patch('server.threading.Thread') as thread:
                self.desk.media_tick();self.desk.media_tick()
                self.assertEqual(thread.call_count,3)
                self.assertEqual(self.desk.get_setting('simultaneous_downloads'),50)
        finally:self.desk.workers.clear()

    def test_soft_limit_swap_and_reclaimable_cache(self):
        values={'/proc/meminfo':'MemAvailable: 1048576 kB\n', '/proc/self/cgroup':'0::/test\n',
                '/sys/fs/cgroup/test/memory.max':str(1000*MIB),
                '/sys/fs/cgroup/test/memory.high':str(750*MIB),
                '/sys/fs/cgroup/test/memory.current':str(740*MIB),
                '/sys/fs/cgroup/test/memory.swap.current':str(100*MIB),
                '/sys/fs/cgroup/test/memory.stat':f'inactive_file {200*MIB}\nfile_dirty {20*MIB}\nfile_writeback 0\n'}
        def read(path,*args,**kwargs):
            if str(path) not in values:raise FileNotFoundError(str(path))
            return values[str(path)]
        with patch('web_session.Path.read_text',read):
            self.assertEqual(available_memory(),260*MIB)
            self.assertEqual(available_memory(include_high=True),90*MIB)
            values['/sys/fs/cgroup/test/memory.swap.current']=str(1300*MIB)
            self.assertEqual(available_memory(include_high=True),0)
