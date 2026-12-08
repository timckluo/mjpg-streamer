"""Full-stream rolling MP4 recording, independent of the motion sampler."""
import datetime
from fractions import Fraction
import math
import re
import shutil
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import ProxyHandler, build_opener
import uuid

try:
    import av
except ImportError:
    av = None

OPENER = build_opener(ProxyHandler({}))
TIME_BASE = Fraction(1, 90000)


def available():
    if av is None:
        return False
    try:
        av.codec.Codec('libx264', 'w')
        return True
    except Exception:
        return False


def stream_url(source):
    parts = urlsplit(source)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    action = query.get('action', '')
    if not re.fullmatch(r'snapshot(?:_\d+)?', action):
        raise ValueError('Continuous recording requires an MJPG-streamer snapshot source')
    query['action'] = action.replace('snapshot', 'stream', 1)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))


def read_frames(response, stop):
    """Consume bounded multipart JPEG frames without opening another camera device."""
    headers = {}
    header_size = 0
    while not stop.is_set():
        line = response.readline(4097)
        if not line:
            return
        header_size += len(line)
        if len(line) > 4096 or header_size > 16384:
            raise ValueError('MJPEG header too large')
        line = line.strip()
        if line.startswith(b'--'):
            headers = {}
        elif not line and b'content-length' in headers:
            length = int(headers[b'content-length'])
            if not 0 < length <= 16 * 1024 * 1024:
                raise ValueError('Invalid JPEG frame size')
            data = bytearray()
            while len(data) < length and not stop.is_set():
                chunk = response.read(min(65536, length - len(data)))
                if not chunk:
                    return
                data.extend(chunk)
            if len(data) != length:
                return
            try:
                stamp = float(headers.get(b'x-timestamp', b'0'))
            except ValueError:
                stamp = 0
            yield bytes(data), stamp
            headers, header_size = {}, 0
        elif b':' in line:
            key, value = line.split(b':', 1)
            headers[key.lower()] = value.strip()


