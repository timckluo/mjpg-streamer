const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
class Element {
    constructor() { this.children = []; this.listeners = {}; this.style = {}; this.value = ''; this.classList = {toggle() {}, add() {}}; }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    appendChild(node) { this.children.push(node); return node; }
    replaceChildren() { this.children = []; }
    setAttribute() {}
}
const elements = {};
const $ = id => elements[id] ||= new Element();
$('recording-filter').value = 'all';
const entries = Array.from({length: 125}, (_, i) => ({
    id: '20261209T000000-' + (125 - i).toString(16).padStart(8, '0'), timestamp: '2026-12-09T00:00:00Z', areas: [],
    recording_type: i % 2 ? 'motion' : 'continuous', playback_url: '/playback.html?event=' + i
}));
let poll, failNext = false, holdNext = false, release, archiveRequests = 0;
const flush = () => new Promise(resolve => setImmediate(resolve));
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../motion.js'), 'utf8'), {
    URL, URLSearchParams, Date, Math, Number, Object, Boolean, Error, Set,
    CameraTime: require('../../www/time.js'),
    document: {getElementById: $, createElement: () => new Element(), createElementNS: () => new Element(), createTextNode: text => ({textContent: text})},
    window: {location: {href: 'http://p6:8081/'}, setInterval: fn => {poll = fn;}, addEventListener() {}},
    fetch: async url => {
        let data;
        if (url === '/api/settings') data = {areas: [], enabled: false, visual_alert: true};
        else if (url === '/api/status') data = {camera_ok: false, triggered_areas: [], ffmpeg_available: true, continuous_available: true};
        else if (url.startsWith('/api/events')) {
            archiveRequests++;
            const query = new URL(url, 'http://p6').searchParams;
            let filtered = entries.filter(event => !query.has('kind') || event.recording_type === query.get('kind'));
            if (query.has('before')) filtered = filtered.filter(event => event.id < query.get('before'));
            data = filtered.slice(0, 50);
            if (holdNext) { holdNext = false; await new Promise(resolve => {release = resolve;}); }
            if (failNext) { failNext = false; return {ok: false, json: async () => ({error: 'temporary failure'})}; }
        } else throw new Error('Unexpected request ' + url);
        return {ok: true, json: async () => data};
    }
});
(async () => {
    await flush();
    assert.equal($('events').children.length, 50);
    assert.match($('archive-status').textContent, /Showing 50/);
    assert.equal($('older-recordings').disabled, false);
    holdNext = true;
    const pending = $('more-recordings').listeners.click();
    const count = archiveRequests;
    await $('older-recordings').listeners.click();
    assert.equal(archiveRequests, count, 'duplicate clicks cannot fetch/append the same page twice');
    assert.equal($('more-recordings').disabled, true);
    release(); await pending;
    assert.equal($('events').children.length, 100);
    assert.match($('archive-status').textContent, /Showing 100/);
    for (let i = 0; i < 15; i++) await poll();
    assert.equal($('events').children.length, 100, 'status polling must not truncate the expanded archive');
    failNext = true; await $('more-recordings').listeners.click();
    assert.equal($('events').children.length, 100);
    assert.match($('archive-status').textContent, /temporary failure/);
    assert.equal($('more-recordings').disabled, false, 'failed page requests can be retried');
    await $('older-recordings').listeners.click();
    assert.equal($('events').children.length, 125);
    assert.match($('archive-status').textContent, /No more older/);
    assert.equal($('older-recordings').disabled, true);
    assert.equal($('more-recordings').disabled, true);
    await $('newest-recordings').listeners.click();
    assert.equal($('events').children.length, 50);
    holdNext = true;
    const stale = $('more-recordings').listeners.click();
    $('recording-filter').value = 'motion';
    await $('recording-filter').listeners.change();
    assert.equal($('events').children.length, 50);
    release(); await stale;
    assert.equal($('events').children.length, 50, 'old filter responses cannot append to a new filter');
    await $('more-recordings').listeners.click();
    assert.equal($('events').children.length, 62);
    // Exactly 50 entries can produce an empty next batch; keep all loaded rows.
    entries.splice(50);
    $('recording-filter').value = 'all'; await $('recording-filter').listeners.change();
    assert.equal($('events').children.length, 50);
    await $('more-recordings').listeners.click();
    assert.equal($('events').children.length, 50);
    assert.equal($('more-recordings').disabled, true);
    entries.splice(0); await $('newest-recordings').listeners.click();
    assert.match($('archive-status').textContent, /No recordings/);
    assert.equal($('more-recordings').disabled, true);
    console.log('PASS 125 archive items, append/retry, polling preservation, duplicate requests, filter races, end-of-list and empty archives');
})().catch(error => {console.error(error);process.exitCode = 1;});
