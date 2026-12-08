(function () {
    'use strict';
    const ids = ['enabled', 'visual_alert', 'save_snapshot', 'save_video', 'webhook_enabled',
        'webhook_url', 'pixel_threshold', 'min_changed_percent', 'confirm_frames',
        'cooldown_seconds', 'sample_fps', 'pre_roll_seconds', 'post_roll_seconds',
        'retention_days', 'max_storage_mb', 'show_live_time', 'record_timestamp', 'timestamp_timezone'];
    const $ = id => document.getElementById(id);
    const overlay = $('areas-overlay');
    const ns = 'http://www.w3.org/2000/svg';
    let areas = [], triggered = [], draft = null, drawing = null;
    let loaded = false, dirty = false, visual = true, previewBusy = false;
    let pollBusy = false, pollCount = 0, sequence = -1, previewFailed = false;
    let lastEvent = null;
    const streamURL = new URL(window.location.href);
    streamURL.port = '8080'; streamURL.pathname = '/stream.html'; streamURL.search = ''; streamURL.hash = '';
    $('stream-link').href = streamURL.href;
    function message(text, error) {
        $('message').textContent = text;
        $('message').classList.toggle('error', Boolean(error));
    }
    async function api(path, options) {
        const response = await fetch(path, Object.assign({cache: 'no-store'}, options || {}));
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Request failed');
        return data;
    }
    function markDirty() {
        dirty = true;
        message('Unsaved changes. Save settings & areas to apply.');
    }
    function draw() {
        overlay.replaceChildren();
        const visible = areas.length ? areas : [{x: 0, y: 0, width: 1, height: 1}];
        visible.forEach((area, index) => {
            const rect = document.createElementNS(ns, 'rect');
            for (const key of ['x', 'y', 'width', 'height']) rect.setAttribute(key, area[key] * 1000);
            if (visual && !dirty && triggered.includes(index)) rect.classList.add('motion');
            overlay.appendChild(rect);
            const text = document.createElementNS(ns, 'text');
            text.setAttribute('x', area.x * 1000 + 12); text.setAttribute('y', area.y * 1000 + 36);
            text.textContent = areas.length ? 'Area ' + (index + 1) : 'Whole image';
            overlay.appendChild(text);
        });
        if (draft) {
            const rect = document.createElementNS(ns, 'rect');
            for (const key of ['x', 'y', 'width', 'height']) rect.setAttribute(key, draft[key] * 1000);
            rect.setAttribute('stroke-dasharray', '8 5'); overlay.appendChild(rect);
        }
    }
    function renderAreas() {
        $('area-list').replaceChildren();
        areas.forEach((area, index) => {
            const item = document.createElement('li');
            item.appendChild(document.createTextNode('Area ' + (index + 1) + ' '));
            const remove = document.createElement('button');
            remove.type = 'button'; remove.textContent = 'Remove';
            remove.setAttribute('aria-label', 'Remove area ' + (index + 1));
            remove.addEventListener('click', () => { areas.splice(index, 1); markDirty(); renderAreas(); });
            item.appendChild(remove); $('area-list').appendChild(item);
        });
        draw();
    }
    function point(event) {
        const bounds = overlay.getBoundingClientRect();
        return {x: Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
            y: Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height))};
    }
    overlay.addEventListener('pointerdown', event => {
        if (!loaded || areas.length >= 12 || event.button !== 0) return;
        drawing = {start: point(event), id: event.pointerId};
        overlay.setPointerCapture(event.pointerId); event.preventDefault();
    });
    overlay.addEventListener('pointermove', event => {
        if (!drawing || drawing.id !== event.pointerId) return;
        const end = point(event), start = drawing.start;
        draft = {x: Math.min(start.x, end.x), y: Math.min(start.y, end.y),
            width: Math.abs(end.x - start.x), height: Math.abs(end.y - start.y)};
        draw();
    });
    overlay.addEventListener('pointerup', event => {
        if (!drawing || drawing.id !== event.pointerId) return;
        if (draft && draft.width >= 0.005 && draft.height >= 0.005) { areas.push(draft); markDirty(); }
        drawing = null; draft = null; overlay.releasePointerCapture(event.pointerId); renderAreas();
    });
    overlay.addEventListener('pointercancel', () => { drawing = null; draft = null; draw(); });
    $('clear-areas').addEventListener('click', () => { if (loaded) { areas = []; markDirty(); renderAreas(); } });
    $('settings-form').addEventListener('input', markDirty);
    $('settings-form').addEventListener('submit', async event => {
        event.preventDefault();
        if (!loaded) return;
        const settings = {areas: areas};
        ids.forEach(id => {
            const input = $(id);
            settings[id] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value.trim();
        });
        $('save').disabled = true;
        try {
            await api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(settings)});
            dirty = false; triggered = []; visual = settings.visual_alert; sequence = -1;
            message('Settings and areas saved. ' + (settings.enabled ? 'Detection is running on the server.' : 'Detection is off.'));
            draw();
        } catch (error) { message(error.message, true); }
        finally { $('save').disabled = false; }
    });
    function preview() {
        if (previewBusy) return;
        previewBusy = true;
        $('preview').src = '/api/preview.jpg?t=' + Date.now();
    }
    $('preview').addEventListener('load', () => {
        previewBusy = false; previewFailed = false;
        if (visual && lastEvent && !dirty) message('Last motion: ' + new Date(lastEvent.timestamp).toLocaleString());
    });
    $('preview').addEventListener('error', () => { previewBusy = false; previewFailed = true; });
    function renderEvents(events) {
        $('events').replaceChildren();
        if (!events.length) { const li = document.createElement('li'); li.textContent = 'No saved events yet.'; $('events').appendChild(li); }
        events.forEach(event => {
            const li = document.createElement('li');
            li.appendChild(document.createTextNode(new Date(event.timestamp).toLocaleString() + ' — areas ' + event.areas.join(', ') + ' '));
            [['snapshot_url', 'Snapshot'], ['playback_url', 'Play clip'], ['video_url', 'Download MP4']].forEach(([key, text]) => {
                if (event[key]) { const link = document.createElement('a'); link.href = event[key]; link.textContent = text; if (key === 'video_url') link.setAttribute('download', ''); else { link.target = '_blank'; link.rel = 'noopener'; } li.appendChild(link); }
            });
            if (event.video_pending) li.appendChild(document.createTextNode('Clip processing…'));
            $('events').appendChild(li);
        });
    }
    async function poll() {
        if (pollBusy || !loaded) return;
        pollBusy = true;
        try {
            const status = await api('/api/status');
            visual = status.visual_alert;
            triggered = status.triggered_areas;
            $('motion-state').classList.toggle('active', visual && status.motion);
            $('motion-state').textContent = !status.camera_ok ? status.camera_error : !status.enabled ? 'Detection off' : visual && status.motion ? 'Motion in area(s): ' + triggered.map(i => i + 1).join(', ') : visual ? 'Monitoring selected areas' : 'Detection running; visual alerts off';
            $('camera-size').textContent = status.size ? status.size.join(' × ') : '';
            $('webhook-state').textContent = status.webhook_status;
            $('preview-time').hidden = !status.show_live_time || !status.camera_ok;
            $('preview-time').textContent = status.capture_time ? CameraTime.recorded({unix: status.capture_time, local: status.capture_local_time}, status.timestamp_timezone) : 'Capture time unavailable';
            if (status.size) $('preview-wrap').style.aspectRatio = status.size[0] + ' / ' + status.size[1];
            if (status.camera_ok && (status.sequence !== sequence || previewFailed)) { sequence = status.sequence; preview(); }
            if (status.last_event && visual) lastEvent = status.last_event;
            if (!dirty && status.recording_error) message(status.recording_error, true);
            if (!status.ffmpeg_available) { $('save_video').disabled = true; $('save_video').title = 'Install ffmpeg on the server to enable clips'; }
            if (pollCount++ % 5 === 0) renderEvents(await api('/api/events'));
            draw();
        } catch (error) { if (!dirty) message('Motion service unavailable; retrying…', true); }
        finally { pollBusy = false; }
    }
    api('/api/settings').then(settings => {
        ids.forEach(id => { const input = $(id); if (input.type === 'checkbox') input.checked = settings[id]; else input.value = settings[id]; });
        areas = settings.areas; visual = settings.visual_alert; loaded = true;
        $('save').disabled = false; renderAreas();
        message(settings.enabled ? 'Detection is running on the server.' : 'Draw areas, select responses, and enable detection when ready.');
        poll(); window.setInterval(poll, 500);
    }).catch(error => message('Could not load settings. Reload this page to retry.', true));
    window.addEventListener('beforeunload', event => { if (dirty) { event.preventDefault(); event.returnValue = ''; } });
}());
