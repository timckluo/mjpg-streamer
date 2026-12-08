const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const CameraTime = require('../www/time.js');
const script = fs.readFileSync(path.join(__dirname, '../motion/playback.js'), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
const stamp = Date.UTC(2026, 11, 8) / 1000;
class Element {
    constructor() { this.listeners = {}; this.currentTime = 0; this.duration = 3; this.value = 'local'; this.checked = false; }
    addEventListener(name, fn) { this.listeners[name] = fn; }
}
class Cue {
    constructor(start, end, text) { this.startTime = start; this.endTime = end; this.text = text; }
}
async function player(timeline) {
    const elements = {};
    for (const id of ['recorded-video', 'show-recorded-time', 'playback-zone', 'playback-time', 'download-video', 'playback-status', 'timestamp-note']) elements[id] = new Element();
    const video = elements['recorded-video'];
    const cues = [];
    const track = {get cues() { return this.mode === 'disabled' ? null : cues; }, addCue(cue) { cues.push(cue); }, removeCue(cue) { cues.splice(cues.indexOf(cue), 1); }};
    video.addTextTrack = (kind, label) => { assert.equal(kind, 'captions'); assert.equal(label, 'Recorded date & time'); return track; };
    vm.runInNewContext(script, {
        CameraTime, URLSearchParams, Date, Math,
        document: {getElementById: id => elements[id]},
        localStorage: {getItem: () => null, setItem() {}},
        window: {VTTCue: Cue, setInterval() {}, location: {search: '?event=20261208T000000-deadbeef'}},
        fetch: async url => ({ok: true, json: async () => url.startsWith('/api/')
            ? {timestamp: new Date(stamp * 1000).toISOString(), video_url: '/clip.mp4', timeline_url: timeline ? '/timeline.json' : null} : timeline})
    });
    await flush();
    return {elements, video, track, show: elements['show-recorded-time'], zone: elements['playback-zone']};
}
(async () => {
    const {elements, video, track, show, zone} = await player({fps: 30, frames: [
        {offset: 0, unix: stamp, local: 'local zero'},
        {offset: .04, unix: stamp + .04, local: 'local zero'},
        {offset: .37, unix: stamp + 5, local: 'local five'},
        {offset: 2, unix: stamp + 9, local: 'local nine'}
    ]});
    assert.equal(track.mode, 'hidden');
    show.checked = true; show.listeners.change();
    assert.equal(track.mode, 'showing');
    assert.equal(elements['playback-time'].hidden, true, 'avoid duplicate HTML and native captions');
    assert.equal(track.cues.length, 3, 'merge identical labels while preserving variable-rate boundaries');
    assert.equal(track.cues[0].endTime, .37);
    assert.equal(track.cues[1].startTime, .37);
    assert.equal(track.cues[2].endTime, 3);
    assert.equal(track.cues[0].line, 0, 'timestamps are placed at the top of the video');
    // The cues belong to the video itself, so video-only fullscreen includes them.
    video.currentTime = .5; video.listeners.seeked();
    assert.equal(track.cues.find(cue => cue.startTime <= video.currentTime && cue.endTime > video.currentTime).text, 'local five');
    track.mode = 'disabled'; // Native fullscreen caption menu can select Off.
    zone.value = 'UTC'; zone.listeners.change();
    assert.equal(track.mode, 'showing');
    assert.equal(track.cues[1].text, '2026-12-08 00:00:05 UTC');
    video.duration = 4; video.listeners.durationchange();
    assert.equal(track.cues.at(-1).endTime, 4);
    show.checked = false; show.listeners.change(); assert.equal(track.mode, 'hidden');
    const older = await player(null);
    older.show.checked = true; older.show.listeners.change();
    assert.match(older.track.cues[0].text, /Event: .*Playback 0s/);
    older.video.currentTime = 7.5; older.video.listeners.seeked();
    assert.equal(older.track.cues[0].startTime, 7);
    assert.match(older.track.cues[0].text, /Playback 7s/);
    assert.equal(older.track.mode, 'showing', 'seeking older clips keeps native timestamps visible');
    older.video.currentTime = 1; older.video.listeners.seeked();
    assert.match(older.track.cues[0].text, /Playback 1s/);
    console.log('PASS video-attached fullscreen timestamp cues, variable timing, seeking, zones, duration changes, toggles, and legacy clips');
})().catch(error => { console.error(error); process.exitCode = 1; });
