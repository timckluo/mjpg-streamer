# Motion detection

**Tested on Raspberry Pi 5 running Raspberry Pi OS only.**

This companion watches an existing MJPG-streamer through its snapshot API.
Detection runs on the server even when no browser is open. It never opens the
camera device itself, so streaming and live resolution controls keep working.

## Run

Requires Python 3.10+, NumPy, Pillow, and `ffmpeg` with libx264 for MP4 clips.
On Debian/Raspberry Pi OS: `sudo apt install python3-numpy python3-pil python3-av ffmpeg`.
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

## Continuous recording and storage

Install **PyAV with libx264** (`python3-av` on Raspberry Pi OS) to enable continuous
recording. It reads the existing full MJPEG stream and encodes H.264 MP4 directly;
it does not open the camera again or depend on motion detection being enabled.
Select a segment length (10–600 seconds, default 60) and frame-rate limit
(1–60 fps, default 30), save settings, then press **Start recording**.
**Stop recording** finalizes the current clip. These buttons change the saved
recording switch only; save other edits first. Recording resumes after companion
service restarts and camera reconnections while that switch remains enabled.
Actual FPS depends on the source and encoder capacity; timestamps preserve elapsed
time when frames are skipped. Resolution changes finish the current segment.
A sudden power loss can leave the current temporary segment incomplete.

Leave **Recording directory** blank for `~/.local/state/mjpg-motion/events` under
the companion service account. On p6 this is
`/home/timluo/.local/state/mjpg-motion/events`. Settings stay in the state directory;
`--state-dir` also changes the blank-path recording default. A custom absolute
path must be a dedicated empty folder or an existing MJPG-streamer recording
folder, writable by that user. Changing it affects new clips and the visible
archive; existing files stay in their original folder. Clear the field to return
to the default. Both recording types share retention and storage limits. Only
recognized event directories are pruned; active clips are protected.

For a custom path outside the example systemd service's writable state tree,
prepare access without disabling its sandbox:

```sh
sudo python3 setup_storage.py /mnt/camera/recordings --user timluo
```

Mount external storage first. The helper prepares the dedicated directory, adds
one `ReadWritePaths` drop-in, backs up an existing drop-in, and restarts the
companion. It does not select the directory: enter that path in the dashboard
and save. Parent directories must allow traversal by the service user. If storage
is unavailable, recording reports an error instead of silently changing folders.
Use `--no-restart` to schedule the restart yourself.

**Recordings & events** filters continuous clips and motion events. The initial
batch is 50 items; **Load 50 more** above or below the list appends older items
without removing existing rows. Continue loading until the end-of-list message
appears. A counter shows how many items are loaded. Background status updates
preserve an expanded list; **Newest** or a filter change resets it to the latest
batch. Failed requests can be retried without losing loaded items.
Use **Delete snapshot** or **Delete clip** beside an item and confirm to remove
that media permanently. Deleting a snapshot keeps its clip; deleting a clip keeps
snapshots and removes its MP4, raw/temporary video (if present), and timestamp
sidecar. Several overlapping motion events can share one clip: deleting it removes
playback from all of those events. Event metadata stays in the archive. Active
recordings and processing jobs are protected; wait for them to finish. Deletion
keeps the current expanded list and updates shared clip links in loaded rows.
Play/download completed clips there; a running segment
becomes playable when rotated or stopped. Optional burned-in timestamps apply to
both types. Encoding 1080p with timestamps adds CPU load; reduce the FPS limit
if needed. This feature is tested only on Raspberry Pi 5 running Raspberry Pi OS.

## Optional capture timestamps

The **Date & time display** settings control the preview overlay, timestamp
embedding in new saved media, and the camera-local/UTC choice. The two switches
start off.
Preview clocks use the frame's server capture time. Timestamp drawing happens
only on recording copies, after analysis, so it cannot trigger detection.
Embedding JPEG text adds CPU work; a suitable DejaVu font is used when available.

Every new MP4 has a `timeline.json` containing its input frame rate and each
frame's UTC Unix time and camera-local label, including pre-roll frames. The
**Play clip** page maps video position to those frames. The optional overlay
stays tied to the recorded time while paused, seeking, or changing speed.
The timestamp is attached to the video as timed text, so the native fullscreen
player includes it. Browsers without timed-text support use the inline overlay.
Video byte-range responses support seeking without downloading the whole clip.
Use the seek bar, **−10 seconds** / **+10 seconds**, or **Jump to** (seconds,
`m:ss`, or `h:mm:ss`). The speed selector offers 0.25×–16×; **Fast forward** cycles
2×, 4×, 8×, 16×, then normal speed. Browser/CPU limits can affect high rates.
The player's **Fullscreen** button includes the transport controls. Keyboard
shortcuts while the player is focused: Left/Right skip 10 seconds (Shift: 60),
Home/End seek to the beginning/end, and `[` / `]` change speed. Seeking preserves
the paused/playing state, and timestamps follow the selected media position.

The player's **Show recorded date & time** and time-zone preferences are saved
in that browser. Timestamp embedding is independent and permanent in new files.
It applies to both event snapshots and clips. Preserve sidecars when moving
recordings; retention removes each event directory and its metadata together.
Older recordings lack those per-frame times and display the known event time
and elapsed playback position. They are not rewritten.

## Recordings and notifications

Settings default to `~/.local/state/mjpg-motion/`; override with
`--state-dir`. Settings are private to the service user, and each save backs up
the previous file to `settings.json.bak`. Events contain timestamped metadata,
`snapshot.jpg` and/or `clip.mp4`. The archive links to the saved files.
Failed motion encodes retain the raw `clip.mjpeg`, subject to normal retention limits.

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
node tests/test_archive_ui.cjs
node ../tests/test_time_ui.cjs
node ../tests/test_playback_fullscreen.cjs
node ../tests/test_playback_controls.cjs
```

Tests use synthetic frames and a loopback receiver, checking area exclusion,
snapshots, playable MP4 output, webhook delivery, cooldown, configuration,
retention, custom storage, archive paging, full-stream recording, variable-rate
playback times, restart persistence, and resolution changes. Native recording
tests require PyAV; they skip when it is absent. They do not use the real camera.

To roll back, stop/disable `mjpg-motion`, restore backed-up web files and the
unit, and reload systemd. The original streamer needs no rebuild or restart.
Keep the state directory if you want to retain settings and recordings.
