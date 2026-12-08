/* Shared time formatting and recorded-frame lookup; no browser clock for playback. */
(function (root) {
    'use strict';
    function format(millis, offset) {
        offset = Number(offset) || 0;
        var date = new Date(millis + offset * 60000);
        if (!isFinite(date.getTime())) return 'Time unavailable';
        var text = date.toISOString().slice(0, 19).replace('T', ' ');
        if (!offset) return text + ' UTC';
        var magnitude = Math.abs(offset);
        return text + ' UTC' + (offset < 0 ? '-' : '+') +
            String(Math.floor(magnitude / 60)).padStart(2, '0') + ':' + String(magnitude % 60).padStart(2, '0');
    }
    function frameAt(timeline, seconds) {
        if (!timeline || !Array.isArray(timeline.frames) || !timeline.frames.length || !(timeline.fps > 0)) return null;
        var position = Math.max(0, Number(seconds) || 0);
        if (typeof timeline.frames[0].offset === 'number') {
            var low = 0, high = timeline.frames.length;
            while (low < high) {
                var middle = Math.floor((low + high) / 2);
                if (timeline.frames[middle].offset <= position + 0.00001) low = middle + 1;
                else high = middle;
            }
            return timeline.frames[Math.max(0, low - 1)];
        }
        var index = Math.floor(position * timeline.fps + 0.00001);
        return timeline.frames[Math.min(timeline.frames.length - 1, index)];
    }
    function recorded(frame, zone) {
        if (!frame || typeof frame.unix !== 'number') return 'Capture time unavailable';
        return zone === 'local' && frame.local ? frame.local : format(frame.unix * 1000, 0);
    }
    var api = {format: format, frameAt: frameAt, recorded: recorded};
    root.CameraTime = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
}(typeof window === 'undefined' ? globalThis : window));
