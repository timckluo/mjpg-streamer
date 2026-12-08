import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import DEFAULTS, Handler, MotionService, Server, motion_scores, validate_settings, timestamped_jpeg, frame_time


def jpeg(changed=False, size=(160, 120)):
    pixels = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    if changed:
        pixels[:, :size[0] // 2] = 255
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format='JPEG')
    return stream.getvalue()


def wait_until(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError('Timed out waiting for result')


class ValidationTests(unittest.TestCase):
    def test_rejects_invalid_and_nonfinite_settings(self):
        for value in [{'areas': [{'x': -1, 'y': 0, 'width': 1, 'height': 1}]},
                      {'sample_fps': 0}, {'pixel_threshold': True},
                      {'min_changed_percent': float('nan')}, {'webhook_url': 'file:///etc/passwd'},
                      {'webhook_enabled': True}, {'unknown': 1}, {'enabled': 'true'},
                      {'confirm_frames': 1.5}, {'show_live_time': 'yes'}, {'record_timestamp': 1}, {'timestamp_timezone': 'invalid'}]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_settings(value)

    def test_multiple_areas_exclude_outside_motion(self):
        before = np.zeros((100, 100), dtype=np.int16)
        after = before.copy()
        after[:20, :20] = 255
        areas = [dict(x=.5, y=.5, width=.5, height=.5), dict(x=0, y=0, width=.2, height=.2)]
        self.assertEqual(motion_scores(before, after, areas, 25), [0, 100])
        self.assertEqual(motion_scores(before, after, [], 25), [4])
        self.assertEqual(motion_scores(None, after, areas, 25), [])
        self.assertEqual(motion_scores(before, after[:50], areas, 25), [])

    def test_optional_timestamp_changes_saved_image_only(self):
        original = jpeg()
        settings = dict(DEFAULTS, timestamp_timezone='UTC')
        self.assertEqual(timestamped_jpeg(original, 1796688000, settings), original)
        settings['record_timestamp'] = True
        changed = timestamped_jpeg(original, 1796688000, settings)
        with Image.open(io.BytesIO(changed)) as image:
            pixels = np.asarray(image)
            self.assertEqual(image.size, (160, 120))
            self.assertTrue(pixels[:30].any())
            self.assertFalse(pixels[40:].any())
        self.assertNotEqual(original, changed)
        # Analysis uses the untouched source; clock rendering never feeds it.
        with Image.open(io.BytesIO(original)) as image:
            self.assertFalse(np.asarray(image).any())

    def test_clip_timeline_includes_pre_roll_and_trigger(self):
        with tempfile.TemporaryDirectory() as state:
            service = MotionService(state, '', start=False)
            settings = dict(DEFAULTS, save_video=True, pre_roll_seconds=2)
            service.recent.append((8.5, 1000.0, jpeg()))
            service.recent.append((9.0, 1000.5, jpeg()))
            service.trigger(jpeg(), [5], [0], settings, 10.0, captured_at=1001.5)
            path = service.active_clip['path']
            service.append_clip_frame(service.active_clip, jpeg(), 1002.0)
            service.finish_clip()
            timeline = json.loads((path / 'timeline.json').read_text())
            self.assertEqual([frame['unix'] for frame in timeline['frames']], [1000.0, 1000.5, 1001.5, 1002.0])
            self.assertEqual(timeline['fps'], settings['sample_fps'])
            self.assertFalse(timeline['burned_in'])
            self.assertTrue(all(frame['local'] for frame in timeline['frames']))
            self.assertEqual(service.list_events()[0]['timeline_url'], f'/events/{path.name}/timeline.json')

    def test_responses_are_independent(self):
        for response in ['visual_alert', 'save_snapshot', 'save_video', 'webhook_enabled']:
            with self.subTest(response=response), tempfile.TemporaryDirectory() as state:
                service = MotionService(state, '', start=False)
                settings = dict(DEFAULTS, visual_alert=False, save_snapshot=False,
                                save_video=False, webhook_enabled=False,
                                webhook_url='http://127.0.0.1/receiver')
                settings[response] = True
                service.trigger(jpeg(), [12.0], [0], settings, time.monotonic())
                events = service.list_events()
                self.assertEqual(bool(events), response in ['save_snapshot', 'save_video'])
                self.assertEqual(bool(service.active_clip), response == 'save_video')
                self.assertEqual(service.jobs.qsize(), int(response == 'webhook_enabled'))
                if events:
                    self.assertEqual(bool(events[0]['snapshot_url']), response == 'save_snapshot')
                service.finish_clip()

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is needed for embedded clip test')
    def test_embedded_video_has_timestamp_and_aligned_timeline(self):
        with tempfile.TemporaryDirectory() as state:
            service = MotionService(state, '', start=False)
            settings = dict(DEFAULTS, save_video=True, save_snapshot=True, record_timestamp=True,
                            timestamp_timezone='UTC', sample_fps=2)
            stamp = 1796688000.0
            service.recent.append((9.0, stamp - 1, jpeg()))
            service.trigger(jpeg(), [10], [0], settings, 10.0, captured_at=stamp)
            path = service.active_clip['path']
            service.append_clip_frame(service.active_clip, jpeg(), stamp + .5)
            service.finish_clip()
            service.job_worker.start()
            try:
                wait_until(lambda: service.jobs.unfinished_tasks == 0, timeout=20)
                self.assertTrue((path / 'clip.mp4').exists(), service.public_status())
                timeline = json.loads((path / 'timeline.json').read_text())
                self.assertTrue(timeline['burned_in'])
                self.assertEqual([frame['unix'] for frame in timeline['frames']], [stamp - 1, stamp, stamp + .5])
                data = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path / 'clip.mp4'),
                    '-frames:v', '1', '-f', 'image2pipe', '-c:v', 'png', '-'])
                with Image.open(io.BytesIO(data)) as image:
                    self.assertEqual(image.size, (160, 120))
                    self.assertTrue(np.asarray(image)[:35].any())
                with Image.open(path / 'snapshot.jpg') as image:
                    self.assertTrue(np.asarray(image)[:35].any())
            finally:
                service.close()

    def test_old_recordings_keep_event_time_without_inventing_frame_times(self):
        with tempfile.TemporaryDirectory() as state:
            service = MotionService(state, '', start=False)
            path = service.events / '20261207T010000-deadbeef'
            path.mkdir()
            (path / 'event.json').write_text(json.dumps(dict(id=path.name, timestamp='2026-12-07T01:00:00+00:00', areas=[1])))
            (path / 'clip.mp4').write_bytes(b'legacy')
            info = service.event_info(path)
            self.assertTrue(info['playback_url'])
            self.assertIsNone(info['timeline_url'])
            self.assertEqual(info['timestamp'], '2026-12-07T01:00:00+00:00')

    def test_persistence_backup_and_retention(self):
        with tempfile.TemporaryDirectory() as state:
            service = MotionService(state, '', start=False)
            service.save_settings({'pixel_threshold': 30})
            service.save_settings({'pixel_threshold': 40})
            self.assertEqual(json.loads((Path(state) / 'settings.json.bak').read_text())['pixel_threshold'], 30)
            self.assertEqual(MotionService(state, '', start=False).settings['pixel_threshold'], 40)
            path = service.events / '20260101T000000-deadbeef'
            path.mkdir()
            (path / 'event.json').write_text(json.dumps(dict(id=path.name, timestamp='2026-01-01T00:00:00+00:00', areas=[1])))
            (path / 'snapshot.jpg').write_bytes(b'x' * (11 * 1024 * 1024))
            settings = validate_settings({'max_storage_mb': 10})
            service.prune(settings)
            self.assertFalse(path.exists())


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.notifications = []
        self.frame_number = 0
        self.changes = False
        self.frame_size = (160, 120)
        test = self

        class Camera(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                test.frame_number += 1
                data = jpeg(test.changes and test.frame_number % 2 == 0, test.frame_size)
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                test.notifications.append(json.loads(body))
                self.send_response(204)
                self.end_headers()

        self.camera = ThreadingHTTPServer(('127.0.0.1', 0), Camera)
        self.camera_thread = threading.Thread(target=self.camera.serve_forever, daemon=True)
        self.camera_thread.start()
        self.base = f'http://127.0.0.1:{self.camera.server_port}'
        self.service = MotionService(self.temp.name, self.base)
        self.http = Server(('127.0.0.1', 0), Handler)
        self.http.service = self.service
        self.http_thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.http_thread.start()
        self.ui = f'http://127.0.0.1:{self.http.server_port}'
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self):
        self.service.close()
        for server in [self.http, self.camera]:
            server.shutdown()
            server.server_close()
        self.temp.cleanup()

    def request(self, path, settings=None, origin=None):
        headers = {'Content-Type': 'application/json'}
        if origin:
            headers['Origin'] = origin
        request = Request(self.ui + path, data=json.dumps(settings).encode() if settings is not None else None, headers=headers)
        return self.opener.open(request, timeout=5)

    def test_api_origin_rejection_and_ui_assets(self):
        for path in ['/', '/motion.js', '/motion.css', '/api/status', '/api/settings', '/api/events', '/time.js', '/playback.html', '/playback.js']:
            with self.request(path) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.read())
        with self.assertRaises(HTTPError) as error:
            self.request('/api/settings', {'enabled': True}, origin='https://foreign.example')
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            self.request('/api/settings', {'sample_fps': -1})
        self.assertEqual(error.exception.code, 400)
        self.assertFalse(self.service.settings['enabled'])

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is needed for the clip integration test')
    def test_regions_snapshot_mp4_webhook_and_resolution_change(self):
        # Only the left half changes. First monitor the right half: no responses.
        settings = dict(DEFAULTS, enabled=True, sample_fps=10, confirm_frames=1,
                        cooldown_seconds=10, save_snapshot=True, save_video=True,
                        pre_roll_seconds=1, post_roll_seconds=1,
                        webhook_enabled=True, webhook_url=self.base + '/notify',
                        areas=[dict(x=.55, y=0, width=.45, height=1)])
        with self.request('/api/settings', settings) as response:
            self.assertEqual(response.status, 200)
        wait_until(lambda: self.service.public_status()['camera_ok'])
        self.changes = True
        start = self.frame_number
        wait_until(lambda: self.frame_number >= start + 8)
        self.assertEqual(self.notifications, [])
        self.assertEqual(self.service.list_events(), [])
        # Monitor both halves and verify area numbers are one-based in notifications.
        settings['areas'].append(dict(x=0, y=0, width=.45, height=1))
        with self.request('/api/settings', settings):
            pass
        wait_until(lambda: bool(self.notifications))
        self.assertEqual(self.notifications[0]['type'], 'motion')
        self.assertEqual(self.notifications[0]['event']['areas'], [2])
        wait_until(lambda: any(e['video_url'] for e in self.service.list_events()), 20)
        events = self.service.list_events()
        self.assertEqual(len(events), 1)  # Cooldown suppresses repeated changes.
        event = events[0]
        with self.request('/api/events/' + event['id']) as response:
            details = json.load(response)
        self.assertTrue(details['playback_url'])
        with self.request(details['timeline_url']) as response:
            timeline = json.load(response)
        self.assertTrue(timeline['frames'])
        self.assertEqual(timeline['fps'], settings['sample_fps'])
        for frame in timeline['frames']:
            self.assertIsInstance(frame['unix'], (int, float))
        probe_frames = subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames',
            '-select_streams', 'v:0', '-show_entries', 'stream=nb_read_frames', '-of', 'json',
            str(self.service.events / event['id'] / 'clip.mp4')], text=True)
        self.assertEqual(int(json.loads(probe_frames)['streams'][0]['nb_read_frames']), len(timeline['frames']))
        request = Request(self.ui + event['video_url'], headers={'Range': 'bytes=10-29'})
        with self.opener.open(request, timeout=5) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(len(response.read()), 20)
            self.assertTrue(response.headers['Content-Range'].startswith('bytes 10-29/'))
        with self.assertRaises(HTTPError) as error:
            self.opener.open(Request(self.ui + event['video_url'], headers={'Range': 'bytes=999999999-'}))
        self.assertEqual(error.exception.code, 416)
        self.assertTrue(event['snapshot_url'])
        with self.request(event['snapshot_url']) as response:
            with Image.open(io.BytesIO(response.read())) as image:
                self.assertEqual(image.size, (160, 120))
        clip = self.service.events / event['id'] / 'clip.mp4'
        probe = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height', '-of', 'json', str(clip)], text=True)
        self.assertEqual(json.loads(probe)['streams'][0], {'width': 160, 'height': 120})
        with self.request(event['video_url']) as response:
            self.assertEqual(response.headers['Content-Type'], 'video/mp4')
            self.assertEqual(len(response.read()), clip.stat().st_size)
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(clip), '-f', 'null', '-'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
        self.changes = False
        start = self.frame_number
        wait_until(lambda: self.frame_number >= start + 3)
        self.frame_size = (320, 240)
        wait_until(lambda: self.service.public_status()['size'] == [320, 240])
        self.assertFalse(self.service.public_status()['motion'])
        settings['enabled'] = False
        settings['save_video'] = settings['save_snapshot'] = settings['webhook_enabled'] = False
        with self.request('/api/settings', settings):
            pass
        start = self.frame_number
        self.changes = True
        wait_until(lambda: self.frame_number >= start + 4)
        self.assertFalse(self.service.public_status()['motion'])
        self.assertEqual(len(self.notifications), 1)


if __name__ == '__main__':
    unittest.main()
