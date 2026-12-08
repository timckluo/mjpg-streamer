(function () {
    'use strict';
    function start() {
        var controls = document.getElementById('time-controls');
        var frame = document.getElementById('streamwrap');
        if (!controls || !frame) return;
        var overlay = document.createElement('span');
        overlay.className = 'camera-time-overlay'; overlay.hidden = true;
        frame.style.position = 'relative'; frame.appendChild(overlay);
        var label = document.createElement('label');
        var enabled = document.createElement('input'); enabled.type = 'checkbox';
        label.appendChild(enabled); label.appendChild(document.createTextNode(' Show date & time '));
        var zone = document.createElement('select'); zone.setAttribute('aria-label', 'Timestamp time zone');
        [['local', 'Camera local time'], ['UTC', 'UTC']].forEach(function (item) {
            var option = document.createElement('option'); option.value = item[0]; option.textContent = item[1]; zone.appendChild(option);
        });
        zone.value = 'local';
        try { enabled.checked = localStorage.getItem('camera-show-time') === 'true'; zone.value = localStorage.getItem('camera-time-zone') || 'local'; } catch (error) {}
        controls.appendChild(label); controls.appendChild(zone);
        var sample = null, received = 0;
        function update() {
            overlay.hidden = !enabled.checked;
            if (!enabled.checked) return;
            if (!sample || performance.now() - received > 8000) { overlay.textContent = 'Waiting for camera time...'; return; }
            if (!(sample.fps > 0)) { overlay.textContent = 'Camera unavailable'; return; }
            overlay.textContent = CameraTime.format(sample.server_time_ms + performance.now() - received,
                zone.value === 'UTC' ? 0 : sample.utc_offset_minutes);
        }
        function save() {
            try { localStorage.setItem('camera-show-time', String(enabled.checked)); localStorage.setItem('camera-time-zone', zone.value); } catch (error) {}
            update();
        }
        enabled.addEventListener('change', save); zone.addEventListener('change', save);
        document.addEventListener('camera-clock', function (event) { sample = event.detail; received = performance.now(); update(); });
        update(); window.setInterval(update, 250);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
}());
