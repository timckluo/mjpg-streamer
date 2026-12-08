#!/usr/bin/env python3
"""Grant the recorder access to one dedicated storage directory under systemd."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--user', default='timluo')
    parser.add_argument('--unit', default='mjpg-motion.service')
    parser.add_argument('--no-restart', action='store_true')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run with sudo to configure systemd access')
    if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', args.unit):
        parser.error('Invalid service name')
    user = pwd.getpwnam(args.user)
    directory = args.directory.expanduser().resolve()
    if not args.directory.is_absolute() or directory in (Path('/'), Path(user.pw_dir)) or any(ord(c) < 32 for c in str(directory)):
        parser.error('Choose an absolute path to a dedicated recording subdirectory')
    marker = directory / '.mjpg-streamer-recordings.json'
    identity = {'application': 'mjpg-streamer', 'format': 1}
    if directory.exists() and any(directory.iterdir()):
        if not marker.is_file() or marker.is_symlink() or json.loads(marker.read_text()) != identity:
            parser.error('Existing directory must be empty or already managed by MJPG-streamer')
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chown(directory, user.pw_uid, user.pw_gid)
    if not marker.exists():
        marker.write_text(json.dumps(identity) + '\n')
        marker.chmod(0o600)
        os.chown(marker, user.pw_uid, user.pw_gid)
    dropin = Path('/etc/systemd/system') / (args.unit + '.d')
    dropin.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(directory).encode()).hexdigest()[:12]
    target = dropin / ('recording-storage-' + key + '.conf')
    if target.exists():
        shutil.copy2(target, target.with_suffix('.conf.bak-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S')))
    quoted = str(directory).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')
    temporary = target.with_suffix('.tmp')
    temporary.write_text('[Service]\nReadWritePaths="' + quoted + '"\n')
    temporary.chmod(0o644)
    temporary.replace(target)
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    if not args.no_restart:
        subprocess.run(['systemctl', 'restart', args.unit], check=True)
    print('Storage prepared:', directory)
    print('Select this path in the recording settings and save.')


if __name__ == '__main__':
    main()
