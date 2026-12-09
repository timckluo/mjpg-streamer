/* Exercise UI editing and responses without a camera or external receiver. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
class Element {
    constructor(type = '') { this.type = type; this.children = []; this.listeners = {}; this.style = {}; this.attributes = {}; this.classList = {toggle() {}, add() {}}; }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    appendChild(node) { this.children.push(node); return node; }
    replaceChildren() { this.children = []; }
    setAttribute(name, value) { this.attributes[name] = value; }
    getBoundingClientRect() { return {left: 0, top: 0, width: 1000, height: 500}; }
    setPointerCapture() {}
    releasePointerCapture() {}
}
const booleans = ['enabled', 'visual_alert', 'save_snapshot', 'save_video', 'webhook_enabled', 'show_live_time', 'record_timestamp', 'continuous_enabled'];
const numbers = ['pixel_threshold', 'min_changed_percent', 'confirm_frames', 'cooldown_seconds', 'sample_fps', 'pre_roll_seconds', 'post_roll_seconds', 'retention_days', 'max_storage_mb', 'continuous_segment_seconds', 'continuous_fps'];
let settings = {enabled: false, visual_alert: true, save_snapshot: false, save_video: false,
    webhook_enabled: false, show_live_time: false, record_timestamp: false, timestamp_timezone: 'local', continuous_enabled: false, continuous_segment_seconds: 60, continuous_fps: 30, recording_directory: '', webhook_url: '', pixel_threshold: 25, min_changed_percent: 3,
    confirm_frames: 2, cooldown_seconds: 10, sample_fps: 3, pre_roll_seconds: 2,
    post_roll_seconds: 5, retention_days: 7, max_storage_mb: 1024, areas: []};
const elements = {};
for (const id of [...booleans, ...numbers, 'webhook_url', 'areas-overlay', 'preview', 'preview-wrap',
    'recording_directory', 'recording-directory-info', 'continuous-toggle', 'continuous-state', 'recording-filter', 'newest-recordings', 'older-recordings', 'more-recordings', 'archive-status', 'timestamp_timezone', 'preview-time', 'stream-link', 'clear-areas', 'area-list', 'settings-form', 'message', 'save', 'events',
    'motion-state', 'camera-size', 'webhook-state']) elements[id] = new Element(booleans.includes(id) ? 'checkbox' : numbers.includes(id) ? 'number' : 'url');
let interval, saved = null, failSave = false;
elements['recording-filter'].value = 'all';
const context = {URL, URLSearchParams, Date, Math, Number, Object, Boolean, Error, CameraTime: require('../../www/time.js'),
    document: {getElementById: id => elements[id], createElement: () => new Element(), createElementNS: () => new Element(), createTextNode: text => ({textContent: text})},
    window: {location: {href: 'http://[::1]:8081/'}, setInterval: fn => {interval = fn;}, addEventListener() {}},
    fetch: async (url, options) => {
        let data;
        if (url === '/api/settings') {
            if (options.method) {
                if (failSave) return {ok: false, json: async () => ({error: 'Invalid webhook URL'})};
                saved = JSON.parse(options.body); settings = saved;
            }
            data = settings;
        } else if (url === '/api/recording') { settings.continuous_enabled = JSON.parse(options.body).enabled; data = settings;
        } else if (url === '/api/status') data = {visual_alert: true, triggered_areas: [0], enabled: true,
            camera_ok: true, motion: true, size: [1920, 1080], sequence: 1, ffmpeg_available: true,
            webhook_status: 'Delivered', recording_error: '', continuous_available: true, continuous_enabled: settings.continuous_enabled, continuous_state: 'Stopped', recording_directory: '/default/events', default_recording_directory: '/default/events'};
        else if (url === '/api/events') data = [{timestamp: new Date().toISOString(), areas: [1], snapshot_url: '/events/test/snapshot.jpg', playback_url: '/playback.html?event=test', video_url: '/events/test/clip.mp4'}];
        else throw new Error('Unexpected URL ' + url);
        return {ok: true, json: async () => data};
    }};
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../motion.js'), 'utf8'), context);
    await flush();
    assert.equal(elements.save.disabled, false);
    await elements['continuous-toggle'].listeners.click(); await flush();
    assert.equal(settings.continuous_enabled, true);
    await elements['continuous-toggle'].listeners.click(); await flush();
    assert.equal(settings.continuous_enabled, false);
    const links = elements.events.children[0].children;
    assert(links.some(link => link.textContent === 'Play clip'));
    assert(links.some(link => link.textContent === 'Download MP4' && link.attributes.download === ''));
    assert.equal(elements['stream-link'].href, 'http://[::1]:8080/stream.html');
    const overlay = elements['areas-overlay'];
    function rectangle(x1, y1, x2, y2) {
        const event = (x, y) => ({clientX: x, clientY: y, button: 0, pointerId: 1, preventDefault() {}});
        overlay.listeners.pointerdown(event(x1, y1));
        overlay.listeners.pointermove(event(x2, y2));
        overlay.listeners.pointerup(event(x2, y2));
    }
    rectangle(100, 50, 500, 250);
    rectangle(950, 450, 700, 300); // Reverse drag is normalized too.
    assert.equal(elements['area-list'].children.length, 2);
    for (const id of booleans) elements[id].checked = true;
    elements.webhook_url.value = 'http://127.0.0.1/receiver';
    await elements['settings-form'].listeners.submit({preventDefault() {}});
    assert.equal(saved.areas.length, 2);
    assert.deepEqual(saved.areas[0], {x: .1, y: .1, width: .4, height: .4});
    assert.equal(saved.save_snapshot, true); assert.equal(saved.save_video, true); assert.equal(saved.webhook_enabled, true);
    assert.equal(saved.webhook_url, 'http://127.0.0.1/receiver');
    assert.equal(saved.show_live_time, true); assert.equal(saved.record_timestamp, true);
    assert.equal(saved.timestamp_timezone, 'local');
    assert.equal(saved.continuous_enabled, true);
    assert.equal(saved.recording_directory, '');
    assert.equal(saved.continuous_segment_seconds, 60);
    assert.equal(saved.continuous_fps, 30);
    assert.match(elements.message.textContent, /saved/);
    const remove = elements['area-list'].children[0].children[1];
    remove.listeners.click();
    assert.equal(elements['area-list'].children.length, 1);
    failSave = true;
    await elements['settings-form'].listeners.submit({preventDefault() {}});
    assert.equal(elements.message.textContent, 'Invalid webhook URL');
    assert.equal(elements.save.disabled, false);
    elements['clear-areas'].listeners.click();
    assert.equal(elements['area-list'].children.length, 0);
    console.log('PASS multi-area drawing, reverse drag, normalized coordinates, independent responses, removal, clearing, and save errors');
})().catch(error => {console.error(error); process.exitCode = 1;});
