/* Shared fork UI version. Bump this date when publishing UI updates. */
(function () {
    'use strict';
    var version = '2026.12.07';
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
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', render);
    else render();
}());
