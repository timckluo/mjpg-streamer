# UDP-triggered snapshots

**Tested platform: Raspberry Pi 5 running Raspberry Pi OS only.** These repairs
have not been validated on other hardware or operating systems.

This plugin saves a fresh JPEG when a UDP filename request arrives. It is a
snapshot trigger, **not a continuous UDP video stream**. For video over UDP,
use `output_rtsp` and select RTSP's UDP transport in the player.

## Run

Create an output directory, then start the plugin:

```sh
mkdir -p /tmp/camera-events
mjpg_streamer -i 'input_uvc.so -r 1920x1080' \
  -o 'output_udp.so -l 127.0.0.1 -p 9000 -f /tmp/camera-events'
```

Send a UTF-8 filename as a UDP datagram:

```python
import socket
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
    client.settimeout(3)
    client.sendto(b'event.jpg', ('127.0.0.1', 9000))
    print(client.recv(1024))  # b'event.jpg' on successful save
```

`--port/-p` is required. `--folder/-f` defaults to `/tmp` and must exist.
`--listen/-l` defaults to `127.0.0.1`; use `::1` for IPv6, or an interface
address for LAN requests. `--input/-i` chooses an input (default 0).
`--delay/-d` sets a pause after each request in milliseconds (0–60000).

Files are written atomically with user-only permissions, always inside the
configured folder. Send a basename without slashes or control characters.
Legacy absolute filenames work only when they target that exact folder.
Existing names are atomically replaced. Empty, truncated, embedded-NUL, and
traversal requests receive `ERROR invalid filename`; camera or storage failures
receive `ERROR snapshot failed`. Errors do not terminate the listener.
UDP requests/replies can be lost; clients should use timeouts and retry as needed.

Optional `--command/-c` runs a configured shell command after a successful save.
The filename is passed as one argument and in `MJPG_FILE`, without evaluating
filename contents as shell syntax. The command has a five-second timeout.
The success reply confirms the file was saved, not that the command succeeded.
Bind on a trusted interface if enabling remote requests; this plugin has no auth.

The network regression suite is documented in the RTSP plugin README. It checks
folder handling, malformed datagrams, command quoting, IPv6, independent plugin
instances, bind failures, and clean shutdown.
