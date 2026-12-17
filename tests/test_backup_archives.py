import io
import json
import shutil
import tarfile
import threading
import uuid
from pathlib import Path
from unittest.mock import patch
from test_desk import Fixture
from backups import backup
from schedules import backup_options,save

class BackupArchives(Fixture):
    def test_real_archive_upload_and_password_restore(self):
        if not shutil.which('rclone'):self.skipTest('rclone required')
        import py7zr
        source=self.desk.root/'photos';source.mkdir()
        payload=b'original file contents\x00'*1000
        (source/'sample.bin').write_bytes(payload)
        out=self.base/'remote';out.mkdir()
        def stream(name,path,size=None):
            return ['rclone','rcat',str(out/Path(path).name),'--stats','100ms','--use-json-log']
        for fmt,password in [('tar',''),('tar.gz',''),('7z',''),('7z','backup-secret')]:
            job={'id':uuid.uuid4().hex,'cancel':threading.Event(),'bytes':0}
            with patch.object(self.desk.remotes,'stream_args',side_effect=stream):
                result=backup(self.desk,job,{'remote':'fixture','path':'','scope':'selected','selected':['photos'],'days':30,'archive_format':fmt,'password':password})
            target=out/Path(result['path']).name
            self.assertGreater(job['bytes'],0);self.assertEqual(job['progress'],100)
            self.assertEqual(job['bytes'],target.stat().st_size)
            self.assertFalse((self.desk.root/'.incomplete'/('backup-'+job['id'])).exists())
            if fmt=='7z':
                restored=self.base/('restore-'+job['id'])
                with py7zr.SevenZipFile(target,'r',password=password or None) as arc:arc.extractall(restored)
                self.assertEqual((restored/'ssd/photos/sample.bin').read_bytes(),payload)
                if password:
                    with self.assertRaises(Exception):
                        with py7zr.SevenZipFile(target,'r',password='wrong-password') as arc:arc.getnames()
            else:
                with tarfile.open(target) as arc:self.assertEqual(arc.extractfile('ssd/photos/sample.bin').read(),payload)

    def test_schedule_keeps_password_private(self):
        with patch.object(self.desk.remotes,'target',return_value='fixture:'):
            value=save(self.desk,{'kind':'backup','enabled':True,'remote':'fixture','archive_format':'7z','password':'secret-value'})
            self.assertTrue(value['password_saved']);self.assertNotIn('password',value)
            self.assertNotIn('secret-value',json.dumps(self.desk.get_setting('backup_schedule')))
            self.assertEqual((self.desk.state/'backup-password').stat().st_mode&0o777,0o600)
            options=backup_options(self.desk,{'remote':'fixture','archive_format':'7z','reuse_password':True})
            self.assertEqual(options['password'],'secret-value')
            with self.assertRaises(ValueError):backup_options(self.desk,{'remote':'fixture','archive_format':'tar','password':'secret'})
            save(self.desk,{'kind':'backup','remote':'fixture','archive_format':'tar'})
            self.assertFalse((self.desk.state/'backup-password').exists())

    def test_cancel_cleans_7z_without_uploading(self):
        job={'id':uuid.uuid4().hex,'cancel':threading.Event(),'bytes':0};job['cancel'].set()
        with patch.object(self.desk.remotes,'stream_args') as upload:
            with self.assertRaises(InterruptedError):backup(self.desk,job,{'remote':'fixture','scope':'ssd','days':30,'archive_format':'7z'})
            upload.assert_not_called()
        self.assertFalse((self.desk.root/'.incomplete'/('backup-'+job['id'])).exists())

    def test_interactive_encrypted_remote_roundtrip(self):
        if not shutil.which('rclone'):self.skipTest('rclone required')
        rem=self.desk.remotes
        result=rem.configure({'action':'start','name':'vault','provider':'crypt'})
        seen=[]
        for _ in range(15):
            if result['done']:break
            option=result['option'];seen.append(option['Name'])
            answer={'remote':str(self.base/'encrypted'),'password':'fixture-crypt-password','password2':'fixture-salt'}.get(option['Name'],option.get('Default',''))
            if isinstance(answer,bool):answer=str(answer).lower()
            result=rem.configure({'action':'answer','name':'vault','answer':str(answer or '')})
        self.assertTrue(result['done']);self.assertIn('password',seen)
        source=self.base/'original.txt';source.write_text('secret payload')
        rem.run('copyto',str(source),'vault:folder/file.txt',json_output=False)
        self.assertFalse((self.base/'encrypted/folder/file.txt').exists())
        self.assertEqual(rem.run('cat','vault:folder/file.txt',json_output=False),'secret payload')

    def test_low_space_stops_compression_and_cleans_archive(self):
        from types import SimpleNamespace
        source=self.desk.root/'file.bin';source.write_bytes(b'payload'*100)
        job={'id':uuid.uuid4().hex,'cancel':threading.Event(),'bytes':0}
        with patch('backups.shutil.disk_usage',return_value=SimpleNamespace(free=1,total=100,used=99)),patch.object(self.desk.remotes,'stream_args') as upload:
            with self.assertRaisesRegex(ValueError,'External storage is full'):
                backup(self.desk,job,{'remote':'fixture','scope':'selected','selected':['file.bin'],'days':30,'archive_format':'7z'})
            upload.assert_not_called()
        self.assertFalse((self.desk.root/'.incomplete'/('backup-'+job['id'])).exists())

    def test_failed_upload_removes_only_its_partial_archive(self):
        import sys
        source=self.desk.root/'sample.txt';source.write_text('content')
        job={'id':uuid.uuid4().hex,'cancel':threading.Event(),'bytes':0}
        with patch.object(self.desk.remotes,'stream_args',return_value=[sys.executable,'-c','import sys; sys.stdin.buffer.read(); sys.exit(1)']),patch.object(self.desk.remotes,'target',side_effect=lambda n,p:n+':'+p),patch.object(self.desk.remotes,'run') as remote:
            with self.assertRaisesRegex(ValueError,'Backup upload failed'):
                backup(self.desk,job,{'remote':'fixture','scope':'selected','selected':['sample.txt'],'days':30,'archive_format':'tar.gz'})
            remote.assert_called_once()
            self.assertEqual(remote.call_args.args[0],'deletefile')
            self.assertIn(job['id']+'.tar.gz',remote.call_args.args[1])
        self.assertFalse(self.desk.rows('SELECT * FROM backups'))
        self.assertEqual(source.read_text(),'content')
