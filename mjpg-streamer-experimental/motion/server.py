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
from urllib.parse import urlsplit, parse_qs
from urllib.request import ProxyHandler, Request, build_opener
import uuid

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from continuous import ContinuousRecorder, available as continuous_available
from storage import prepare_directory, managed_event

DEFAULTS = dict(enabled=False, visual_alert=True, save_snapshot=False, save_video=False,
                webhook_enabled=False, webhook_url='', pixel_threshold=25,
                min_changed_percent=3.0, confirm_frames=2, cooldown_seconds=10,
                sample_fps=3, pre_roll_seconds=2, post_roll_seconds=5,
                retention_days=7, max_storage_mb=1024, areas=[],
                show_live_time=False, record_timestamp=False, timestamp_timezone="local",
                continuous_enabled=False, continuous_segment_seconds=60, continuous_fps=30, recording_directory="")
RANGES = dict(pixel_threshold=(1, 255), min_changed_percent=(0.1, 100),
              confirm_frames=(1, 10), cooldown_seconds=(1, 3600), sample_fps=(1, 10),
              pre_roll_seconds=(0, 5), post_roll_seconds=(1, 30),
              retention_days=(1, 365), max_storage_mb=(10, 100000),
              continuous_segment_seconds=(10, 600), continuous_fps=(1, 60))
INTEGER_KEYS = set(RANGES) - {'min_changed_percent'}
OPENER = build_opener(ProxyHandler({}))


def validate_settings(value):
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('Unknown settings')
    result = dict(DEFAULTS, **value)
    for key in ['enabled', 'visual_alert', 'save_snapshot', 'save_video', 'webhook_enabled', 'show_live_time', 'record_timestamp', 'continuous_enabled']:
        if type(result[key]) is not bool:
            raise ValueError(key + ' must be true or false')
    for key, (low, high) in RANGES.items():
        number = result[key]
        if type(number) not in (int, float) or not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f'{key} must be between {low} and {high}')
        if key in INTEGER_KEYS and int(number) != number:
            raise ValueError(key + ' must be an integer')
        result[key] = int(number) if key in INTEGER_KEYS else float(number)
    directory = result['recording_directory']
    if not isinstance(directory, str) or len(directory) > 4096 or any(ord(c) < 32 for c in directory):
        raise ValueError('Invalid recording directory')
    if directory and not Path(directory).expanduser().is_absolute():
        raise ValueError('Recording directory must be an absolute path, or empty for the system default')
    if result['timestamp_timezone'] not in ('local', 'UTC'):
        raise ValueError('Choose camera local time or UTC')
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


def frame_time(stamp):
    local = datetime.datetime.fromtimestamp(stamp).astimezone()
    return dict(unix=stamp, local=local.strftime('%Y-%m-%d %H:%M:%S %Z'))


