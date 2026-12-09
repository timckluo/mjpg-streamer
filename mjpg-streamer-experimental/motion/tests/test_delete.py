import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import MotionService, Handler, Server


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = MotionService(Path(self.temp.name) / 'state', '', start=False)

    def tearDown(self):
        self.temp.cleanup()

    def event(self, suffix='00000001', video=None):
        identity = '20261210T000000-' + suffix
        path = self.service.events / identity
        path.mkdir()
        data = dict(id=identity, timestamp='2026-12-10T00:00:00+00:00', areas=[])
        if video:
            data['video_event_id'] = video
        (path / 'event.json').write_text(json.dumps(data))
        return path

    def test_snapshot_and_shared_clip_delete_independently(self):
        owner = self.event()
        reference = self.event('00000002', owner.name)
        for directory in (owner, reference):
            (directory / 'snapshot.jpg').write_bytes(b'synthetic snapshot')
        for name in ('clip.mp4', 'clip.mjpeg', 'clip.tmp.mp4', 'timeline.json'):
            (owner / name).write_bytes(b'synthetic clip')
        result = self.service.delete_media(reference.name, 'snapshot')
        self.assertIsNone(result['event']['snapshot_url'])
        self.assertTrue((owner / 'snapshot.jpg').exists())
        self.assertTrue((owner / 'clip.mp4').exists())
        result = self.service.delete_media(reference.name, 'clip')
        self.assertEqual(result['clip_id'], owner.name)
        for directory in (owner, reference):
            info = self.service.event_info(directory)
            self.assertIsNone(info['video_url'])
            self.assertFalse(info['has_clip'])
            self.assertTrue((directory / 'event.json').exists())
        self.assertTrue((owner / 'snapshot.jpg').exists())
        for name in ('clip.mp4', 'clip.mjpeg', 'clip.tmp.mp4', 'timeline.json'):
            self.assertFalse((owner / name).exists())
        with self.assertRaises(FileNotFoundError):
            self.service.delete_media(reference.name, 'clip')

    def test_active_protection_and_safe_paths(self):
        owner = self.event()
        (owner / 'clip.mjpeg').write_bytes(b'active synthetic clip')
        (owner / 'snapshot.jpg').write_bytes(b'snapshot')
        self.service.protected_clips.add(owner)
        self.assertFalse(self.service.event_info(owner)['clip_deletable'])
        for media in ('clip', 'snapshot'):
            with self.assertRaises(RuntimeError):
                self.service.delete_media(owner.name, media)
        self.assertTrue((owner / 'clip.mjpeg').exists())
        self.service.protected_clips.clear()
        self.assertTrue(self.service.event_info(owner)['clip_deletable'])
        self.service.delete_media(owner.name, 'clip')
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir(); (outside / 'snapshot.jpg').write_bytes(b'preserve')
        alias = self.service.events / '20261210T000000-deadbeef'
        alias.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(FileNotFoundError):
            self.service.delete_media(alias.name, 'snapshot')
        self.assertEqual((outside / 'snapshot.jpg').read_bytes(), b'preserve')
        for identity, media in [('../outside', 'snapshot'), (owner.name, '../../snapshot.jpg'), (owner.name, 'all')]:
            with self.assertRaises(ValueError):
                self.service.delete_media(identity, media)

    def test_api_confirmation_payload_origin_and_errors(self):
        owner = self.event()
        (owner / 'snapshot.jpg').write_bytes(b'synthetic')
        http = Server(('127.0.0.1', 0), Handler)
        http.service = self.service
        thread = threading.Thread(target=http.serve_forever, daemon=True); thread.start()
        base = 'http://127.0.0.1:' + str(http.server_port)
        opener = build_opener(ProxyHandler({}))
        def request(value, origin=base, content_type='application/json', identity=owner.name):
            headers = {'Content-Type': content_type, 'Origin': origin}
            return opener.open(Request(base + '/api/events/' + identity + '/delete', data=json.dumps(value).encode(), headers=headers), timeout=3)
        try:
            for value, kwargs, status in [({'media': 'snapshot'}, {'origin': 'http://other.example'}, 403),
                                          ({'media': 'snapshot'}, {'content_type': 'text/plain'}, 415),
                                          ({'media': 'all'}, {}, 400), ({'media': 'snapshot', 'path': '/tmp'}, {}, 400)]:
                with self.assertRaises(HTTPError) as failure:
                    request(value, **kwargs)
                self.assertEqual(failure.exception.code, status)
                self.assertTrue((owner / 'snapshot.jpg').exists())
            self.service.protected_clips.add(owner)
            with self.assertRaises(HTTPError) as failure:
                request({'media': 'snapshot'})
            self.assertEqual(failure.exception.code, 409)
            self.service.protected_clips.clear()
            with request({'media': 'snapshot'}) as response:
                self.assertEqual(response.status, 200)
                self.assertIsNone(json.load(response)['event']['snapshot_url'])
            with self.assertRaises(HTTPError) as failure:
                request({'media': 'snapshot'})
            self.assertEqual(failure.exception.code, 404)
        finally:
            http.shutdown(); http.server_close(); thread.join(timeout=3)


if __name__ == '__main__':
    unittest.main()
