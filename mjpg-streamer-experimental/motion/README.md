# Motion detection

This companion watches an existing MJPG-streamer through its snapshot API.
Detection runs on the server even when no browser is open. It never opens the
camera device itself, so streaming and live resolution controls keep working.

## Run

Requires Python 3.10+, NumPy, Pillow, and `ffmpeg` with libx264 for MP4 clips.
On Debian/Raspberry Pi OS: `sudo apt install python3-numpy python3-pil ffmpeg`.
Alternatively install `requirements.txt` in a virtual environment.

From this directory:

```sh
python3 server.py --bind :: --port 8081 \
  --source 'http://127.0.0.1:8080/?action=snapshot'
```

Open `http://CAMERA-HOST:8081/`, or **Motion detection** in the streamer's menu.
The default listener accepts IPv4 and IPv6. Set `--bind 127.0.0.1` for local-only
access. The service uses the same trusted LAN access model as the existing
unauthenticated streamer; put both behind authenticated HTTPS for other access.

`mjpg-motion.service` is the p6 installation example. Adjust its user, paths,
state directory, and command for other machines. Create the state directory
owned by the service user before starting it. Enable with
`sudo systemctl enable --now mjpg-motion` after copying the unit into
`/etc/systemd/system/` and running `sudo systemctl daemon-reload`.
This service does not start MJPG-streamer; it retries when the camera is offline.

## Configure

Detection starts **off**. Draw up to 12 rectangles over the preview; remove
individual areas or clear all to monitor the whole image. Enable detection,
select responses, and click **Save settings & areas**. Settings apply to every
viewer and persist on the server. Drawing edits are local until saved.
Rectangles use normalized coordinates, so resolution changes preserve them.

- **Threshold**: minimum grayscale change per pixel. Lower is more sensitive.
- **Minimum changed pixels**: percentage required within each individual area.
- **Consecutive frames**: suppress isolated changes; **cooldown** limits events.
- **Frame rate**: sets detection, preview, and clip sampling (1–10 fps).
- **Visual alert**, **snapshot**, **MP4 clip**, and **webhook** are independent.
- **Before/after seconds**: bounded event clips. Overlapping triggers share the
  currently active clip rather than creating parallel clips. A resolution or
  settings change finishes that clip and resets the comparison baseline.
- **Retention days / storage MB**: oldest completed events are removed first.
  Active/queued video may temporarily exceed the configured budget.

Comparison uses downsampled grayscale frames, so this is change detection,
not person/object recognition. Lighting changes and camera movement can trigger
it; very small or slow motion can be missed. The preview uses the sampling rate;
the **Full-rate stream** link returns to the original stream and resolution UI.

## Recordings and notifications

Settings and events default to `~/.local/state/mjpg-motion/`; override with
`--state-dir`. Settings are private to the service user, and each save backs up
the previous file to `settings.json.bak`. Events contain timestamped metadata,
`snapshot.jpg` and/or `clip.mp4`. Recent events link to the saved files.
Failed encodes retain the raw `clip.mjpeg`, subject to normal retention limits.

Enter an HTTP(S) URL for a receiver accepting this JSON POST, then enable the
webhook option. Area numbers start at one. No camera images are sent:

```json
{"type":"motion","event":{"id":"...","timestamp":"...","areas":[1,2],"changed_percent":[6.4,8.1]}}
```

Delivery uses a five-second timeout and reports success/failure in the UI;
failed deliveries are not retried. A receiver can translate this payload into
Telegram, email, or other notifications. URLs and recordings stay out of Git.
A direct Telegram/Discord URL expecting its own message schema needs an adapter.

## Validate and roll back

```sh
python3 -m unittest discover -s tests -v
node --check motion.js
node tests/test_ui.cjs
```

Tests use synthetic frames and a loopback receiver, checking area exclusion,
snapshots, playable MP4 output, webhook delivery, cooldown, configuration,
retention, and resolution changes. They do not use the real camera.

To roll back, stop/disable `mjpg-motion`, restore backed-up web files and the
unit, and reload systemd. The original streamer needs no rebuild or restart.
Keep the state directory if you want to retain settings and recordings.
