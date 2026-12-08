#!/bin/bash

rm -rf _pkg
install -Dm755 mjpg_streamer _pkg/usr/bin/mjpg_streamer
install -d _pkg/usr/lib/mjpg-streamer
install *.so _pkg/usr/lib/mjpg-streamer
# Package paths use /usr; source installs use the configured CMake prefix.
install -d _pkg/lib/systemd/system
sed 's|@CMAKE_INSTALL_PREFIX@|/usr|g' mjpg_streamer@.service.in > _pkg/lib/systemd/system/mjpg_streamer@.service
mkdir -p _pkg/usr/share/mjpg-streamer
cp -r www _pkg/usr/share/mjpg-streamer/www

version="$(grep '#define SOURCE_VERSION' mjpg_streamer.h | awk '{gsub(/"/, ""); print $3}')"
fpm --output-type deb --input-type dir --chdir _pkg --after-install postinstall.sh --name mjpg-streamer --version $version
