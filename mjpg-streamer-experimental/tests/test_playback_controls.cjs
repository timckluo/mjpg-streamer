const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const CameraTime = require('../www/time.js');
class Element {
    constructor() { this.listeners = {}; this.attributes = {}; this.value = ''; this.checked = false; this.tagName = 'DIV'; }
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
    async emit(name, event = {}) { for (const fn of this.listeners[name] || []) await fn(event); }
    setAttribute(name, value) { this.attributes[name] = value; }
}
(async () => {
    const ids = ['recorded-video', 'show-recorded-time', 'playback-zone', 'playback-time', 'download-video', 'playback-status', 'timestamp-note',
        'playback-seek', 'playback-frame', 'playback-speed', 'skip-back', 'skip-forward', 'fast-forward', 'seek-position', 'seek-go',
        'playback-fullscreen', 'transport-status', 'playback-position'];
    const elements = Object.fromEntries(ids.map(id => [id, new Element()]));
    const $ = id => elements[id];
    const document = new Element(); document.getElementById = $;
    const video = $('recorded-video');
    video.currentTime = 0; video.duration = NaN; video.playbackRate = 1; video.tagName = 'VIDEO';
    const cues = [];
    const track = {cues, addCue: cue => cues.push(cue), removeCue: cue => cues.splice(cues.indexOf(cue), 1)};
    video.addTextTrack = () => track;
    class Cue { constructor(start, end, text) { this.startTime = start; this.endTime = end; this.text = text; } }
    $('playback-frame').requestFullscreen = async function() { document.fullscreenElement = this; await document.emit('fullscreenchange'); };
    document.exitFullscreen = async () => { document.fullscreenElement = null; await document.emit('fullscreenchange'); };
    const stamp = Date.UTC(2026, 11, 8) / 1000;
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../motion/playback.js'), 'utf8'), {
        CameraTime, URLSearchParams, Date, Math, document,
        localStorage: {getItem: () => null, setItem() {}},
        window: {VTTCue: Cue, setInterval() {}, location: {search: '?event=20261208T000000-deadbeef'}},
        fetch: async url => ({ok: true, json: async () => url.startsWith('/api/')
            ? {timestamp: new Date(stamp * 1000).toISOString(), video_url: '/clip.mp4', timeline_url: '/timeline.json'}
            : {fps: 1, frames: [{unix: stamp, offset: 0}, {unix: stamp + 40, offset: 30}]}})
    });
    await new Promise(resolve => setImmediate(resolve));
    assert.equal($('playback-seek').disabled, true, 'unknown duration cannot be sought');
    video.duration = 120; await video.emit('loadedmetadata');
    assert.equal($('playback-seek').disabled, false);
    assert.equal($('playback-position').textContent, '0:00 / 2:00');
    $('show-recorded-time').checked = true; await $('show-recorded-time').emit('change');
    $('playback-seek').value = '35.5'; await $('playback-seek').emit('input');
    assert.equal(video.currentTime, 35.5);
    assert.match($('playback-time').textContent, /00:00:40 UTC/);
    assert.equal(track.mode, 'showing');
    await $('skip-back').emit('click'); assert.equal(video.currentTime, 25.5);
    await $('skip-forward').emit('click'); assert.equal(video.currentTime, 35.5);
    for (const rate of [2, 4, 8, 16, 1]) { await $('fast-forward').emit('click'); assert.equal(video.playbackRate, rate); }
    $('playback-speed').value = '0.5'; await $('playback-speed').emit('change'); assert.equal(video.playbackRate, .5);
    video.playbackRate = 4; await video.emit('ratechange'); assert.equal($('playback-speed').value, '4');
    $('seek-position').value = '1:30'; await $('seek-go').emit('click'); assert.equal(video.currentTime, 90);
    $('seek-position').value = '1:70'; await $('seek-go').emit('click'); assert.equal(video.currentTime, 90); assert.match($('transport-status').textContent, /Enter seconds/);
    $('seek-position').value = '99999'; await $('seek-go').emit('click'); assert.equal(video.currentTime, 120);
    $('playback-seek').value = '-10'; await $('playback-seek').emit('input'); assert.equal(video.currentTime, 0);
    $('seek-position').value = '00:00:09'; await $('seek-position').emit('keydown', {key: 'Enter', preventDefault() {}}); assert.equal(video.currentTime, 9);
    const key = (name, extra = {}) => $('playback-frame').emit('keydown', {key: name, target: video, preventDefault() {}, ...extra});
    await key('ArrowRight', {shiftKey: true}); assert.equal(video.currentTime, 69);
    await key('ArrowLeft'); assert.equal(video.currentTime, 59);
    await key('Home'); assert.equal(video.currentTime, 0);
    await key('End'); assert.equal(video.currentTime, 120);
    await key('Home', {target: {tagName: 'INPUT'}}); assert.equal(video.currentTime, 120, 'typing does not seek');
    await key('Home', {ctrlKey: true}); assert.equal(video.currentTime, 120);
    await key('['); assert.equal(video.playbackRate, 2);
    await key(']'); assert.equal(video.playbackRate, 4);
    await $('playback-fullscreen').emit('click');
    assert.equal(document.fullscreenElement, $('playback-frame'));
    assert.equal($('playback-fullscreen').textContent, 'Exit fullscreen');
    await $('skip-back').emit('click'); assert.equal(video.currentTime, 110, 'transport remains usable in wrapper fullscreen');
    await $('playback-fullscreen').emit('click'); assert.equal(document.fullscreenElement, null);
    $('playback-frame').requestFullscreen = null;
    document.fullscreenElement = null;
    // A rejected user-agent speed is reported and the displayed rate stays accurate.
    let rate = video.playbackRate;
    Object.defineProperty(video, 'playbackRate', {get: () => rate, set: value => { if (value > 4) throw new Error('unsupported'); rate = value; }});
    $('playback-speed').value = '16'; await $('playback-speed').emit('change');
    assert.equal(video.playbackRate, 4); assert.equal($('playback-speed').value, '4'); assert.match($('transport-status').textContent, /does not support/);
    video.error = {}; await video.emit('error'); assert.equal($('playback-seek').disabled, true);
    console.log('PASS playback speed, fast-forward cycling, seeking, jump validation, limits, shortcuts, fullscreen controls, and synchronized timestamps');
})().catch(error => {console.error(error); process.exitCode = 1;});
