from unittest.mock import patch
from test_desk import Fixture
from web_session import available_memory

MIB=1024**2

class AdmissionTests(Fixture):
    def test_ordinary_downloads_ignore_memory_admission(self):
        with patch('server.validate_url'):
            self.desk.add_jobs({'urls':['https://example.com/'+str(i) for i in range(50)]})
        self.desk.set_setting('simultaneous_downloads',50)
        try:
            with patch('web_session.available_memory',return_value=0),patch('server.threading.Thread') as thread:
                self.desk.media_tick();self.desk.media_tick()
                self.assertEqual(thread.call_count,50)
                self.assertEqual(self.desk.queue_resource_notice,'')
            self.assertNotIn('download_reserve_mib',self.desk.settings())
            self.assertNotIn('download_worker_mib',self.desk.settings())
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
