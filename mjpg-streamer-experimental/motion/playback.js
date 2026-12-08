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
        if (timestampTrack.mode === 'disabled') timestampTrack.mode = 'hidden';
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
    function setupTransport() {
        const seek = $('playback-seek');
        if (!seek) return;
        const frame = $('playback-frame'), speed = $('playback-speed');
        const back = $('skip-back'), forward = $('skip-forward'), fast = $('fast-forward');
        const jump = $('seek-position'), go = $('seek-go'), fullscreen = $('playback-fullscreen');
        const rates = [.25, .5, .75, 1, 1.25, 1.5, 2, 4, 8, 16];
        const message = text => { $('transport-status').textContent = text; };
        const duration = () => Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
        function clock(seconds) {
            seconds = Math.floor(Math.max(0, seconds || 0));
            const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds / 60) % 60;
            return (hours ? hours + ':' + String(minutes).padStart(2, '0') : String(minutes)) + ':' + String(seconds % 60).padStart(2, '0');
        }
        function sync() {
            const end = duration(), position = Math.min(end, Math.max(0, video.currentTime || 0));
            [seek, back, forward, fast, speed, jump, go].forEach(control => { control.disabled = !end || Boolean(video.error); });
            seek.max = String(end || 0); seek.value = String(position);
            seek.setAttribute('aria-valuetext', clock(position) + ' of ' + clock(end));
            $('playback-position').textContent = clock(position) + ' / ' + clock(end);
            speed.value = String(video.playbackRate || 1);
        }
        function move(position) {
            if (!duration() || video.error || !Number.isFinite(position)) return;
            video.currentTime = Math.min(duration(), Math.max(0, position));
            message(''); sync(); render();
        }
        function setRate(rate) {
            if (!rates.includes(rate) || !duration()) return;
            try {
                video.playbackRate = rate;
                message('');
            } catch (error) {
                message('This browser does not support that playback speed.');
            }
            sync();
        }
        seek.addEventListener('input', () => move(Number(seek.value)));
        back.addEventListener('click', () => move(video.currentTime - 10));
        forward.addEventListener('click', () => move(video.currentTime + 10));
        fast.addEventListener('click', () => setRate(rates.find(rate => rate >= 2 && rate > video.playbackRate) || 1));
        speed.addEventListener('change', () => setRate(Number(speed.value)));
        function jumpTo() {
            const text = jump.value.trim();
            if (!/^\d+(?:\.\d+)?$/.test(text) && !/^\d+(?::[0-5]\d){1,2}$/.test(text)) {
                message('Enter seconds, minutes:seconds, or hours:minutes:seconds.'); return;
            }
            const position = text.split(':').reduce((total, part) => total * 60 + Number(part), 0);
            if (!Number.isFinite(position)) { message('Enter a valid playback position.'); return; }
            move(position);
        }
        go.addEventListener('click', jumpTo);
        jump.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); jumpTo(); } });
        frame.addEventListener('keydown', event => {
            if (event.target && /^(INPUT|SELECT|TEXTAREA|BUTTON|A)$/.test(event.target.tagName)) return;
            if (event.altKey || event.ctrlKey || event.metaKey) return;
            const step = event.shiftKey ? 60 : 10;
            if (event.key === 'ArrowLeft') move(video.currentTime - step);
            else if (event.key === 'ArrowRight') move(video.currentTime + step);
            else if (event.key === 'Home') move(0);
            else if (event.key === 'End') move(duration());
            else if (event.key === ']') setRate(rates.find(rate => rate > video.playbackRate) || 16);
            else if (event.key === '[') setRate(rates.slice().reverse().find(rate => rate < video.playbackRate) || .25);
            else return;
            event.preventDefault();
        });
        const request = frame.requestFullscreen || frame.webkitRequestFullscreen;
        fullscreen.hidden = !request;
        function fullscreenState() {
            const active = (document.fullscreenElement || document.webkitFullscreenElement) === frame;
            fullscreen.textContent = active ? 'Exit fullscreen' : 'Fullscreen';
            fullscreen.setAttribute('aria-pressed', String(active));
        }
        fullscreen.addEventListener('click', async () => {
            try {
                if ((document.fullscreenElement || document.webkitFullscreenElement) === frame) {
                    await (document.exitFullscreen || document.webkitExitFullscreen).call(document);
                } else if (request) await request.call(frame);
                message('');
            } catch (error) { message('Fullscreen is unavailable. Use the browser\'s video fullscreen control.'); }
            fullscreenState();
        });
        document.addEventListener('fullscreenchange', fullscreenState);
        document.addEventListener('webkitfullscreenchange', fullscreenState);
        ['loadedmetadata', 'durationchange', 'timeupdate', 'seeked', 'ratechange', 'emptied', 'error'].forEach(name => video.addEventListener(name, sync));
        sync(); fullscreenState();
    }
    setupTransport();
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
