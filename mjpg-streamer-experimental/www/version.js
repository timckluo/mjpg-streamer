/* Shared fork UI version. Bump this date when publishing UI updates. */
(function () {
    'use strict';
    var version = '2026.12.08';
    var repository = 'https://github.com/timckluo/mjpg-streamer';
    function render() {
        var panels = document.querySelectorAll('[data-project-version]');
        for (var i = 0; i < panels.length; i++) {
            var panel = panels[i];
            panel.textContent = '';
            var link = document.createElement('a');
            link.href = repository;
            link.textContent = 'timckluo fork';
            panel.appendChild(link);
            panel.appendChild(document.createElement('br'));
            panel.appendChild(document.createTextNode('Web UI ' + version));
            panel.appendChild(document.createElement('br'));
            panel.appendChild(document.createTextNode('Tested: Raspberry Pi 5 / Raspberry Pi OS'));
        }
    }
    function start() {
        render();
        var panels = document.querySelectorAll('[data-camera-fps]');
        var busy = false;
        function show(text) {
            for (var i = 0; i < panels.length; i++) panels[i].textContent = text;
        }
        function update() {
            if (busy || document.hidden || !panels.length) return;
            if (typeof fetch !== 'function') { show('Camera FPS unavailable'); return; }
            busy = true;
            fetch('stats_0.json', {cache: 'no-store'}).then(function (response) {
                if (!response.ok) throw new Error('FPS unavailable');
                return response.json();
            }).then(function (stats) {
                if (typeof CustomEvent === 'function' && typeof stats.server_time_ms === 'number') {
                    document.dispatchEvent(new CustomEvent('camera-clock', {detail: stats}));
                }
                show(typeof stats.fps === 'number' && isFinite(stats.fps) && stats.fps > 0
                    ? 'Camera: ' + stats.fps.toFixed(1) + ' fps' : 'Camera FPS unavailable');
            }).catch(function () {
                show('Camera FPS unavailable');
            }).then(function () { busy = false; });
        }
        update();
        window.setInterval(update, 3000);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
}());
