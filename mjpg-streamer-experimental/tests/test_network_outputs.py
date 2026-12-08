"""Real RTSP decoder/UDP socket tests using synthetic JPEGs, never the camera."""
import concurrent.futures
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from PIL import Image

BUILD = Path(os.environ.get('MJPG_BUILD_DIR', Path(__file__).resolve().parents[1] / '_build')).resolve()


def free_port(kind=socket.SOCK_STREAM, family=socket.AF_INET):
    with socket.socket(family, kind) as sock:
        sock.bind(('::1' if family == socket.AF_INET6 else '127.0.0.1', 0))
        return sock.getsockname()[1]


class NetworkOutputs(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.frames = self.root / 'frames'
        self.frames.mkdir()
        Image.new('RGB', (640, 480), '#336699').save(self.frames / 'frame.jpg', subsampling=2)
        self.processes = []
        self.logs = []

    def tearDown(self):
        errors = []
        for process, log in zip(self.processes, self.logs):
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    errors.append('Plugin shutdown hung')
            if process.returncode not in [0, 1]:
                errors.append(f'Unexpected streamer exit {process.returncode}: ' + self.log_text(log)[-8000:])
        for log in self.logs:
            log.close()
        self.temp.cleanup()
        self.assertEqual(errors, [])

    def plugin(self, name):
        return str(BUILD / 'plugins' / name / (name + '.so'))

    def launch(self, outputs):
        log = tempfile.TemporaryFile()
        self.logs.append(log)
        args = [str(BUILD / 'mjpg_streamer'), '-i', self.plugin('input_file') + ' -e -d 0.03 -f ' + str(self.frames)]
        for name, options in outputs:
            args.extend(['-o', self.plugin(name) + ' ' + options])
        process = subprocess.Popen(args, cwd=self.root, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=log)
        self.processes.append(process)
        return process, log

    def log_text(self, log):
        log.seek(0)
        return log.read().decode(errors='replace')

    def wait_tcp(self, process, log, port, family=socket.AF_INET):
        for _ in range(100):
            if process.poll() is not None:
                self.fail(self.log_text(log))
            try:
                with socket.socket(family, socket.SOCK_STREAM) as sock:
                    sock.settimeout(.1)
                    sock.connect(('::1' if family == socket.AF_INET6 else '127.0.0.1', port))
                    return
            except OSError:
                time.sleep(.05)
        self.fail('RTSP listener unavailable: ' + self.log_text(log))

    def request(self, port, data, family=socket.AF_INET):
        with socket.socket(family, socket.SOCK_DGRAM) as client:
            client.settimeout(3)
            client.sendto(data, ('::1' if family == socket.AF_INET6 else '127.0.0.1', port))
            return client.recv(4096)

    def wait_udp(self, process, log, port, family=socket.AF_INET):
        for _ in range(20):
            if process.poll() is not None:
                self.fail(self.log_text(log))
            try:
                return self.request(port, b'', family)
            except socket.timeout:
                pass
        self.fail('UDP listener unavailable')

    def decode(self, port, transport='tcp', family=socket.AF_INET, size=(640, 480), frames=5):
        host = '[::1]' if family == socket.AF_INET6 else '127.0.0.1'
        result = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
            '-rtsp_transport', transport, '-i', f'rtsp://{host}:{port}/stream',
            '-frames:v', str(frames), '-f', 'framemd5', '-'], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertNotIn(b'error', result.stderr.lower())
        self.assertRegex(result.stdout.decode(), r'#dimensions\s+0:\s+' + str(size[0]) + 'x' + str(size[1]))

    def test_udp_snapshots_bad_packets_and_command_quoting(self):
        port = free_port(socket.SOCK_DGRAM)
        script = self.root / 'on-save'
        script.write_text('#!/bin/sh\nprintf "%s\\n%s\\n" "$1" "$MJPG_FILE" > ' + str(self.root / 'command-result') + '\n')
        script.chmod(0o755)
        process, log = self.launch([('output_udp', f'-p {port} -f {self.root} -c {script}')])
        self.wait_udp(process, log, port)
        for bad in [b'', b'../outside.jpg', b'/tmp/outside.jpg', b'bad\0.jpg', b'a' * 1024, b'b' * 6000, b'new\nline.jpg']:
            self.assertTrue(self.request(port, bad).startswith(b'ERROR'), bad[:30])
        (self.root / 'blocked.jpg').mkdir()
        self.assertEqual(self.request(port, b'blocked.jpg'), b'ERROR snapshot failed')
        # Atomic replacement must not follow an existing symlink out of the folder.
        protected = self.frames / 'protected.txt'
        protected.write_text('keep')
        (self.root / 'link.jpg').symlink_to(protected)
        self.assertEqual(self.request(port, b'link.jpg'), b'link.jpg')
        self.assertEqual(protected.read_text(), 'keep')
        self.assertFalse((self.root / 'link.jpg').is_symlink())
        filename = b'$(touch injected).jpg'
        self.assertEqual(self.request(port, filename), filename)
        with Image.open(self.root / filename.decode()) as image:
            self.assertEqual(image.size, (640, 480))
        for _ in range(50):
            result_path = self.root / 'command-result'
            if result_path.exists() and result_path.read_text().splitlines() == [str(self.root / filename.decode())] * 2:
                break
            time.sleep(.05)
        expected = str(self.root / filename.decode())
        self.assertEqual((self.root / 'command-result').read_text().splitlines(), [expected, expected])
        self.assertFalse((self.root / 'injected').exists())
        # Legacy absolute names remain valid only inside --folder.
        absolute = str(self.root / 'absolute.jpg').encode()
        self.assertEqual(self.request(port, absolute), absolute)
        self.assertTrue((self.root / 'absolute.jpg').exists())

    def test_multiple_udp_instances_ipv6_and_shutdown(self):
        first, second = self.root / 'one', self.root / 'two'
        first.mkdir(); second.mkdir()
        p1, p2 = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_DGRAM, socket.AF_INET6)
        process, log = self.launch([('output_udp', f'-p {p1} -f {first}'),
                                    ('output_udp', f'-p {p2} -l ::1 -f {second}')])
        self.wait_udp(process, log, p1)
        self.wait_udp(process, log, p2, socket.AF_INET6)
        self.assertEqual(self.request(p1, b'one.jpg'), b'one.jpg')
        self.assertEqual(self.request(p2, b'two.jpg', socket.AF_INET6), b'two.jpg')
        self.assertTrue((first / 'one.jpg').exists())
        self.assertTrue((second / 'two.jpg').exists())
        self.assertFalse((first / 'two.jpg').exists())

    def test_rtsp_tcp_udp_reconnect_and_concurrent_output(self):
        rtsp, udp = free_port(), free_port(socket.SOCK_DGRAM)
        process, log = self.launch([('output_rtsp', f'-p {rtsp}'),
                                    ('output_udp', f'-p {udp} -f {self.root}')])
        self.wait_tcp(process, log, rtsp)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as clients:
            first = clients.submit(self.decode, rtsp, 'tcp')
            second = clients.submit(self.decode, rtsp, 'udp')
            self.assertEqual(self.request(udp, b'during-stream.jpg'), b'during-stream.jpg')
            first.result(); second.result()
        self.decode(rtsp, 'tcp')
        Image.new('RGB', (1920, 1080), '#663399').save(self.frames / 'new.tmp', format='JPEG', subsampling=2)
        (self.frames / 'new.tmp').replace(self.frames / 'frame.jpg')
        time.sleep(.15)
        self.decode(rtsp, 'tcp', size=(1920, 1080))
        self.assertEqual(self.request(udp, b'1080p.jpg'), b'1080p.jpg')
        with Image.open(self.root / '1080p.jpg') as image:
            self.assertEqual(image.size, (1920, 1080))
        self.assertIsNone(process.poll(), self.log_text(log))

    def test_multiple_rtsp_instances(self):
        first, second = free_port(), free_port()
        process, log = self.launch([('output_rtsp', f'-p {first}'),
                                    ('output_rtsp', f'-p {second}')])
        self.wait_tcp(process, log, first)
        self.wait_tcp(process, log, second)
        self.decode(first)
        self.decode(second)

    def test_shutdown_with_connected_rtsp_client(self):
        port = free_port()
        process, log = self.launch([('output_rtsp', f'-p {port}')])
        self.wait_tcp(process, log, port)
        with socket.create_connection(('127.0.0.1', port), timeout=5) as client:
            client.sendall((f'DESCRIBE rtsp://127.0.0.1:{port}/stream RTSP/1.0\r\n'
                            'CSeq: 1\r\nAccept: application/sdp\r\n\r\n').encode())
            self.assertIn(b'200 OK', client.recv(8192))
            process.send_signal(signal.SIGINT)
            self.assertEqual(process.wait(timeout=8), 0, self.log_text(log))

    def test_http_live_fps_stats_and_stalled_input(self):
        port = free_port()
        process, log = self.launch([('output_http', f'-p {port} -l 127.0.0.1')])
        self.wait_tcp(process, log, port)
        opener = build_opener(ProxyHandler({}))
        base = f'http://127.0.0.1:{port}'
        with opener.open(base + '/stats_0.json', timeout=4) as response:
            self.assertEqual(response.headers['Content-Type'], 'application/json')
            stats = json.load(response)
        self.assertEqual(stats['samples'], 8)
        self.assertAlmostEqual(stats['server_time_ms'] / 1000, time.time(), delta=2)
        self.assertIsInstance(stats['utc_offset_minutes'], int)
        self.assertGreater(stats['fps'], 15)
        self.assertLess(stats['fps'], 60)
        for invalid in ['99', '-1']:
            with self.assertRaises(HTTPError) as error:
                opener.open(base + '/stats_' + invalid + '.json', timeout=4)
            self.assertEqual(error.exception.code, 404)
        (self.frames / 'frame.jpg').unlink()
        time.sleep(.15)
        started = time.monotonic()
        with opener.open(base + '/stats_0.json', timeout=4) as response:
            self.assertIsNone(json.load(response)['fps'])
        self.assertLess(time.monotonic() - started, 3)
        with self.assertRaises(HTTPError) as error:
            opener.open(base + '/?action=snapshot', timeout=4)
        self.assertEqual(error.exception.code, 503)
        started = time.monotonic()
        with opener.open(base + '/?action=stream', timeout=4) as response:
            self.assertNotIn(b'\xff\xd8', response.read())
        self.assertLess(time.monotonic() - started, 3)

    def test_rtsp_ipv6(self):
        port = free_port(family=socket.AF_INET6)
        process, log = self.launch([('output_rtsp', f'-p {port} -l ::1')])
        self.wait_tcp(process, log, port, socket.AF_INET6)
        self.decode(port, family=socket.AF_INET6)

    def test_invalid_options_and_bind_conflicts_fail_at_startup(self):
        for plugin, options in [('output_udp', '-p 0'), ('output_udp', '-p 9000 -i -1'),
                                ('output_rtsp', '-p 99999'), ('output_rtsp', '-i -1')]:
            with self.subTest(plugin=plugin, options=options):
                process, log = self.launch([(plugin, options)])
                self.assertNotEqual(process.wait(timeout=5), 0, self.log_text(log))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
            occupied.bind(('127.0.0.1', 0))
            process, log = self.launch([('output_udp', '-p ' + str(occupied.getsockname()[1]))])
            self.assertNotEqual(process.wait(timeout=5), 0)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
            occupied.bind(('127.0.0.1', 0))
            occupied.listen()
            process, log = self.launch([('output_rtsp', '-p ' + str(occupied.getsockname()[1]))])
            self.assertNotEqual(process.wait(timeout=5), 0)


if __name__ == '__main__':
    unittest.main()