class ContinuousRecorder:
    def __init__(self, service, draw_timestamp, frame_time, atomic_json):
        self.service = service
        self.draw_timestamp = draw_timestamp
        self.frame_time = frame_time
        self.atomic_json = atomic_json
        self.thread = threading.Thread(target=self.run, name='continuous-recorder', daemon=True)
        self.segment = None
        self.frames_written = 0
        self.meter_started = time.monotonic()
        self.next_frame = None

    def update(self, **values):
        with self.service.lock:
            self.service.status.update(values)

    def open_segment(self, frame, stamp, settings):
        if shutil.disk_usage(self.service.recording_folder(settings)).free < 64 * 1024 * 1024:
            raise OSError('Low free space')
        identity = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        path = self.service.recording_folder(settings) / identity
        path.mkdir(mode=0o700)
        with self.service.lock:
            self.service.protected_clips.add(path)
        metadata = dict(id=identity, timestamp=datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).isoformat(),
                        areas=[], changed_percent=[], recording_type='continuous')
        container = None
        try:
            self.atomic_json(path / 'event.json', metadata)
            container = av.open(str(path / 'clip.tmp.mp4'), 'w', options={'movflags': '+faststart'})
            stream = container.add_stream('libx264', rate=settings['continuous_fps'])
            stream.width = frame.width + frame.width % 2
            stream.height = frame.height + frame.height % 2
            stream.pix_fmt = 'yuv420p'
            stream.time_base = TIME_BASE
            stream.codec_context.time_base = TIME_BASE
            stream.options = {'preset': 'ultrafast', 'tune': 'zerolatency', 'crf': '23'}
        except Exception:
            if container is not None:
                container.close()
            with self.service.lock:
                self.service.protected_clips.discard(path)
            raise
        self.segment = dict(path=path, container=container, stream=stream, settings=settings,
                            width=frame.width, height=frame.height, frames=[], first=stamp,
                            started=time.monotonic(), pts=-1, metadata=metadata)
        self.update(continuous_active=True, continuous_state='Recording', continuous_error='',
                    continuous_segment=identity)

    def close_segment(self):
        segment = self.segment
        if segment is None:
            return
        self.segment = None
        try:
            for packet in segment['stream'].encode():
                segment['container'].mux(packet)
            segment['container'].close()
            if segment['frames']:
                self.atomic_json(segment['path'] / 'timeline.json', dict(
                    fps=segment['settings']['continuous_fps'], frames=segment['frames'],
                    burned_in=segment['settings']['record_timestamp'],
                    timestamp_timezone=segment['settings']['timestamp_timezone'], variable_frame_rate=True))
                metadata = segment['metadata']
                metadata.update(frame_count=len(segment['frames']), duration_seconds=segment['frames'][-1]['offset'] + 1 / segment['settings']['continuous_fps'],
                                end_timestamp=datetime.datetime.fromtimestamp(segment['frames'][-1]['unix'], datetime.timezone.utc).isoformat())
                self.atomic_json(segment['path'] / 'event.json', metadata)
                (segment['path'] / 'clip.tmp.mp4').replace(segment['path'] / 'clip.mp4')
        except Exception:
            try:
                segment['container'].close()
            except Exception:
                pass
            self.update(continuous_error='Could not finalize continuous clip; check server storage')
        finally:
            with self.service.lock:
                self.service.protected_clips.discard(segment['path'])
            self.update(continuous_active=False, continuous_segment=None)
            self.service.prune(self.service.get_settings())

    def record(self, frame, stamp, settings):
        now = time.monotonic()
        segment = self.segment
        # Recording parameters, dimensions and timestamp options define a segment.
        keys = ['continuous_fps', 'continuous_segment_seconds', 'record_timestamp', 'timestamp_timezone', 'recording_directory']
        if segment and (any(segment['settings'][key] != settings[key] for key in keys)
                        or (frame.width, frame.height) != (segment['width'], segment['height'])
                        or now - segment['started'] >= settings['continuous_segment_seconds']):
            self.close_segment()
            self.next_frame = None
        if self.segment is None:
            self.open_segment(frame, stamp, settings)
        segment = self.segment
        if settings['record_timestamp']:
            frame = av.VideoFrame.from_image(self.draw_timestamp(frame.to_image(), stamp, settings))
        frame = frame.reformat(width=segment['stream'].width, height=segment['stream'].height, format='yuv420p')
        pts = max(segment['pts'] + 1, round((stamp - segment['first']) / TIME_BASE))
        frame.pts, frame.time_base = pts, TIME_BASE
        for packet in segment['stream'].encode(frame):
            segment['container'].mux(packet)
        segment['pts'] = pts
        info = self.frame_time(stamp)
        info['offset'] = float(pts * TIME_BASE)
        segment['frames'].append(info)
        self.frames_written += 1
        elapsed = now - self.meter_started
        if elapsed >= 1:
            self.update(continuous_actual_fps=round(self.frames_written / elapsed, 1))
            self.frames_written, self.meter_started = 0, now
            self.service.prune(settings)
            if shutil.disk_usage(self.service.recording_folder(settings)).free < 64 * 1024 * 1024:
                raise OSError('Low free space')
            path = segment['path'] / 'clip.tmp.mp4'
            # Rotate early if an active file approaches the shared storage budget.
            if path.exists() and path.stat().st_size >= settings['max_storage_mb'] * 1024 * 1024 * .75:
                self.close_segment()
                self.next_frame = None

    def run(self):
        while not self.service.stop.is_set():
            settings = self.service.get_settings()
            if not settings['continuous_enabled']:
                self.close_segment()
                self.update(continuous_active=False, continuous_state='Stopped', continuous_actual_fps=0)
                self.service.stop.wait(.2)
                continue
            if not available():
                self.update(continuous_state='Unavailable', continuous_error='Install python3-av with libx264 support')
                self.service.stop.wait(1)
                continue
            self.update(continuous_state='Connecting', continuous_error='')
            try:
                source = stream_url(self.service.source)
                self.next_frame = None
                self.frames_written, self.meter_started = 0, time.monotonic()
                decoder = av.CodecContext.create('mjpeg', 'r')
                offset = time.time() - time.monotonic()
                with OPENER.open(source, timeout=4) as response:
                    for jpeg, source_stamp in read_frames(response, self.service.stop):
                        settings = self.service.get_settings()
                        if not settings['continuous_enabled'] or self.service.stop.is_set():
                            break
                        now, mono = time.time(), time.monotonic()
                        if math.isfinite(source_stamp) and abs(source_stamp - now) < 86400:
                            stamp = source_stamp
                        elif math.isfinite(source_stamp) and source_stamp > 0 and abs(source_stamp - mono) < 86400:
                            stamp = source_stamp + offset
                        else:
                            stamp = now
                        fps = settings['continuous_fps']
                        if self.next_frame is not None and stamp < self.next_frame - .4 / fps:
                            continue
                        self.next_frame = max((self.next_frame if self.next_frame is not None else stamp) + 1 / fps, stamp)
                        for frame in decoder.decode(av.Packet(jpeg)):
                            self.record(frame, stamp, settings)
                if settings['continuous_enabled'] and not self.service.stop.is_set():
                    raise OSError('Camera stream ended')
            except Exception:
                self.update(continuous_state='Reconnecting', continuous_error='Recording interrupted; check camera and free storage')
            finally:
                self.close_segment()
            self.service.stop.wait(.5)
        self.close_segment()
        self.update(continuous_active=False, continuous_state='Stopped', continuous_actual_fps=0)