def draw_timestamp(image, stamp, settings):
    if settings['timestamp_timezone'] == 'UTC':
        text = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    else:
        text = frame_time(stamp)['local']
    image = image.convert('RGB')
    draw = ImageDraw.Draw(image)
    size = max(8, min(32, image.height // 24))
    while True:
        try:
            font = ImageFont.truetype('DejaVuSansMono.ttf', size)
        except OSError:
            font = ImageFont.load_default()
        box = draw.textbbox((0, 0), text, font=font)
        if box[2] - box[0] <= image.width - 12 or size <= 6:
            break
        size -= 1
    width, height = box[2] - box[0], box[3] - box[1]
    draw.rectangle((3, 3, min(image.width - 1, width + 11), height + 11), fill='black')
    draw.text((7 - box[0], 7 - box[1]), text, font=font, fill='white')
    return image


def timestamped_jpeg(jpeg, stamp, settings):
    if not settings['record_timestamp']:
        return jpeg
    with Image.open(io.BytesIO(jpeg)) as original:
        image = draw_timestamp(original, stamp, settings)
        output = io.BytesIO()
        image.save(output, format='JPEG', quality=90)
        return output.getvalue()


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
        self.state = Path(state).expanduser().resolve()
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.default_events = self.state / 'events'
        self.default_events.mkdir(exist_ok=True, mode=0o700)
        self.config_path = self.state / 'settings.json'
        self.lock = threading.RLock()
        self.prune_lock = threading.Lock()
        self.frame_ready = threading.Condition(self.lock)
        self.settings = validate_settings(json.loads(self.config_path.read_text()) if self.config_path.exists() else {})
        self.events = self.events_for(self.settings)
        self.storage_error = ''
        try:
            prepare_directory(self.events, allow_legacy=not self.settings['recording_directory'])
        except (OSError, ValueError):
            self.storage_error = 'Selected recording folder is unavailable or not writable'
        self.revision = 0
        self.source = source
        self.stop = threading.Event()
        self.latest = None
        self.sequence = 0
        self.status = dict(camera_ok=False, camera_error='', motion=False, scores=[],
                           triggered_areas=[], last_event=None, webhook_status='Not sent',
                           recording=False, recording_error=self.storage_error, size=None, capture_time=None, capture_local_time=None, continuous_active=False, continuous_state='Stopped',
                           continuous_actual_fps=0, continuous_error='', continuous_segment=None)
        self.active_clip = None
        self.protected_clips = set()
        self.recent = collections.deque()
        self.jobs = queue.Queue(maxsize=8)
        self.last_event = 0
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.job_worker = threading.Thread(target=self.run_jobs, daemon=True)
        self.ffmpeg = shutil.which('ffmpeg')
        self.continuous = ContinuousRecorder(self, draw_timestamp, frame_time, atomic_json)
        if start:
            self.job_worker.start()
            self.worker.start()
            self.continuous.thread.start()

    def events_for(self, settings):
        return Path(settings['recording_directory']).expanduser().resolve() if settings['recording_directory'] else self.default_events

    def recording_folder(self, settings):
        return prepare_directory(self.events_for(settings), allow_legacy=not settings['recording_directory'])

    def get_settings(self):
        with self.lock:
            return json.loads(json.dumps(self.settings))

    def save_settings(self, value, check_storage=True):
        settings = validate_settings(value)
        if settings['save_video'] and not self.ffmpeg:
            raise ValueError('Install ffmpeg on the server before enabling video clips')
        if settings['continuous_enabled'] and not continuous_available():
            raise ValueError('Install python3-av to enable continuous recording')
        with self.lock:
            if check_storage:
                try:
                    directory = self.recording_folder(settings)
                except (OSError, ValueError) as error:
                    raise ValueError(str(error)) from None
            else:
                directory = self.events_for(settings)
            if settings['recording_directory']:
                settings['recording_directory'] = str(directory)
            if self.config_path.exists():
                shutil.copy2(self.config_path, self.state / 'settings.json.bak')
            atomic_json(self.config_path, settings)
            self.settings = settings
            self.events = directory
            if check_storage:
                self.storage_error = ''
                self.status['recording_error'] = ''
            self.revision += 1
        return settings

    def public_status(self):
        with self.lock:
            result = dict(self.status)
            result.update(enabled=self.settings['enabled'], visual_alert=self.settings['visual_alert'],
                          ffmpeg_available=bool(self.ffmpeg), sequence=self.sequence,
                          show_live_time=self.settings['show_live_time'],
                          timestamp_timezone=self.settings['timestamp_timezone'],
                          continuous_enabled=self.settings['continuous_enabled'],
                          continuous_available=continuous_available(), recording_directory=str(self.events),
                          default_recording_directory=str(self.default_events), storage_error=self.storage_error)
            return result

    def event_info(self, directory):
        event = json.loads((directory / 'event.json').read_text())
        event['snapshot_url'] = f'/events/{directory.name}/snapshot.jpg' if (directory / 'snapshot.jpg').exists() else None
        video_id = event.get('video_event_id', directory.name)
        if not re.fullmatch(r'\d{8}T\d{6}-[0-9a-f]{8}', video_id):
            raise ValueError('Invalid video ID')
        video_path = directory.parent / video_id
        event['video_url'] = f'/events/{video_id}/clip.mp4' if (video_path / 'clip.mp4').exists() else None
        event['timeline_url'] = f'/events/{video_id}/timeline.json' if (video_path / 'timeline.json').exists() else None
        event['playback_url'] = f'/playback.html?event={directory.name}' if event['video_url'] else None
        event['clip_id'] = video_id
        event['has_clip'] = any((video_path / name).exists() for name in ('clip.mp4', 'clip.mjpeg', 'clip.tmp.mp4'))
        with self.lock:
            event['snapshot_deletable'] = bool(event['snapshot_url']) and directory not in self.protected_clips
            event['clip_deletable'] = event['has_clip'] and video_path not in self.protected_clips
            event['video_pending'] = video_path in self.protected_clips or (video_path / 'clip.mjpeg').exists()
        return event

    def delete_media(self, identity, media):
        if not re.fullmatch(r'\d{8}T\d{6}-[0-9a-f]{8}', identity) or media not in ('snapshot', 'clip'):
            raise ValueError('Invalid recording or media type')
        # Share retention's lock and keep settings/active-clip checks stable until
        # unlink completes. Only known media files inside managed events are touched.
        with self.prune_lock, self.lock:
            directory = self.events / identity
            if not managed_event(directory):
                raise FileNotFoundError('Recording not found')
            event = self.event_info(directory)
            target = directory if media == 'snapshot' else directory.parent / event['clip_id']
            if not managed_event(target):
                raise FileNotFoundError('Recording not found')
            if target in self.protected_clips:
                raise RuntimeError('Recording is active or processing; try again after it finishes')
            names = ('snapshot.jpg',) if media == 'snapshot' else ('clip.mp4', 'clip.mjpeg', 'clip.tmp.mp4', 'timeline.json')
            paths = [target / name for name in names if (target / name).exists() or (target / name).is_symlink()]
            if not paths:
                raise FileNotFoundError('Media already removed or unavailable')
            for path in paths:
                path.unlink()
            return dict(deleted=media, clip_id=event['clip_id'], event=self.event_info(directory))

    def list_events(self, before=None, kind=None):
        result = []
        if not self.events.is_dir():
            return result
        for directory in sorted(self.events.iterdir(), reverse=True):
            if not managed_event(directory) or (before and directory.name >= before):
                continue
            try:
                event = self.event_info(directory)
                if kind and event.get('recording_type', 'motion') != kind:
                    continue
                result.append(event)
            except (OSError, ValueError):
                continue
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
        root = self.events_for(settings)
        if not root.is_dir():
            return
        for path in root.iterdir():
            if managed_event(path):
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
            atomic_json(clip['path'] / 'timeline.json', dict(fps=clip['fps'], frames=clip['frames'],
                burned_in=clip['settings']['record_timestamp'], timestamp_timezone=clip['settings']['timestamp_timezone']))
            with self.lock:
                self.status['recording'] = False
            if not self.queue_job(('video', clip)):
                (clip['path'] / 'clip.mjpeg').unlink(missing_ok=True)
                with self.lock:
                    self.protected_clips.discard(clip['path'])

    def append_clip_frame(self, clip, jpeg, captured_at):
        clip['stream'].write(timestamped_jpeg(jpeg, captured_at, clip['settings']))
        clip['frames'].append(frame_time(captured_at))

    def trigger(self, jpeg, scores, triggered, settings, now, captured_at=None):
        captured_at = time.time() if captured_at is None else captured_at
        event_id = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        event = dict(id=event_id, timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                     areas=[index + 1 for index in triggered], changed_percent=scores)
        if settings['save_video'] and self.active_clip:
            event['video_event_id'] = self.active_clip['path'].name
        with self.lock:
            self.status['last_event'] = event
        if settings['save_snapshot'] or settings['save_video']:
            path = self.recording_folder(settings) / event_id
            path.mkdir(mode=0o700)
            atomic_json(path / 'event.json', event)
            if settings['save_snapshot']:
                (path / 'snapshot.jpg').write_bytes(timestamped_jpeg(jpeg, captured_at, settings))
            if settings['save_video'] and not self.active_clip:
                with self.lock:
                    self.protected_clips.add(path)
                stream = (path / 'clip.mjpeg').open('wb')
                self.active_clip = dict(path=path, stream=stream, fps=settings['sample_fps'],
                                        until=now + settings['post_roll_seconds'], settings=settings, frames=[])
                for stamp, capture_stamp, frame in self.recent:
                    if now - stamp <= settings['pre_roll_seconds']:
                        self.append_clip_frame(self.active_clip, frame, capture_stamp)
                self.append_clip_frame(self.active_clip, jpeg, captured_at)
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
            with self.lock:
                settings = json.loads(json.dumps(self.settings))
                current_revision = self.revision
            try:
                with OPENER.open(self.source, timeout=4) as response:
                    jpeg = response.read(16 * 1024 * 1024 + 1)
                if len(jpeg) > 16 * 1024 * 1024:
                    raise ValueError('Camera frame too large')
                captured_at = time.time()
                current, current_size = gray_image(jpeg)
                now = time.monotonic()
                changed_config = revision != current_revision
                revision = current_revision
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
                                       motion=bool(triggered), triggered_areas=triggered,
                                       capture_time=captured_at, capture_local_time=frame_time(captured_at)['local'])
                    self.frame_ready.notify_all()
                if self.active_clip:
                    self.append_clip_frame(self.active_clip, jpeg, captured_at)
                    if now >= self.active_clip['until'] or not settings['enabled']:
                        self.finish_clip()
                if triggered and now - self.last_event >= settings['cooldown_seconds']:
                    try:
                        self.trigger(jpeg, scores, triggered, settings, now, captured_at)
                    except (OSError, ValueError):
                        with self.lock:
                            self.status['recording_error'] = 'Could not save event; check recording folder and storage'
                    self.last_event = now
                self.recent.append((now, captured_at, jpeg))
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
        if self.continuous.thread.is_alive():
            self.continuous.thread.join(timeout=8)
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

    def send_media(self, target):
        if not target.is_file():
            self.send(404, {'error': 'Recording not found'})
            return
        size = target.stat().st_size
        start, end, partial = 0, size - 1, False
        requested = self.headers.get('Range')
        if requested:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', requested)
            try:
                if not match or not any(match.groups()) or not size:
                    raise ValueError()
                left, right = match.groups()
                if left:
                    start = int(left)
                    end = min(size - 1, int(right)) if right else size - 1
                else:
                    suffix = int(right)
                    if suffix <= 0:
                        raise ValueError()
                    start = max(0, size - suffix)
                if start >= size or start > end:
                    raise ValueError()
                partial = True
            except ValueError:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
        self.send_response(206 if partial else 200)
        self.send_header('Content-Type', {'.mp4': 'video/mp4', '.jpg': 'image/jpeg', '.json': 'application/json'}[target.suffix])
        self.send_header('Accept-Ranges', 'bytes')
        if partial:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        remaining = max(0, end - start + 1)
        self.send_header('Content-Length', str(remaining))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        with target.open('rb') as source:
            source.seek(start)
            while remaining:
                data = source.read(min(65536, remaining))
                if not data:
                    break
                self.wfile.write(data)
                remaining -= len(data)

    def do_GET(self):
        service = self.server.service
        path = urlsplit(self.path).path
        try:
            if path == '/api/settings':
                self.send(200, service.get_settings())
            elif path == '/api/status':
                self.send(200, service.public_status())
            elif path == '/api/events':
                query = parse_qs(urlsplit(self.path).query)
                before = query.get('before', [None])[0]
                kind = query.get('kind', ['all'])[0]
                if (before and not re.fullmatch(r'\d{8}T\d{6}-[0-9a-f]{8}', before)) or kind not in ('all', 'motion', 'continuous'):
                    self.send(400, {'error': 'Invalid recording page/filter'})
                else:
                    self.send(200, service.list_events(before, None if kind == 'all' else kind))
            elif re.fullmatch(r'/api/events/\d{8}T\d{6}-[0-9a-f]{8}', path):
                try:
                    self.send(200, service.event_info(service.events / path.rsplit('/', 1)[1]))
                except (OSError, ValueError):
                    self.send(404, {'error': 'Event not found'})
            elif path == '/time.js':
                self.send(200, (Path(__file__).parent.parent / 'www/time.js').read_bytes(), 'application/javascript')
            elif path == '/api/preview.jpg':
                with service.lock:
                    jpeg = service.latest if service.status['camera_ok'] else None
                self.send(200, jpeg, 'image/jpeg') if jpeg else self.send(503, {'error': 'Camera unavailable'})
            elif path in ('/', '/motion.js', '/motion.css', '/playback.html', '/playback.js'):
                name = {'/': 'index.html', '/motion.js': 'motion.js', '/motion.css': 'motion.css', '/playback.html': 'playback.html', '/playback.js': 'playback.js'}[path]
                mime = {'index.html': 'text/html; charset=utf-8', 'motion.js': 'application/javascript', 'motion.css': 'text/css', 'playback.html': 'text/html; charset=utf-8', 'playback.js': 'application/javascript'}[name]
                self.send(200, (Path(__file__).parent / name).read_bytes(), mime)
            elif re.fullmatch(r'/events/\d{8}T\d{6}-[0-9a-f]{8}/(snapshot\.jpg|clip\.mp4|timeline\.json)', path):
                self.send_media(service.events / path.removeprefix('/events/'))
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
        delete_match = re.fullmatch(r'/api/events/(\d{8}T\d{6}-[0-9a-f]{8})/delete', urlsplit(self.path).path)
        if not delete_match and urlsplit(self.path).path not in ('/api/settings', '/api/recording'):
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
            if delete_match:
                if not isinstance(value, dict) or set(value) != {'media'} or value['media'] not in ('snapshot', 'clip'):
                    raise ValueError('Choose snapshot or clip to delete')
                self.send(200, self.server.service.delete_media(delete_match.group(1), value['media']))
                return
            if urlsplit(self.path).path == '/api/recording':
                if not isinstance(value, dict) or set(value) != {'enabled'} or type(value['enabled']) is not bool:
                    raise ValueError('Recording requires an enabled boolean')
                settings = self.server.service.get_settings()
                settings['continuous_enabled'] = value['enabled']
                value = settings
            check_storage = not (urlsplit(self.path).path == '/api/recording' and not value['continuous_enabled'])
            self.send(200, self.server.service.save_settings(value, check_storage=check_storage))
        except (ValueError, TypeError) as error:
            self.send(400, {'error': str(error)})
        except FileNotFoundError:
            self.send(404, {'error': 'Media already removed or unavailable'})
        except RuntimeError as error:
            self.send(409, {'error': str(error)})
        except OSError:
            self.send(500, {'error': 'Could not remove media; check recording directory permissions'})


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
