import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from worker_activity import WorkerActivity
from test_desk import Fixture
from fileops import manage,guard,rename_folder
from torrent_ownership import remember
from storage_tools import stamp

class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.now=0;self.root=Path(self.tmp.name)
        self.watch=WorkerActivity(self.root,123,clock=lambda:self.now)
        self.watch.process_sample=lambda:({},True)
    def sample(self,t):self.now=t;return self.watch.stalled()
    def test_nested_growth_survives_old_deadline(self):
        nested=self.root/'nested';nested.mkdir();p=nested/'video.part';p.write_bytes(b'a')
        self.assertFalse(self.sample(0));p.write_bytes(b'aa')
        self.assertFalse(self.sample(910));self.assertFalse(self.sample(920))
        self.assertFalse(self.sample(1811));self.assertTrue(self.sample(1821))
    def test_equal_total_size_and_replacement_is_activity(self):
        a=self.root/'a';a.write_bytes(b'123');self.sample(0)
        a.unlink();(self.root/'b').write_bytes(b'123')
        self.assertFalse(self.sample(910));self.assertFalse(self.sample(920))
    def test_busy_process_group_and_io_prevent_timeout(self):
        self.watch.process_sample=lambda:({('child','start'):(self.now,100,100)},True)
        self.sample(0);self.assertFalse(self.sample(910));self.assertFalse(self.sample(1820))
    def test_alive_but_idle_worker_is_not_enough(self):
        self.watch.process_sample=lambda:({('child','start'):(1,100,100)},True)
        self.sample(0);self.assertFalse(self.sample(910));self.assertTrue(self.sample(920))
    def test_polling_cpu_noise_does_not_mask_a_stall(self):
        ticks=[0]
        self.watch.process_sample=lambda:({('wrapper','start'):(ticks[0],100,100)},True)
        self.sample(0)
        for t in range(10,930,10):
            ticks[0]+=1
            stalled=self.sample(t)
        self.assertTrue(stalled)

    def test_output_and_unreadable_scan_get_more_time(self):
        self.sample(0);self.now=910;self.assertFalse(self.watch.stalled(905))
        self.watch.file_sample=lambda:({},False)
        self.assertFalse(self.sample(2000));self.assertFalse(self.sample(3000))
    def test_sample_is_throttled_and_does_not_follow_symlinks(self):
        (self.root/'link').symlink_to('/proc',target_is_directory=True)
        self.assertEqual(self.watch.file_sample(),({},True))
        self.sample(0)
        with patch.object(self.watch,'file_sample',side_effect=AssertionError('too frequent')):self.assertFalse(self.sample(1))

class OfflineFileTests(Fixture):
    def offline(self,*a,**k):raise RuntimeError('Torrent engine is offline')
    def test_unrelated_file_rename_move_and_folder_rename_offline(self):
        self.desk.rpc.call=self.offline
        p=self.desk.root/'ordinary.mp4';p.write_bytes(b'video')
        data=manage(self.desk,{'action':'rename','path':p.name,'name':'renamed','stamp':stamp(p)})
        p=self.desk.root/data['path'];(self.desk.root/'Destination').mkdir()
        manage(self.desk,{'action':'move','path':p.name,'folder':'Destination','stamp':stamp(p)})
        folder=self.desk.root/'Destination'
        rename_folder(self.desk,{'path':'Destination','name':'Other','stamp':stamp(folder)})
        self.assertEqual((self.desk.root/'Other'/'renamed.mp4').read_bytes(),b'video')
    def test_cached_torrent_files_still_protected_offline(self):
        p=self.desk.root/'torrent.mp4';p.write_bytes(b'data')
        remember(self.desk,[{'downloadDir':str(self.desk.root),'files':[{'name':p.name}]}])
        self.desk.rpc.call=self.offline
        with self.assertRaisesRegex(ValueError,'torrent'):guard(self.desk,p,stamp(p))
        other=self.desk.root/'ordinary.mp4';other.write_bytes(b'video')
        guard(self.desk,other,stamp(other))
    def test_cached_folder_protects_descendants(self):
        remember(self.desk,[{'downloadDir':str(self.desk.root),'name':'Torrent'}])
        p=self.desk.root/'Torrent';p.mkdir();f=p/'video.mp4';f.write_bytes(b'data')
        self.desk.rpc.call=self.offline
        with self.assertRaisesRegex(ValueError,'torrent'):guard(self.desk,f,stamp(f))
