# mjpg-streamer

A fork of [jacksonliam/mjpg-streamer](https://github.com/jacksonliam/mjpg-streamer)
with live webcam resolution controls, configurable motion detection, and repaired
RTSP and UDP output plugins. MJPG-streamer copies JPEG frames from input plugins
to one or more output plugins, keeping camera capture separate from delivery.

**TESTED PLATFORM: Raspberry Pi 5 running Raspberry Pi OS only.**
The changes in this fork have not been validated on other hardware or operating
systems. Webcam integration was tested with a **Creative Live! Cam Sync 1080p**.
Inherited upstream plugins are not a claim of compatibility with Raspberry Pi 5.

## Changes in this fork

- **1080p default:** `input_uvc` defaults to 1920×1080 MJPEG. An explicit
  `-r WIDTHxHEIGHT` overrides it; `start-1080p.sh` requests 30 fps.
- **Live resolution selection:** the Stream and Control pages list the webcam's
  advertised modes and switch resolution without restarting the HTTP server.
  The tested webcam exposes 11 modes. Changes affect all viewers; restarting
  restores the startup resolution. All six sidebars also show live camera FPS
  below Version info.
- **Configurable motion detection:** a server-side companion continues monitoring
  when the browser closes. Draw up to 12 detection rectangles, adjust sensitivity,
  confirmation frames and cooldown, and save shared settings. Normalized areas
  survive resolution changes.
- **Optional date/time display:** enable the camera clock in the Stream page or
  capture time in the motion preview, with camera-local time or UTC. The recorded
  player can show per-frame capture times while pausing, seeking, or changing speed.
  A separate option embeds timestamps permanently in new snapshots and MP4 clips.
- **Independent motion responses:** enable visual alerts, event snapshots, MP4
  clips with before/after capture, and JSON webhook notifications separately.
  Recording retention and storage limits are configurable. Detection and
  recording start **off**; webhook delivery requires a receiver URL.
- **Continuous recording:** record the full MJPEG stream independently of motion
  detection, with rolling H.264 MP4 segments, a configurable frame-rate limit,
  Start/Stop controls, retention, and timestamp-aware playback. Choose a dedicated
  recording directory; the default is `~/.local/state/mjpg-motion/events`.
- **Working RTSP output:** JPEG over RTP with TCP or UDP transport, multiple
  clients, reconnects, IPv4/IPv6, and independent plugin instances.
- **Working UDP snapshot trigger:** filename requests save fresh JPEGs inside a
  configured directory, with atomic writes and recoverable errors. This is a
  snapshot trigger, not a continuous UDP video stream.
- **Safer capture and shutdown:** frame buffers grow for larger resolutions;
  synchronized UVC/file input cleanup and thread joins prevent multi-output
  shutdown races.

Motion detection is available from **every sidebar** in the original web UI.
It detects image changes, not people or objects; lighting changes and camera
movement can trigger it.

## Build and install on the tested platform

Install the compiler, JPEG/GStreamer development libraries, and optional motion
and recording dependencies. When upgrading an existing installation, stop the
streamer before replacing its installed binaries or plugins.

```sh
sudo apt-get install build-essential cmake pkg-config libjpeg-dev \
  libgstrtspserver-1.0-dev libgstreamer-plugins-base1.0-dev \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  python3-numpy python3-pil python3-av ffmpeg

git clone https://github.com/timckluo/mjpg-streamer.git
cd mjpg-streamer/mjpg-streamer-experimental
cmake -S . -B _build -DCMAKE_BUILD_TYPE=Release
cmake --build _build --parallel 2
sudo cmake --install _build
```

CMake enables plugins whose dependencies are available. RTSP requires the
GStreamer RTSP-server and app libraries, plus the runtime RTP/JPEG payloader.
Other optional upstream plugins may need additional libraries.

## Start the camera and web UI

From `mjpg-streamer-experimental/`:

```sh
./start-1080p.sh
```

Open `http://CAMERA-HOST:8080/stream.html` for the stream and resolution selector,
or `http://CAMERA-HOST:8080/control.htm` for camera controls.

For a different device or startup resolution:

```sh
mjpg_streamer -i 'input_uvc.so -d /dev/video0 -r 1280x720 -f 30' \
  -o 'output_http.so -w ./www -p 8080'
```

### Run the camera as a systemd service

After building and installing, prepare the account, installed web assets and unit:

```sh
sudo ./scripts/install-service.sh _build
# Stop any manually launched streamer using this camera first.
sudo systemctl enable --now mjpg_streamer@video0.service
```

The generated template uses the CMake prefix for both the executable and webroot:
`/usr/local/share/mjpg-streamer/www` by default. The setup script installs that
folder before the service is used; do not create an empty webroot as a substitute.
For a `/usr` installation configure `-DCMAKE_INSTALL_PREFIX=/usr`; its webroot is
`/usr/share/mjpg-streamer/www`. The old underscore path is no longer used.
Re-run CMake and the setup script after updates. Check with
`systemctl status mjpg_streamer@video0` and `journalctl -u mjpg_streamer@video0`.
The service runs as `mjpg_streamer` with access through the `video` group.

### Motion dashboard

Keep the streamer running and start the companion in another terminal:

```sh
python3 motion/server.py --bind :: --port 8081
```

Open `http://CAMERA-HOST:8081/`, or choose **Motion detection** in a sidebar.
Draw areas, configure detection and responses, then click **Save settings & areas**.
With no areas, the whole image is monitored. Settings and recordings persist in
`~/.local/state/mjpg-motion/` by default.

The motion preview and event clips use the detection sampling rate (1–10 fps).
Continuous recording uses the full stream with its own frame-rate limit (default
30 fps), even with detection off. Save its segment length and storage options,
then press **Start recording**; **Stop recording** finalizes the current segment.
The saved recording preference survives dashboard closure and service restarts. Webhooks send event metadata
as JSON, without images. Telegram/Discord endpoints that require their own
payload format need an adapter.

See the [motion guide](mjpg-streamer-experimental/motion/README.md) for all
settings, storage behavior, webhook format, and the p6 systemd installation example.
Adjust the example service's user and paths for your machine.

**Recordings & events** initially loads 50 items. Use **Load 50 more** above or
below the list to append older items, with no 50-item viewing limit. The loaded
count and end-of-list status are shown. Expanded lists stay in place during
background updates; **Newest** or changing the filter starts a fresh list.
Use **Delete snapshot** or **Delete clip** on an item and confirm to permanently
remove that media. Other media and event metadata are kept. Clip deletion also
removes its timestamp sidecar and affects any motion events sharing that clip.
Active recordings and clips being processed cannot be deleted.

### Date/time during live viewing and playback

On the **Stream** page, enable **Show date & time** and choose camera-local time
or UTC. This preference is saved in that browser. The clock follows p6's server
clock; it does not rely on the viewing computer's wall clock.

In the motion dashboard, use **Date & time display** and save settings to enable
capture time on its preview or permanently embed it in newly saved media.
Embedding defaults to off and re-encodes recorded frames, using additional CPU.
Motion analysis uses the original frames, so the clock itself does not cause
motion events. These live on-screen clocks are web UI overlays.

Use **Play clip** in Recordings & events for the recorded player. Its **Show recorded
date & time** toggle follows each frame's stored capture time, including the
pre-roll. Timestamps use a video text track so they also appear in video-only
fullscreen playback. New clips include a small `timeline.json` sidecar for this purpose;
keep it with the recording. Playback includes a seek bar, **±10 seconds** buttons,
**Fast forward** cycling through 2×/4×/8×/16× and back to 1×, and a 0.25×–16× speed
selector. **Jump to** accepts seconds or `m:ss` / `h:mm:ss`. The player's
**Fullscreen** button keeps these controls visible. Focus the player and use
Left/Right to skip 10 seconds (Shift: 60), Home/End, or `[` / `]` to change speed.
Browser support and decoding performance may limit the highest rates.
**Download MP4** provides the video file, including
embedded text when that option was enabled during capture. Embedded text is
permanent; the player's extra overlay can be toggled independently.

Older clips remain playable and show their event time plus elapsed playback
position because no per-frame capture times were stored for them.

### RTSP and UDP outputs

These are optional outputs selected when launching the streamer. The following
RTSP example listens on loopback at `rtsp://127.0.0.1:8554/stream`:

```sh
mjpg_streamer -i 'input_uvc.so -r 1920x1080 -f 30' \
  -o 'output_rtsp.so -l 127.0.0.1 -p 8554 -m /stream'
```

Choose a LAN interface with `--listen` when needed. For video over UDP, select
UDP transport in your RTSP player. The separate `output_udp` plugin instead
receives snapshot filename requests:

```sh
mkdir -p /tmp/camera-events
mjpg_streamer -i 'input_uvc.so -r 1920x1080' \
  -o 'output_udp.so -l 127.0.0.1 -p 9000 -f /tmp/camera-events'
```

Run only one process capturing a given camera. Add multiple `-o` arguments to
one launch to combine HTTP, RTSP, or UDP snapshot output.

## Plugin guides

| Plugin/component | Documentation |
| --- | --- |
| UVC webcam input | [input_uvc](mjpg-streamer-experimental/plugins/input_uvc/README.md) |
| HTTP output | [output_http](mjpg-streamer-experimental/plugins/output_http/README.md) |
| RTSP/RTP JPEG output — repaired | [output_rtsp](mjpg-streamer-experimental/plugins/output_rtsp/README.md) |
| UDP-triggered snapshots — repaired | [output_udp](mjpg-streamer-experimental/plugins/output_udp/README.md) |
| Motion detection and recording | [motion](mjpg-streamer-experimental/motion/README.md) |
| OpenCV input | [input_opencv](mjpg-streamer-experimental/plugins/input_opencv/README.md) |
| Legacy Raspberry Pi camera input | [input_raspicam](mjpg-streamer-experimental/plugins/input_raspicam/README.md) |
| SDL viewer output | [output_viewer](mjpg-streamer-experimental/plugins/output_viewer/README.md) |
| ZeroMQ output | [output_zmqserver](mjpg-streamer-experimental/plugins/output_zmqserver/README.md) |

Additional upstream plugins include `input_file`, `input_http`, `input_ptp2`, and
`output_file`. See the [component README](mjpg-streamer-experimental/README.md)
for plugin usage and source layout.

## Validation

From `mjpg-streamer-experimental/`, after building the plugins:

```sh
MJPG_BUILD_DIR="$PWD/_build" python3 -m unittest discover -s tests -v
python3 -m unittest discover -s motion/tests -v
node --check www/version.js
node tests/test_version_ui.cjs
node tests/test_time_ui.cjs
node tests/test_playback_fullscreen.cjs
node tests/test_playback_controls.cjs
node --check www/resolution.js
node --check motion/motion.js
node motion/tests/test_ui.cjs
node motion/tests/test_archive_ui.cjs
```

Tests require Python Pillow, NumPy, PyAV, FFmpeg/ffprobe, and Node.js for JavaScript
checks. Network tests use synthetic images and loopback listeners. Validation on
Raspberry Pi 5/Raspberry Pi OS included real RTSP decoding, IPv6, concurrent
outputs, reconnects, 1080p frames, shutdown, and sanitizer checks. Live webcam
checks also verified TCP/UDP RTSP playback and 640×480/1920×1080 switching.
**No other hardware or operating system has been validated for these changes.**

## Network access

Use a trusted LAN. The HTTP and motion interfaces provide access to the camera,
settings, and saved recordings; the motion service listens on IPv4/IPv6 by default.
The repaired RTSP and UDP plugins default to loopback and do not add authentication.
Use authenticated HTTPS or a suitable protected gateway for untrusted access.

## Authors and license

Originally created by Tom Stöveken, with contributions from many collaborators.
This fork builds on jacksonliam's fork of the original
[SourceForge project](https://sourceforge.net/projects/mjpg-streamer/).

Distributed under the **GNU General Public License, version 2**, without warranty.
See [LICENSE](mjpg-streamer-experimental/LICENSE).
