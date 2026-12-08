#!/bin/sh
# Prepare the installed web UI, unit and dedicated account; does not start a camera.
set -eu
if [ "$(id -u)" != 0 ]; then
    echo "Run with sudo: $0 BUILD_DIRECTORY" >&2
    exit 1
fi
build_dir=${1:-_build}
[ -f "$build_dir/CMakeCache.txt" ] || { echo "Configure and build with CMake first" >&2; exit 1; }
# Install assets before the unit so the configured webroot always exists.
cmake --install "$build_dir" --component web
cmake --install "$build_dir" --component service
if ! id mjpg_streamer >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin --groups video mjpg_streamer
fi
systemctl daemon-reload
printf '%s\n' 'Prepared mjpg_streamer@.service. Stop existing camera processes before:' \
    '  sudo systemctl enable --now mjpg_streamer@video0.service'
