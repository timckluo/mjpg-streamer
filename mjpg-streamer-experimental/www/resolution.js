/* Live resolution controls for input_uvc camera 0. */
(function () {
    'use strict';
    function init() {
        var panel = document.getElementById('resolution-controls');
        if (!panel) return;
        var label = document.createElement('label');
        label.htmlFor = 'camera-resolution';
        label.textContent = 'Resolution: ';
        var select = document.createElement('select');
        select.id = 'camera-resolution';
        select.disabled = true;
        var status = document.createElement('span');
        status.setAttribute('role', 'status');
        status.setAttribute('aria-live', 'polite');
        status.style.marginLeft = '0.75em';
        panel.appendChild(label);
        panel.appendChild(select);
        panel.appendChild(status);
        var busy = false;
        function request(url) {
            return fetch(url, {cache: 'no-store'}).then(function (response) {
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response.text();
            });
        }
        function refresh() {
            return request('input_0.json').then(function (text) {
                var formats = JSON.parse(text).formats || [];
                var format = formats.filter(function (item) {
                    return item.current === true || item.current === 'true';
                })[0];
                if (!format || !format.resolutions) throw new Error('No supported modes');
                select.textContent = '';
                Object.keys(format.resolutions).sort(function (a, b) {
                    function area(key) {
                        var size = format.resolutions[key].split('x');
                        return Number(size[0]) * Number(size[1]);
                    }
                    return area(b) - area(a);
                }).forEach(function (index) {
                    var option = document.createElement('option');
                    option.value = index;
                    option.textContent = format.resolutions[index];
                    select.appendChild(option);
                });
                select.value = String(format.currentResolution);
                select.disabled = false;
                status.textContent = 'Live: ' + (format.resolutions[format.currentResolution] || 'unknown');
            });
        }
        select.addEventListener('change', function () {
            if (busy) return;
            busy = true;
            select.disabled = true;
            status.textContent = 'Changing resolution...';
            request('./?action=command&dest=0&plugin=0&id=0&group=2&value=' + encodeURIComponent(select.value))
                .then(function (text) {
                    if (!/^\s*0:\s*0\s*$/.test(text)) throw new Error('Camera rejected the change');
                    var image = document.getElementById('streamimage');
                    if (image) image.src = './?action=stream&t=' + Date.now();
                    return refresh();
                }).catch(function () {
                    return refresh().catch(function () {}).then(function () {
                        status.textContent = 'Could not change resolution. Please try again.';
                    });
                }).then(function () {
                    busy = false;
                    select.disabled = select.options.length === 0;
                });
        });
        function update() {
            if (busy || document.activeElement === select) return;
            busy = true;
            refresh().catch(function () {
                select.disabled = true;
                status.textContent = 'Camera unavailable; retrying...';
            }).then(function () { busy = false; });
        }
        update();
        window.setInterval(update, 5000);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
}());
