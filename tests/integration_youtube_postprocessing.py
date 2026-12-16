"""Offline media fixture; real yt-dlp/FFmpeg, no external YouTube requests."""
import sys,tempfile,subprocess,json,functools,http.server,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from media import build_command
from engine_settings import DEFAULTS
for video_encoder,video_codec,video_ext,audio_encoder,audio_codec,audio_ext in [('libx264','h264','mp4','aac','aac','m4a'),('libvpx-vp9','vp9','webm','libopus','opus','webm'),('libvpx-vp9','vp9','hls','libopus','opus','webm')]:
 with tempfile.TemporaryDirectory() as td:
  p=Path(td);o=p/'out';o.mkdir()
  def ff(args):subprocess.run(['ffmpeg','-v','error','-y',*args],check=True)
  source_ext='mp4' if video_ext=='hls' else video_ext
  ff(['-f','lavfi','-i','color=blue:s=128x72:d=1','-c:v',video_encoder,str(p/('video.'+source_ext))])
  if video_ext=='hls':
   ff(['-i',str(p/'video.mp4'),'-c','copy','-f','hls','-hls_segment_type','fmp4','-hls_playlist_type','vod',str(p/'video.m3u8')])
  ff(['-f','lavfi','-i','sine=duration=1','-c:a',audio_encoder,str(p/('audio.'+audio_ext))])
  ff(['-f','lavfi','-i','color=red:s=128x72','-frames:v','1',str(p/'thumb.webp')])
  server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=td));threading.Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}'
  info={'id':'fixture','title':'YouTube fixture','extractor':'youtube','webpage_url':'https://youtube.com/watch?v=fixture','thumbnail':base+'/thumb.webp','formats':[{'format_id':'628' if video_ext=='hls' else 'v','url':base+('/video.m3u8' if video_ext=='hls' else '/video.'+video_ext),'ext':source_ext,'protocol':'m3u8' if video_ext=='hls' else 'http','vcodec':video_codec,'acodec':'none','height':72},{'format_id':'a','url':base+'/audio.'+audio_ext,'ext':audio_ext,'vcodec':'none','acodec':audio_codec}]}
  f=p/'info.json';f.write_text(json.dumps(info));settings={**DEFAULTS,'media_kib':0,'playlist_limit':100}
  args=build_command({'id':'fixture','url':info['webpage_url'],'kind':'video','quality':'best','container':'mp4','playlist':False,'subtitles':False},o,None,settings,p)
  i=args.index('--');args[i:i]=['--load-info-json',str(f)]
  if video_ext=='hls':
   old=[('--hls-use-mpegts' if a=='--no-hls-use-mpegts' else a) for a in args]
   broken=subprocess.run(old,capture_output=True,text=True,timeout=60)
   assert broken.returncode!=0 and "matches no streams" in broken.stderr,broken.stdout+broken.stderr
   from download_engine import repair_youtube_intermediates
   repair_youtube_intermediates(o)
   assert not list(o.glob('*.f628.mp4'))
  r=subprocess.run(args,capture_output=True,text=True,timeout=60);server.shutdown();server.server_close();assert r.returncode==0,r.stdout+r.stderr
  files=list(o.glob('*.mp4'));assert len(files)==1,files
  streams=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(files[0])]))['streams']
  assert any(v.get('codec_type')=='audio' for v in streams)
  assert any(v.get('disposition',{}).get('attached_pic') for v in streams)
  assert any(v.get('codec_name')==video_codec and v.get('height')==72 for v in streams)
  print('PASS: actual yt-dlp command merged video/audio, remuxed MP4 and converted/embedded a WebP cover without losing streams.')
