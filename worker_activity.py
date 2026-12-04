"""Low-frequency activity sampling for quiet download and postprocessing workers."""
import os
import time
from pathlib import Path


class WorkerActivity:
    def __init__(self, folder, pgid, clock=time.monotonic, interval=10, timeout=900):
        self.folder=Path(folder);self.pgid=pgid;self.clock=clock
        self.interval=interval;self.timeout=timeout;self.last=clock();self.sampled=None
        self.files={};self.processes={};self.quiet_checks=0

    def file_sample(self):
        result={};pending=[self.folder];complete=True
        try:
            while pending:
                with os.scandir(pending.pop()) as entries:
                    for entry in entries:
                        if entry.is_symlink():continue
                        if entry.is_dir(follow_symlinks=False):pending.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            st=entry.stat(follow_symlinks=False)
                            result[entry.path]=(st.st_size,st.st_mtime_ns)
                        if len(result)+len(pending)>20000:return result,False
        except OSError:complete=False
        return result,complete

    def process_sample(self):
        result={};complete=True
        try:
            for entry in Path('/proc').iterdir():
                if not entry.name.isdigit():continue
                try:
                    fields=(entry/'stat').read_text().rsplit(')',1)[1].split()
                    if int(fields[2])!=self.pgid:continue  # process group, not just wrapper PID
                    ticks=int(fields[11])+int(fields[12])
                    io={k:int(v) for k,v in (line.split(':') for line in (entry/'io').read_text().splitlines())}
                    result[(entry.name,fields[19])]=(ticks,io.get('rchar',0)+io.get('wchar',0),io.get('read_bytes',0)+io.get('write_bytes',0))
                except FileNotFoundError:continue  # worker exited between reads
                except (OSError,ValueError,IndexError):complete=False
        except OSError:complete=False
        return result,complete

    def stalled(self, output_activity=0):
        now=self.clock();self.last=max(self.last,output_activity)
        if self.sampled is not None and now-self.sampled<self.interval:return False
        files,files_ok=self.file_sample();processes,processes_ok=self.process_sample()
        # Per-file comparisons detect nested fragments and replacement files even when
        # deletions cancel growth in the aggregate directory size.
        changed=any(self.files.get(k)!=v for k,v in files.items())
        active=any(k not in self.processes or v[0]-self.processes[k][0]>=os.sysconf('SC_CLK_TCK') or any(a>b for a,b in zip(v[1:],self.processes[k][1:])) for k,v in processes.items())
        if self.sampled is None or changed or active or not files_ok or not processes_ok:
            self.last=now
        self.files=files;self.processes=processes;self.sampled=now
        self.quiet_checks=self.quiet_checks+1 if now-self.last>self.timeout else 0
        return self.quiet_checks>=2
