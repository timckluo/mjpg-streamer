import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
import sys

from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuous import available, av, read_frames, stream_url
from server import DEFAULTS, Handler, MotionService, Server, validate_settings
from storage import MARKER, managed_event, prepare_directory


def wait_for(predicate, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(.03)
    raise AssertionError('Timed out waiting for recording state')


class StorageAndParserTests(unittest.TestCase):
    def test_bounded_mjpeg_parser(self):
        source = io.BytesIO(b'--test\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\nX-Timestamp: 12.5\r\n\r\nabc\r\n--test\r\nContent-Length: 2\r\n\r\nde\r\n')
        self.assertEqual(list(read_frames(source, threading.Event())), [(b'abc', 12.5), (b'de', 0)])
        for data in [b'--x\r\nContent-Length: 999999999\r\n\r\n', b'x' * 5000]:
            with self.assertRaises(ValueError):
                list(read_frames(io.BytesIO(data), threading.Event()))
        self.assertIn('action=stream_1', stream_url('http://127.0.0.1:8080/?action=snapshot_1'))
        with self.assertRaises(ValueError):
            stream_url('http://127.0.0.1/frame.jpg')

    def test_default_custom_and_reset_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            service = MotionService(root / 'state', '', start=False)
            default = root / 'state/events'
            self.assertEqual(service.events, default)
            self.assertEqual(service.public_status()['default_recording_directory'], str(default))
            self.assertTrue((default / MARKER).exists())
            custom = root / 'custom'
            saved = service.save_settings({'recording_directory': str(custom), 'save_snapshot': True})
            self.assertEqual(service.events, custom)
            data = io.BytesIO(); Image.new('RGB', (160,120)).save(data, format='JPEG')
            service.trigger(data.getvalue(), [5], [0], saved, time.monotonic())
            self.assertEqual(len(service.list_events()), 1)
            self.assertTrue(next(custom.glob('*/snapshot.jpg')).exists())
            service.save_settings({'recording_directory': ''})
            self.assertEqual(service.events, default)
            self.assertTrue(next(custom.glob('*/snapshot.jpg')).exists())
            self.assertEqual(service.list_events(), [])

    def test_rejects_unrelated_folder_and_safe_retention(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            unrelated = root / 'documents'; unrelated.mkdir()
            (unrelated / 'important.txt').write_text('keep')
            with self.assertRaises(ValueError):prepare_directory(unrelated)
            service = MotionService(root / 'state', '', start=False)
            unknown = service.events / 'unrelated'; unknown.mkdir()
            (unknown / 'important').write_bytes(b'x' * (11 * 1024 * 1024))
            old = service.events / '20260101T000000-deadbeef'; old.mkdir()
            (old / 'event.json').write_text(json.dumps(dict(id=old.name, timestamp='2026-01-01T00:00:00+00:00', areas=[])))
            (old / 'video').write_bytes(b'x' * (11 * 1024 * 1024))
            service.prune(validate_settings({'max_storage_mb': 10}))
            self.assertTrue((unknown / 'important').exists())
            self.assertFalse(old.exists())
            self.assertFalse(managed_event(unknown))
            for settings in [{'recording_directory': 'relative/path'}, {'recording_directory': 1},
                             {'continuous_fps': 0}, {'continuous_segment_seconds': 601}, {'continuous_enabled': 'yes'}]:
                with self.assertRaises(ValueError):validate_settings(settings)

    def test_archive_filters_and_pagination(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = MotionService(temporary, '', start=False)
            for number in range(55):
                identity = f'20261208T0100{number:02d}-deadbeef'
                path = service.events / identity; path.mkdir()
                (path / 'event.json').write_text(json.dumps(dict(id=identity, timestamp='2026-12-08T01:00:00+00:00', areas=[], recording_type='continuous' if number % 2 else 'motion')))
            first = service.list_events()
            self.assertEqual(len(first), 50)
            self.assertEqual(len(service.list_events(first[-1]['id'])), 5)
            self.assertEqual(len(service.list_events(kind='continuous')), 27)
            self.assertEqual(len(service.list_events(kind='motion')), 28)


@unittest.skipUnless(available(), 'PyAV/libx264 is required')
class NativeRecordingTests(unittest.TestCase):
    def test_variable_timing_embedding_rotation_and_storage_switch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            service = MotionService(root / 'state', '', start=False)
            settings = dict(DEFAULTS, continuous_enabled=True, continuous_fps=30,
                            continuous_segment_seconds=10, record_timestamp=True, timestamp_timezone='UTC')
            recorder = service.continuous
            image = Image.new('RGB', (160,120))
            stamp = time.time()
            for offset in [0, .04, .11]:
                recorder.record(av.VideoFrame.from_image(image), stamp + offset, settings)
            first = recorder.segment['path']
            recorder.segment['started'] -= 11
            recorder.record(av.VideoFrame.from_image(image), stamp + 11, settings)
            self.assertTrue((first / 'clip.mp4').exists())
            custom = root / 'custom'
            settings = service.save_settings(dict(settings, recording_directory=str(custom)))
            recorder.record(av.VideoFrame.from_image(image), stamp + 12, settings)
            self.assertEqual(recorder.segment['path'].parent, custom)
            recorder.close_segment()
            self.assertTrue((first / 'clip.mp4').exists())
            times = json.loads((first / 'timeline.json').read_text())
            self.assertTrue(times['variable_frame_rate'])
            self.assertEqual([round(item['offset'],2) for item in times['frames']], [0,.04,.11])
            with av.open(str(first / 'clip.mp4')) as media:
                frames = list(media.decode(video=0))
            self.assertEqual(len(frames), 3)
            for frame, expected in zip(frames, times['frames']):
                self.assertAlmostEqual(float(frame.pts * frame.time_base), expected['offset'], places=4)
            self.assertTrue(frames[0].to_ndarray(format='rgb24')[:35].any())

    def test_full_stream_independent_motion_start_stop_and_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            stop = threading.Event(); shape = [160,120]
            class Camera(BaseHTTPRequestHandler):
                def log_message(self,*args):pass
                def do_GET(self):
                    action = parse_qs(urlsplit(self.path).query).get('action',[''])[0]
                    if action == 'stream':
                        self.send_response(200); self.send_header('Content-Type','multipart/x-mixed-replace;boundary=test'); self.end_headers()
                        try:
                            while not stop.is_set():
                                stream=io.BytesIO();Image.new('RGB',tuple(shape),'#336699').save(stream,format='JPEG')
                                data=stream.getvalue()
                                self.wfile.write(f'--test\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\nX-Timestamp: {time.time()}\r\n\r\n'.encode()+data+b'\r\n');self.wfile.flush();time.sleep(.05)
                        except (BrokenPipeError,ConnectionResetError):pass
                    else:
                        stream=io.BytesIO();Image.new('RGB',tuple(shape)).save(stream,format='JPEG');data=stream.getvalue()
                        self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            camera=ThreadingHTTPServer(('127.0.0.1',0),Camera)
            threading.Thread(target=camera.serve_forever,daemon=True).start()
            source=f'http://127.0.0.1:{camera.server_port}/?action=snapshot'
            service=MotionService(temporary,source)
            http=Server(('127.0.0.1',0),Handler);http.service=service
            threading.Thread(target=http.serve_forever,daemon=True).start()
            opener=build_opener(ProxyHandler({}))
            def toggle(enabled):
                request=Request(f'http://127.0.0.1:{http.server_port}/api/recording',data=json.dumps({'enabled':enabled}).encode(),headers={'Content-Type':'application/json'})
                with opener.open(request,timeout=5) as response:return json.load(response)
            try:
                settings=service.get_settings();settings.update(sample_fps=1,enabled=False,continuous_segment_seconds=10)
                service.save_settings(settings)
                self.assertTrue(toggle(True)['continuous_enabled'])
                wait_for(lambda:service.continuous.segment and len(service.continuous.segment['frames'])>=12)
                self.assertFalse(service.get_settings()['enabled'])
                self.assertFalse(service.public_status()['motion'])
                self.assertTrue(service.public_status()['continuous_active'])
                # Graceful service restart keeps the saved record-all preference.
                service.close()
                self.assertTrue(json.loads((Path(temporary)/'settings.json').read_text())['continuous_enabled'])
                service=MotionService(temporary,source);http.service=service
                wait_for(lambda:service.continuous.segment and len(service.continuous.segment['frames'])>=6)
                shape[:]=[320,240]
                wait_for(lambda:service.continuous.segment and service.continuous.segment['width']==320)
                self.assertFalse(toggle(False)['continuous_enabled'])
                wait_for(lambda:not service.public_status()['continuous_active'])
                recordings=service.list_events(kind='continuous')
                self.assertGreaterEqual(len(recordings),3)
                for event in recordings:
                    if not event['video_url']:continue
                    path=service.events/event['id']
                    timeline=json.loads((path/'timeline.json').read_text())
                    with av.open(str(path/'clip.mp4')) as media:frames=list(media.decode(video=0))
                    self.assertEqual(len(frames),len(timeline['frames']))
                    self.assertTrue(event['playback_url'])
                self.assertFalse(service.public_status()['motion'])
            finally:
                service.close();stop.set();http.shutdown();http.server_close();camera.shutdown();camera.server_close()


if __name__=='__main__':unittest.main()
