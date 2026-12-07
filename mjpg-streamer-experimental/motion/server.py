#!/usr/bin/env python3
"""Persistent region-based motion detection for an existing MJPG-streamer."""
import argparse
import collections
import datetime
import io
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
import uuid

import numpy as np
from PIL import Image

DEFAULTS = dict(enabled=False, visual_alert=True, save_snapshot=False, save_video=False,
                webhook_enabled=False, webhook_url='', pixel_threshold=25,
                min_changed_percent=3.0, confirm_frames=2, cooldown_seconds=10,
                sample_fps=3, pre_roll_seconds=2, post_roll_seconds=5,
                retention_days=7, max_storage_mb=1024, areas=[])
RANGES = dict(pixel_threshold=(1, 255), min_changed_percent=(0.1, 100),
              confirm_frames=(1, 10), cooldown_seconds=(1, 3600), sample_fps=(1, 10),
              pre_roll_seconds=(0, 5), post_roll_seconds=(1, 30),
              retention_days=(1, 365), max_storage_mb=(10, 100000))
INTEGER_KEYS = set(RANGES) - {'min_changed_percent'}
OPENER = build_opener(ProxyHandler({}))


def validate_settings(value):
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('Unknown settings')
    result = dict(DEFAULTS, **value)
    for key in ['enabled', 'visual_alert', 'save_snapshot', 'save_video', 'webhook_enabled']:
        if type(result[key]) is not bool:
            raise ValueError(key + ' must be true or false')
    for key, (low, high) in RANGES.items():
        number = result[key]
        if type(number) not in (int, float) or not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f'{key} must be between {low} and {high}')
        if key in INTEGER_KEYS and int(number) != number:
            raise ValueError(key + ' must be an integer')
        result[key] = int(number) if key in INTEGER_KEYS else float(number)
    url = result['webhook_url']
    if not isinstance(url, str) or len(url) > 2048 or any(c in url for c in '\r\n'):
        raise ValueError('Invalid webhook URL')
    parsed = urlsplit(url)
    if url and (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password):
        raise ValueError('Use an HTTP(S) webhook URL without embedded credentials')
    if result['webhook_enabled'] and not url:
        raise ValueError('Enter a webhook URL before enabling notifications')
    areas = result['areas']
    if not isinstance(areas, list) or len(areas) > 12:
        raise ValueError('Use up to 12 detection areas')
    for area in areas:
        if not isinstance(area, dict) or set(area) != {'x', 'y', 'width', 'height'}:
            raise ValueError('Invalid area')
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in area.values()):
            raise ValueError('Invalid area coordinates')
        if not (0 <= area['x'] < 1 and 0 <= area['y'] < 1 and
                0.005 <= area['width'] <= 1 and 0.005 <= area['height'] <= 1 and
                area['x'] + area['width'] <= 1.000001 and area['y'] + area['height'] <= 1.000001):
            raise ValueError('Areas must stay inside the image')
    # Return an independent, JSON-compatible copy.
    return json.loads(json.dumps(result))


def gray_image(jpeg):
    with Image.open(io.BytesIO(jpeg)) as image:
        size = image.size
        image = image.convert('L')
        image.thumbnail((320, 240))
        return np.asarray(image, dtype=np.int16), size


def motion_scores(previous, current, areas, threshold):
    """Report changed-pixel percentages separately for every normalized rectangle."""
    if previous is None or previous.shape != current.shape:
        return []
    changed = np.abs(current - previous) >= threshold
    height, width = current.shape
    scores = []
    for area in areas or [dict(x=0, y=0, width=1, height=1)]:
        left, top = int(area['x'] * width), int(area['y'] * height)
        right = min(width, max(left + 1, math.ceil((area['x'] + area['width']) * width)))
        bottom = min(height, max(top + 1, math.ceil((area['y'] + area['height']) * height)))
        scores.append(float(changed[top:bottom, left:right].mean() * 100))
    return scores


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as stream:
        os.chmod(temporary, 0o600)
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


