(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const video = $('recorded-video'), show = $('show-recorded-time'), zone = $('playback-zone');
    let event = null, timeline = null;
    try { show.checked = localStorage.getItem('camera-playback-time') === 'true'; zone.value = localStorage.getItem('camera-playback-zone') || 'local'; } catch (error) {}
    function render() {
        $('playback-time').hidden = !show.checked;
        if (!show.checked || !event) return;
        const frame = CameraTime.frameAt(timeline, video.currentTime);
        if (frame) $('playback-time').textContent = CameraTime.recorded(frame, zone.value);
        else $('playback-time').textContent = 'Event: ' + new Date(event.timestamp).toISOString().slice(0,19).replace('T',' ') + ' UTC | Playback ' + Math.floor(video.currentTime || 0) + 's';
    }
    function save() {
        try { localStorage.setItem('camera-playback-time', String(show.checked)); localStorage.setItem('camera-playback-zone', zone.value); } catch (error) {}
        render();
    }
    show.addEventListener('change', save); zone.addEventListener('change', save);
    ['timeupdate', 'seeked', 'loadedmetadata', 'pause', 'ratechange'].forEach(name => video.addEventListener(name, render));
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
        render();
    }
    load().catch(error => { $('playback-status').textContent = error.message; });
}());
