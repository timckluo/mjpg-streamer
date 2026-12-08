"""Recording-directory validation and ownership markers for safe retention."""
import json
from pathlib import Path
import re
import tempfile

MARKER = '.mjpg-streamer-recordings.json'
IDENTITY = {'application': 'mjpg-streamer', 'format': 1}
EVENT_ID = re.compile(r'\d{8}T\d{6}-[0-9a-f]{8}')


def managed_event(path):
    if path.is_symlink() or not path.is_dir() or not EVENT_ID.fullmatch(path.name):
        return False
    try:
        event = json.loads((path / 'event.json').read_text())
        return event.get('id') == path.name and isinstance(event.get('timestamp'), str) and isinstance(event.get('areas'), list)
    except (OSError, ValueError, TypeError):
        return False


def prepare_directory(path, allow_legacy=False):
    path = Path(path).expanduser().resolve()
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise ValueError('Choose a dedicated recording subdirectory')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = path / MARKER
    if marker.exists():
        try:
            if marker.is_symlink() or json.loads(marker.read_text()) != IDENTITY:
                raise ValueError('Invalid recording directory marker')
        except (OSError, ValueError):
            raise ValueError('Directory belongs to another application') from None
    elif not allow_legacy and any(path.iterdir()):
        raise ValueError('Choose an empty folder or an existing MJPG-streamer recording folder')
    # A real write probe also detects read-only mounts and systemd restrictions.
    try:
        with tempfile.NamedTemporaryFile(dir=path, prefix='.mjpg-write-'):
            pass
        if not marker.exists():
            marker.write_text(json.dumps(IDENTITY) + '\n')
            marker.chmod(0o600)
    except OSError:
        raise ValueError('Recording folder is not writable; check permissions or use motion/setup_storage.py') from None
    return path
