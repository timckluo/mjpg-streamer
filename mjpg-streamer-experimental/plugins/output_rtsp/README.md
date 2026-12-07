# RTSP output

**Tested platform: Raspberry Pi 5 running Raspberry Pi OS only.** These repairs
have not been validated on other hardware or operating systems.

Streams JPEG input as RTP/JPEG through a real GStreamer RTSP server. Supports
RTSP control, RTP over UDP or interleaved TCP, shared clients, IPv4/IPv6,
reconnection, and updated JPEG dimensions. JPEG frames are packetized directly;
there is no video encoder or second camera capture.

## Build

Install the development libraries and RTP/JPEG runtime elements. On Debian:

```sh
sudo apt install libgstrtspserver-1.0-dev libgstreamer-plugins-base1.0-dev \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good
cmake -S . -B _build
cmake --build _build --target output_rtsp
```

CMake disables this plugin when GStreamer development packages are absent.
Missing runtime elements or an occupied listen port fail at initialization,
rather than creating a worker that silently exits.

## Run

```sh
mjpg_streamer -i 'input_uvc.so -r 1920x1080 -f 30' \
  -o 'output_rtsp.so -l 127.0.0.1 -p 8554 -m /stream'
ffplay -rtsp_transport tcp rtsp://127.0.0.1:8554/stream
```

Options: `--listen/-l`, `--port/-p`, `--mount/-m`, and `--input/-i`.
Defaults are loopback, port **8554**, mount **/stream**, and input **0**.
Set `-l 0.0.0.0` or an interface address to serve LAN clients; use `-l ::1`
for IPv6 loopback. This plugin does not configure authentication.

Use baseline JPEG with 4:2:0 or 4:2:2 chroma subsampling. The decoder tests cover
640x480 and 1920x1080. Other dimensions and JPEG variants are unverified; use HTTP
output if the RTP payloader or player rejects the input.

Implementation reference: [GStreamer RTSP server media factory](https://gstreamer.freedesktop.org/documentation/gst-rtsp-server/rtsp-media-factory.html).

## Regression tests

From `mjpg-streamer-experimental`, build `mjpg_streamer`, `input_file`,
`output_rtsp`, `output_udp`, and `output_http`, then run:

```sh
MJPG_BUILD_DIR="$PWD/_build" python3 -m unittest discover -s tests -v
```

Tests require Python Pillow and FFmpeg. They generate synthetic JPEGs, use
loopback ports, and never capture the webcam. They cover real decoder output,
multiple clients, both RTP transports, reconnects, IPv6, and concurrent outputs.