class MotionService:
    def __init__(self, state, source, start=True):
        self.state = Path(state)
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.events = self.state / 'events'
        self.events.mkdir(exist_ok=True, mode=0o700)
        self.config_path = self.state / 'settings.json'
        self.lock = threading.RLock()
        self.prune_lock = threading.Lock()
        self.frame_ready = threading.Condition(self.lock)
        self.settings = validate_settings(json.loads(self.config_path.read_text()) if self.config_path.exists() else {})
        self.revision = 0
        self.source = source
        self.stop = threading.Event()
        self.latest = None
        self.sequence = 0
        self.status = dict(camera_ok=False, camera_error='', motion=False, scores=[],
                           triggered_areas=[], last_event=None, webhook_status='Not sent',
                           recording=False, recording_error='', size=None)
        self.active_clip = None
        self.protected_clips = set()
        self.recent = collections.deque()
        self.jobs = queue.Queue(maxsize=8)
        self.last_event = 0
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.job_worker = threading.Thread(target=self.run_jobs, daemon=True)
        self.ffmpeg = shutil.which('ffmpeg')
        if start:
            self.job_worker.start()
            self.worker.start()

    def get_settings(self):
        with self.lock:
            return json.loads(json.dumps(self.settings))

    def save_settings(self, value):
        settings = validate_settings(value)
        if settings['save_video'] and not self.ffmpeg:
            raise ValueError('Install ffmpeg on the server before enabling video clips')
        with self.lock:
            if self.config_path.exists():
                shutil.copy2(self.config_path, self.state / 'settings.json.bak')
            atomic_json(self.config_path, settings)
            self.settings = settings
            self.revision += 1
        return settings

    def public_status(self):
        with self.lock:
            result = dict(self.status)
            result.update(enabled=self.settings['enabled'], visual_alert=self.settings['visual_alert'],
                          ffmpeg_available=bool(self.ffmpeg), sequence=self.sequence)
            return result

    def list_events(self):
        result = []
        for directory in sorted(self.events.iterdir(), reverse=True):
            if not directory.is_dir():
                continue
            try:
                event = json.loads((directory / 'event.json').read_text())
            except (OSError, ValueError):
                continue
            event['snapshot_url'] = f'/events/{directory.name}/snapshot.jpg' if (directory / 'snapshot.jpg').exists() else None
            video_id = event.get('video_event_id', directory.name)
            video_path = self.events / video_id
            event['video_url'] = f'/events/{video_id}/clip.mp4' if (video_path / 'clip.mp4').exists() else None
            event['video_pending'] = (video_path / 'clip.mjpeg').exists()
            result.append(event)
            if len(result) >= 50:
                break
        return result

    def prune(self, settings):
        try:
            with self.prune_lock:
                self._prune(settings)
        except OSError:
            with self.lock:
                self.status['recording_error'] = 'Could not enforce storage limits; check server storage'

    def _prune(self, settings):
        now = time.time()
        directories = []
        for path in self.events.iterdir():
            if path.is_dir():
                # Pending/active video is bounded in duration and never removed mid-write.
                with self.lock:
                    protected = path in self.protected_clips
                if protected:
                    continue
                size = sum(f.stat().st_size for f in path.iterdir() if f.is_file())
                directories.append((path.stat().st_mtime, path, size))
        total = sum(size for _, _, size in directories)
        for created, path, size in sorted(directories):
            if now - created > settings['retention_days'] * 86400 or total > settings['max_storage_mb'] * 1024 * 1024:
                shutil.rmtree(path)
                total -= size

    def queue_job(self, job):
        try:
            self.jobs.put_nowait(job)
            return True
        except queue.Full:
            with self.lock:
                self.status['recording_error'] = 'Background queue full; skipped response'
            return False

    def finish_clip(self):
        if self.active_clip:
            clip = self.active_clip
            self.active_clip = None
            clip['stream'].close()
            with self.lock:
                self.status['recording'] = False
            if not self.queue_job(('video', clip)):
                (clip['path'] / 'clip.mjpeg').unlink(missing_ok=True)
                with self.lock:
                    self.protected_clips.discard(clip['path'])

    def trigger(self, jpeg, scores, triggered, settings, now):
        event_id = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        event = dict(id=event_id, timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                     areas=[index + 1 for index in triggered], changed_percent=scores)
        if settings['save_video'] and self.active_clip:
            event['video_event_id'] = self.active_clip['path'].name
        with self.lock:
            self.status['last_event'] = event
        if settings['save_snapshot'] or settings['save_video']:
            path = self.events / event_id
            path.mkdir(mode=0o700)
            atomic_json(path / 'event.json', event)
            if settings['save_snapshot']:
                (path / 'snapshot.jpg').write_bytes(jpeg)
            if settings['save_video'] and not self.active_clip:
                with self.lock:
                    self.protected_clips.add(path)
                stream = (path / 'clip.mjpeg').open('wb')
                for stamp, frame in self.recent:
                    if now - stamp <= settings['pre_roll_seconds']:
                        stream.write(frame)
                stream.write(jpeg)
                self.active_clip = dict(path=path, stream=stream, fps=settings['sample_fps'],
                                        until=now + settings['post_roll_seconds'])
                with self.lock:
                    self.status['recording'] = True
        if settings['webhook_enabled']:
            self.queue_job(('webhook', dict(url=settings['webhook_url'], event=event)))

    def run_jobs(self):
        while not self.stop.is_set() or self.worker.is_alive() or not self.jobs.empty():
            try:
                kind, job = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if kind == 'webhook':
                    body = json.dumps(dict(type='motion', event=job['event'])).encode()
                    request = Request(job['url'], data=body, headers={'Content-Type': 'application/json'}, method='POST')
                    with OPENER.open(request, timeout=5) as response:
                        if not 200 <= response.status < 300:
                            raise ValueError('Webhook rejected')
                    with self.lock:
                        self.status['webhook_status'] = 'Delivered at ' + time.strftime('%H:%M:%S')
                else:
                    temporary = job['path'] / 'clip.tmp.mp4'
                    result = subprocess.run([self.ffmpeg, '-nostdin', '-loglevel', 'error', '-y',
                        '-f', 'mjpeg', '-r', str(job['fps']), '-i', str(job['path'] / 'clip.mjpeg'),
                        '-an', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                        '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-movflags', '+faststart', str(temporary)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
                    if result.returncode:
                        raise RuntimeError('Video encoder failed')
                    temporary.replace(job['path'] / 'clip.mp4')
                    (job['path'] / 'clip.mjpeg').unlink(missing_ok=True)
            except Exception:
                with self.lock:
                    if kind == 'webhook':
                        self.status['webhook_status'] = 'Delivery failed; check the URL and receiver'
                    else:
                        self.status['recording_error'] = 'Video encoding failed; raw clip retained on server'
            finally:
                if kind == 'video':
                    with self.lock:
                        self.protected_clips.discard(job['path'])
                self.jobs.task_done()
                self.prune(self.get_settings())

    def run(self):
        previous, size, revision, hits = None, None, -1, []
        last_prune = 0
        while not self.stop.is_set():
            started = time.monotonic()
            settings = self.get_settings()
            try:
                with OPENER.open(self.source, timeout=4) as response:
                    jpeg = response.read(16 * 1024 * 1024 + 1)
                if len(jpeg) > 16 * 1024 * 1024:
                    raise ValueError('Camera frame too large')
                current, current_size = gray_image(jpeg)
                now = time.monotonic()
                with self.lock:
                    changed_config = revision != self.revision
                    revision = self.revision
                if changed_config or size != current_size:
                    previous, hits = None, []
                    self.finish_clip()
                    self.recent.clear()
                size = current_size
                scores = motion_scores(previous, current, settings['areas'], settings['pixel_threshold']) if settings['enabled'] else []
                if len(hits) != len(scores):
                    hits = [0] * len(scores)
                hits = [hits[i] + 1 if score >= settings['min_changed_percent'] else 0 for i, score in enumerate(scores)]
                triggered = [i for i, count in enumerate(hits) if count >= settings['confirm_frames']]
                with self.frame_ready:
                    self.latest = jpeg
                    self.sequence += 1
                    self.status.update(camera_ok=True, camera_error='', size=list(size), scores=scores,
                                       motion=bool(triggered), triggered_areas=triggered)
                    self.frame_ready.notify_all()
                if self.active_clip:
                    self.active_clip['stream'].write(jpeg)
                    if now >= self.active_clip['until'] or not settings['enabled']:
                        self.finish_clip()
                if triggered and now - self.last_event >= settings['cooldown_seconds']:
                    self.trigger(jpeg, scores, triggered, settings, now)
                    self.last_event = now
                self.recent.append((now, jpeg))
                while self.recent and (now - self.recent[0][0] > settings['pre_roll_seconds'] or len(self.recent) > 50):
                    self.recent.popleft()
                previous = current
            except Exception:
                previous, hits = None, []
                self.recent.clear()
                self.finish_clip()
                with self.lock:
                    self.status.update(camera_ok=False, camera_error='Camera unavailable; retrying', motion=False,
                                       scores=[], triggered_areas=[])
            if time.monotonic() - last_prune > 30:
                self.prune(settings)
                last_prune = time.monotonic()
            self.stop.wait(max(0.02, 1 / settings['sample_fps'] - (time.monotonic() - started)))
        self.finish_clip()

    def close(self):
        self.stop.set()
        if self.worker.is_alive():
            self.worker.join(timeout=6)
        if self.job_worker.is_alive():
            self.job_worker.join(timeout=125)


class Handler(BaseHTTPRequestHandler):
    server_version = 'MotionUI/1.0'

    def log_message(self, fmt, *args):
        # URLs can contain user configuration. Keep access logs out of the journal.
        pass

    def send(self, status, body, content_type='application/json'):
        if not isinstance(body, bytes):
            body = json.dumps(body, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        service = self.server.service
        path = urlsplit(self.path).path
        try:
            if path == '/api/settings':
                self.send(200, service.get_settings())
            elif path == '/api/status':
                self.send(200, service.public_status())
            elif path == '/api/events':
                self.send(200, service.list_events())
            elif path == '/api/preview.jpg':
                with service.lock:
                    jpeg = service.latest if service.status['camera_ok'] else None
                self.send(200, jpeg, 'image/jpeg') if jpeg else self.send(503, {'error': 'Camera unavailable'})
            elif path in ('/', '/motion.js', '/motion.css'):
                name = {'/': 'index.html', '/motion.js': 'motion.js', '/motion.css': 'motion.css'}[path]
                mime = {'index.html': 'text/html; charset=utf-8', 'motion.js': 'application/javascript', 'motion.css': 'text/css'}[name]
                self.send(200, (Path(__file__).parent / name).read_bytes(), mime)
            elif re.fullmatch(r'/events/\d{8}T\d{6}-[0-9a-f]{8}/(snapshot\.jpg|clip\.mp4)', path):
                target = service.events / path.removeprefix('/events/')
                if not target.is_file():
                    self.send(404, {'error': 'Recording not found'})
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp4' if target.suffix == '.mp4' else 'image/jpeg')
                self.send_header('Content-Length', str(target.stat().st_size))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                with target.open('rb') as source:
                    shutil.copyfileobj(source, self.wfile)
            else:
                self.send(404, {'error': 'Not found'})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        # JSON plus an Origin check rejects ordinary cross-site form submissions.
        origin = self.headers.get('Origin')
        if origin and urlsplit(origin).netloc != self.headers.get('Host'):
            self.send(403, {'error': 'Origin rejected'})
            return
        if urlsplit(self.path).path != '/api/settings':
            self.send(404, {'error': 'Not found'})
            return
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            self.send(415, {'error': 'Use application/json'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 16384:
                raise ValueError('Invalid settings size')
            value = json.loads(self.rfile.read(length))
            self.send(200, self.server.service.save_settings(value))
        except (ValueError, TypeError) as error:
            self.send(400, {'error': str(error)})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class DualStackServer(Server):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind', default='::')
    parser.add_argument('--port', type=int, default=8081)
    parser.add_argument('--source', default='http://127.0.0.1:8080/?action=snapshot')
    parser.add_argument('--state-dir', type=Path, default=Path.home() / '.local/state/mjpg-motion')
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    service = MotionService(args.state_dir, args.source)
    server = (DualStackServer if ':' in args.bind else Server)((args.bind, args.port), Handler)
    server.service = service
    def shutdown(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        logging.info('Motion UI listening on port %s', args.port)
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
        service.close()


if __name__ == '__main__':
    main()
