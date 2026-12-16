import io
import os
from unittest.mock import patch
from test_desk import Fixture
import job_logs

class DiagnosticTests(Fixture):
    def test_ffmpeg_error_survives_traceback_and_progress(self):
        jid=self.desk.add_jobs({'urls':['https://example.com/video.mp4']})['ids'][0]
        output='[debug] ffmpeg command line: ffmpeg -i input.mp4 output.temp.mp4\nERROR: Postprocessing: Error opening output files: Invalid argument\n'
        output+='Traceback frame\n'*100
        output+='ZEDPROG {"downloaded_bytes":1}\n'*100
        self.desk.consume(io.BytesIO(output.encode()),jid)
        log=job_logs.read(self.desk.state,jid).decode()
        self.assertIn('ffmpeg command line',log)
        self.assertIn('Invalid argument',log)
        self.assertNotIn('ZEDPROG',log)
        self.assertIn('Invalid argument',self.desk.live[jid]['diagnostic_errors'][0])
        self.desk.update_job(jid,status='error',detail='Needs attention',last_error='ERROR: Invalid argument')
        event=self.desk.rows('SELECT * FROM activity ORDER BY id DESC LIMIT 1')[0]
        self.assertEqual(event['job'],jid)
        self.assertIn('Invalid argument',event['detail'])

    def test_rotation_permissions_and_redaction(self):
        jid='abcdef123456'
        with patch.object(job_logs,'LIMIT',128):
            for i in range(8):job_logs.append(self.desk.state,jid,str(i)*100)
            self.assertLessEqual(len(job_logs.read(self.desk.state,jid)),256)
        target=job_logs.path(self.desk.state,jid)
        self.assertEqual(target.stat().st_mode & 0o777,0o600)
        text=job_logs.clean('ffmpeg -headers "Cookie: secret" -i https://user:pass@example.com/file?token=secret output.mp4')
        self.assertNotIn('secret',text)
        self.assertNotIn('user:pass',text)
        self.assertIn('output.mp4',text)
        with self.assertRaises(ValueError):job_logs.read(self.desk.state,'../../config')
        target.unlink()
        target.symlink_to(self.desk.state/'config.json')
        with self.assertRaises(OSError):job_logs.append(self.desk.state,jid,'test')
