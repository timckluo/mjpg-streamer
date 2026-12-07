#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
exec /usr/local/bin/mjpg_streamer -i "input_uvc.so -d /dev/video0 -f 30" -o "output_http.so -w ./www -p 8080"
