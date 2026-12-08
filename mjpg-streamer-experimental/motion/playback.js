(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const video = $('recorded-video'), show = $('show-recorded-time'), zone = $('playback-zone');
    let event = null, timeline = null, timestampTrack = null;
    // A sibling HTML overlay is excluded by video-only/native fullscreen players.
    // Keep timestamps on the video itself so the same cues work in both modes.
    const Cue = window.VTTCue || window.WebKitVTTCue;
    if (video.addTextTrack && Cue) {
        timestampTrack = video.addTextTrack('captions', 'Recorded date & time', 'en');
        timestampTrack.mode = 'hidden';
    }
    function captureLabel(position) {
        const frame = CameraTime.frameAt(timeline, position);
        return frame ? CameraTime.recorded(frame, zone.value)
            : 'Event: ' + new Date(event.timestamp).toISOString().slice(0,19).replace('T',' ') + ' UTC | Playback ' + Math.floor(position || 0) + 's';
    }
    function addCue(start, end, text) {
        if (!(end > start)) return;
        const cue = new Cue(start, end, text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'));
        cue.line = 0; cue.align = 'start'; cue.position = 2; cue.size = 96;
        timestampTrack.addCue(cue);
    }
    function clearCues() {
        if (!timestampTrack) return;
        // Native caption controls may disable the track, making cues null.
        timestampTrack.mode = 'hidden';
        while (timestampTrack.cues && timestampTrack.cues.length) timestampTrack.removeCue(timestampTrack.cues[0]);
    }
    function buildCues() {
        if (!timestampTrack) return;
        clearCues();
        if (!event || !timeline || !timeline.frames.length || !(timeline.fps > 0)) return;
        const frames = timeline.frames;
        const offset = index => typeof frames[index].offset === 'number' ? frames[index].offset : index / timeline.fps;
        const end = Number.isFinite(video.duration) && video.duration > 0
            ? video.duration : offset(frames.length - 1) + 1 / timeline.fps;
        let start = 0, label = CameraTime.recorded(frames[0], zone.value);
        // Coalesce identical second labels rather than keeping one cue per frame.
        for (let index = 1; index < frames.length; index++) {
            const next = CameraTime.recorded(frames[index], zone.value);
            if (next !== label) {
                const boundary = Math.min(end, Math.max(start, offset(index)));
                addCue(start, boundary, label);
                start = boundary; label = next;
            }
        }
        addCue(start, end, label);
    }
    try { show.checked = localStorage.getItem('camera-playback-time') === 'true'; zone.value = localStorage.getItem('camera-playback-zone') || 'local'; } catch (error) {}
    function render() {
        const output = $('playback-time');
        output.hidden = !show.checked || Boolean(timestampTrack);
        if (timestampTrack) timestampTrack.mode = show.checked ? 'showing' : 'hidden';
        if (!show.checked || !event) return;
        output.textContent = captureLabel(video.currentTime);
        // Older recordings have no frame timeline; retain their honest event-time
        // fallback, including when paused or seeking in the native player.
        if (timestampTrack && (!timeline || !timeline.frames.length)) {
            const start = Math.max(0, Math.floor(video.currentTime || 0));
            const cue = timestampTrack.cues[0];
            if (!cue || cue.startTime !== start) {
                clearCues(); addCue(start, start + 1, output.textContent);
            }
        }
    }
    function save() {
        try { localStorage.setItem('camera-playback-time', String(show.checked)); localStorage.setItem('camera-playback-zone', zone.value); } catch (error) {}
        buildCues(); render();
    }
    show.addEventListener('change', save); zone.addEventListener('change', save);
    ['timeupdate', 'seeked', 'pause', 'ratechange'].forEach(name => video.addEventListener(name, render));
    ['loadedmetadata', 'durationchange'].forEach(name => video.addEventListener(name, () => { buildCues(); render(); }));
    video.addEventListener('error', () => { $('playback-status').textContent = 'Recording unavailable or removed by retention limits.'; });
    window.setInterval(render, 100);
    async function load() {
        const id = new URLSearchParams(window.location.search).get('event') || '';
        if (!/^\d{8}T\d{6}-[0-9a-f]{8}$/.test(id)) throw new Error('Invalid event identifier');
        const response = await fetch('/api/events/' + id, {cache: 'no-store'});
        if (!response.ok) throw new Error('Recording not found');
        event = await response.json();
        if (!event.video_url) throw new Error('This event has no completed video clip');
        if (event.timeline_url) {
            const times = await fetch(event.timeline_url, {cache: 'no-store'});
            if (times.ok) timeline = await times.json();
        }
        zone.disabled = !timeline || !timeline.frames.length;
        video.src = event.video_url; $('download-video').href = event.video_url;
        $('playback-status').textContent = 'Event recorded ' + new Date(event.timestamp).toLocaleString();
        $('timestamp-note').textContent = timeline && timeline.frames.length
            ? timeline.burned_in ? 'This clip also has permanently embedded timestamps.' : 'The optional overlay follows each recorded frame, including when seeking or changing playback speed.'
            : 'This older clip has no per-frame capture times. The overlay shows its event time and playback position.';
        buildCues(); render();
    }
    load().catch(error => { $('playback-status').textContent = error.message; });
}());
