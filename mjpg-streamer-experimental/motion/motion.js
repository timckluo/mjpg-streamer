(function () {
    'use strict';
    const ids = ['enabled', 'visual_alert', 'save_snapshot', 'save_video', 'webhook_enabled',
        'webhook_url', 'pixel_threshold', 'min_changed_percent', 'confirm_frames',
        'cooldown_seconds', 'sample_fps', 'pre_roll_seconds', 'post_roll_seconds',
        'retention_days', 'max_storage_mb', 'show_live_time', 'record_timestamp', 'timestamp_timezone', 'continuous_enabled', 'continuous_segment_seconds', 'continuous_fps', 'recording_directory'];
    const $ = id => document.getElementById(id);
    const overlay = $('areas-overlay');
    const ns = 'http://www.w3.org/2000/svg';
    let areas = [], triggered = [], draft = null, drawing = null;
    let loaded = false, dirty = false, visual = true, previewBusy = false;
    let pollBusy = false, pollCount = 0, sequence = -1, previewFailed = false;
    let lastEvent = null;
    let recordingEnabled = false, recordingAction = false, olderPage = false, lastRecording = null;
    let archiveBusy = false, archiveVersion = 0, archiveCount = 0, archiveHasMore = false;
    const archiveIds = new Set();
    const archiveEntries = new Map();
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
    function eventURL(before) {
        const query = new URLSearchParams();
        if ($('recording-filter').value !== 'all') query.set('kind', $('recording-filter').value);
        if (before) query.set('before', before);
        return '/api/events' + (query.toString() ? '?' + query.toString() : '');
    }
    function archiveControls() {
        for (const id of ['older-recordings', 'more-recordings']) {
            $(id).disabled = archiveBusy || !archiveHasMore;
            $(id).textContent = archiveBusy ? 'Loading…' : 'Load 50 more';
        }
    }
    async function loadRecordings(append = false) {
        if (archiveBusy || (append && (!lastRecording || !archiveHasMore))) return;
        const version = archiveVersion;
        archiveBusy = true; archiveControls();
        try {
            const events = await api(eventURL(append ? lastRecording : null));
            if (version !== archiveVersion) return;
            if (append) olderPage = true;
            renderEvents(events, append);
        } catch (error) {
            if (version === archiveVersion) $('archive-status').textContent = 'Could not load recordings: ' + error.message + '. Try again.';
        } finally {
            if (version === archiveVersion) { archiveBusy = false; archiveControls(); }
        }
    }
    function resetRecordings() {
        // Ignore requests for the previous filter/list that finish after a reset.
        archiveVersion++; archiveBusy = false; olderPage = false;
        lastRecording = null; archiveCount = 0; archiveHasMore = false; archiveIds.clear(); archiveEntries.clear();
        $('events').replaceChildren(); $('archive-status').textContent = 'Loading recordings…';
        return loadRecordings();
    }
    $('recording-filter').addEventListener('change', resetRecordings);
    $('newest-recordings').addEventListener('click', resetRecordings);
    $('older-recordings').addEventListener('click', () => loadRecordings(true));
    $('more-recordings').addEventListener('click', () => loadRecordings(true));
    $('continuous-toggle').addEventListener('click', async () => {
        if (recordingAction) return;
        recordingAction = true; $('continuous-toggle').disabled = true;
        try {
            const settings = await api('/api/recording', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enabled: !recordingEnabled})});
            recordingEnabled = settings.continuous_enabled;
            $('continuous_enabled').checked = recordingEnabled;
            message(recordingEnabled ? 'Continuous recording enabled. The server keeps recording after this page closes.' : 'Continuous recording stopped; the current clip is being finalized.');
        } catch (error) { message(error.message, true); }
        finally { recordingAction = false; }
        poll();
    });
    function renderEvents(events, append = false) {
        if (!append) { archiveIds.clear(); archiveEntries.clear(); archiveCount = 0; }
        const cursor = events.length ? events[events.length - 1].id : null;
        archiveHasMore = events.length === 50 && (!append || cursor !== lastRecording);
        if (cursor) lastRecording = cursor;
        events.forEach(event => {
            if (archiveIds.has(event.id)) return;
            archiveIds.add(event.id); archiveEntries.set(event.id, event); archiveCount++;
        });
        renderArchiveRows();
        $('archive-status').textContent = archiveCount ? 'Showing ' + archiveCount + ' recordings/events. ' +
            (archiveHasMore ? 'Load more to see older items.' : 'No more older items.') +
            (olderPage ? ' Select Newest to refresh the list.' : '') : 'No recordings/events match this filter.';
    }
    async function deleteMedia(event, media) {
        if (archiveBusy) return;
        const warning = media === 'clip'
            ? 'Permanently delete this clip and its timestamps? Shared motion events will also lose access to this clip. This cannot be undone.'
            : 'Permanently delete this snapshot? This cannot be undone.';
        if (!window.confirm(warning)) return;
        const version = archiveVersion;
        archiveBusy = true; archiveControls(); renderArchiveRows();
        try {
            const result = await api('/api/events/' + event.id + '/delete', {
                method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({media: media})
            });
            if (version !== archiveVersion) return;
            if (media === 'clip') {
                for (const entry of archiveEntries.values()) {
                    if ((entry.clip_id || entry.id) === result.clip_id) {
                        Object.assign(entry, {video_url: null, playback_url: null, timeline_url: null, has_clip: false, clip_deletable: false, video_pending: false});
                    }
                }
            }
            archiveEntries.set(event.id, result.event);
            $('archive-status').textContent = 'Deleted ' + media + '. Showing ' + archiveCount + ' recordings/events.';
        } catch (error) {
            if (version === archiveVersion) $('archive-status').textContent = 'Could not delete ' + media + ': ' + error.message;
        } finally {
            if (version === archiveVersion) { archiveBusy = false; archiveControls(); renderArchiveRows(); }
        }
    }
    function renderArchiveRows() {
        $('events').replaceChildren();
        if (!archiveCount) { const li = document.createElement('li'); li.textContent = 'No saved events yet.'; $('events').appendChild(li); }
        archiveEntries.forEach(event => {
            const li = document.createElement('li');
            li.appendChild(document.createTextNode(new Date(event.timestamp).toLocaleString() + (event.recording_type === 'continuous' ? ' — Continuous clip ' : ' — areas ' + event.areas.join(', ') + ' ')));
            [['snapshot_url', 'Snapshot'], ['playback_url', 'Play clip'], ['video_url', 'Download MP4']].forEach(([key, text]) => {
                if (event[key]) { const link = document.createElement('a'); link.href = event[key]; link.textContent = text; if (key === 'video_url') link.setAttribute('download', ''); else { link.target = '_blank'; link.rel = 'noopener'; } li.appendChild(link); }
            });
            for (const media of ['snapshot', 'clip']) {
                if (media === 'snapshot' ? !event.snapshot_url : !event.has_clip && !event.video_url) continue;
                const button = document.createElement('button');
                button.type = 'button'; button.textContent = 'Delete ' + media; button.className = 'delete-media';
                button.disabled = archiveBusy || event[media === 'snapshot' ? 'snapshot_deletable' : 'clip_deletable'] === false;
                if (button.disabled && !archiveBusy) button.title = 'Wait until recording/processing finishes';
                button.addEventListener('click', () => deleteMedia(event, media)); li.appendChild(button);
            }
            if (event.video_pending) li.appendChild(document.createTextNode('Recording / processing…'));
            else if (!event.snapshot_url && !event.video_url && !event.has_clip) li.appendChild(document.createTextNode('No saved media.'));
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
            $('recording-directory-info').textContent = 'Current: ' + status.recording_directory + ' | System default: ' + status.default_recording_directory + (status.storage_error ? ' | ' + status.storage_error : '');
            recordingEnabled = Boolean(status.continuous_enabled);
            $('continuous-toggle').textContent = recordingEnabled ? 'Stop continuous recording' : 'Start continuous recording';
            $('continuous-toggle').disabled = recordingAction || !status.continuous_available;
            $('continuous_enabled').disabled = !status.continuous_available;
            $('continuous-state').textContent = !status.continuous_available ? 'Install python3-av to enable continuous recording' :
                (status.continuous_state || 'Stopped') + (status.continuous_active ? ' — ' + status.continuous_actual_fps + ' fps' : '') +
                (status.continuous_error ? ': ' + status.continuous_error : '');

            $('preview-time').hidden = !status.show_live_time || !status.camera_ok;
            $('preview-time').textContent = status.capture_time ? CameraTime.recorded({unix: status.capture_time, local: status.capture_local_time}, status.timestamp_timezone) : 'Capture time unavailable';
            if (status.size) $('preview-wrap').style.aspectRatio = status.size[0] + ' / ' + status.size[1];
            if (status.camera_ok && (status.sequence !== sequence || previewFailed)) { sequence = status.sequence; preview(); }
            if (status.last_event && visual) lastEvent = status.last_event;
            if (!dirty && status.recording_error) message(status.recording_error, true);
            if (!status.ffmpeg_available) { $('save_video').disabled = true; $('save_video').title = 'Install ffmpeg on the server to enable clips'; }
            if (pollCount++ % 5 === 0 && !olderPage) await loadRecordings();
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
