mjpg-streamer
=============

Currently no issues are known, but since this software is quite young and not used widely it may cause problems. You must really know what you are doing, if you use this software. If you want to use the software you are obliged to check if the sourcecode does what you expect it to do and take the risk yourself to use it.


Usage
=====

When launching mjpg-streamer, you specify one or more input plugins and an output plugin. For example, to stream a V4L compatible webcam via an HTTP server (the most common use case), you
can do something like this:

	mjpg_streamer -i input_uvc.so -o output_http.so

Each plugin supports various options, you can view the plugin's options via its `--help` option:

	mjpg_streamer -i 'input_uvc.so --help'


More examples can be found in the start.sh bash script.

Plugin documentation
====================

Input plugins:

* input_file
* input_http
* input_opencv ([documentation](plugins/input_opencv/README.md))
* input_ptp2
* input_raspicam ([documentation](plugins/input_raspicam/README.md))
* input_uvc ([documentation](plugins/input_uvc/README.md))

Output plugins:

**The repaired RTSP and UDP output plugins have only been tested on Raspberry Pi 5
running Raspberry Pi OS. Other hardware and operating systems are unverified.**

* output_file
* output_http ([documentation](plugins/output_http/README.md))
* output_rtsp ([documentation](plugins/output_rtsp/README.md)): RTSP/RTP JPEG streaming
* output_udp ([documentation](plugins/output_udp/README.md)): UDP-triggered snapshots
* output_viewer ([documentation](plugins/output_viewer/README.md))


Local webcam default
====================

On p6, input_uvc defaults to 1920x1080 MJPEG for the Creative Live! Cam Sync 1080p.
Explicit `-r WIDTHxHEIGHT` options still override the default. Use `./start-1080p.sh`
from this directory to start the stream at 30 fps with the bundled web interface.

Rebuild with `make` and install with `sudo make install` after source updates.

### Live resolution selection

Open `http://p6:8080/stream.html` or `control.htm` and choose **Resolution**.
The selector lists the webcam's supported modes and applies changes immediately
to all viewers, without restarting the HTTP server. Other open selectors refresh
every five seconds. Changes are temporary; `start-1080p.sh` restores 1920x1080
on restart. A brief pause while the camera switches modes is normal.

After source changes, rebuild and install both plugins:

```sh
cmake --build _build --target input_uvc output_http -- -j2
sudo install -m 755 _build/plugins/input_uvc/input_uvc.so /usr/local/lib/mjpg-streamer/
sudo install -m 755 _build/plugins/output_http/output_http.so /usr/local/lib/mjpg-streamer/
```

Stop the streamer before replacing loaded plugins, then run `./start-1080p.sh`.
The HTTP command endpoint must remain enabled for live controls.

### Configurable motion detection

Open **Motion detection** from the Home or Stream page, or visit port `8081`.
The companion service supports multiple detection rectangles, visual alerts,
event snapshots, MP4 clips, and JSON webhook notifications. Each response is
independently configurable. See [motion/README.md](motion/README.md) for setup,
settings, storage limits, and tests. Detection and recording start disabled.

### Optional time display

The Stream page has a per-browser **Show date & time** toggle (camera-local/UTC).
The motion dashboard adds saved preview and recording timestamp options.
New MP4 clips store per-frame capture times for the optional **Play clip** clock;
a separate checkbox permanently embeds time in new snapshots and clips.
See the [project README](../README.md#datetime-during-live-viewing-and-playback)
and [motion guide](motion/README.md#optional-capture-timestamps) for details.

## Continuous recording and service installation

The motion dashboard now supports independent full-stream continuous recording,
rolling MP4 segments, Start/Stop controls, archive pagination and filters. Install
`python3-av` for this option. The recording directory is configurable; leave it
blank for `~/.local/state/mjpg-motion/events` under the companion service user.
See the [motion guide](motion/README.md#continuous-recording-and-storage).

After building and installing, run `sudo ./scripts/install-service.sh _build`
to install the web assets and prefix-correct systemd template and create its
service account. Stop any manual camera process, then run
`sudo systemctl enable --now mjpg_streamer@video0.service`. The default installed
webroot is `/usr/local/share/mjpg-streamer/www`; CMake generates matching paths
for other prefixes. The old `/usr/share/mjpg_streamer/www` path is not required.
**These changes have only been tested on Raspberry Pi 5 with Raspberry Pi OS.**
