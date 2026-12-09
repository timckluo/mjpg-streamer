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
entries[0].snapshot_url = '/snapshot.jpg'; entries[0].snapshot_deletable = true;
for (const entry of entries.slice(0, 2)) Object.assign(entry, {clip_id: entries[0].id, has_clip: true, clip_deletable: true, video_url: '/shared.mp4'});
Object.assign(entries[2], {has_clip: true, clip_deletable: false, video_pending: true});
let confirmDelete = false, deleteRequests = 0, failDelete = false;
let poll, failNext = false, holdNext = false, release, archiveRequests = 0;
const flush = () => new Promise(resolve => setImmediate(resolve));
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../motion.js'), 'utf8'), {
    URL, URLSearchParams, Date, Math, Number, Object, Boolean, Error, Set,
    CameraTime: require('../../www/time.js'),
    document: {getElementById: $, createElement: () => new Element(), createElementNS: () => new Element(), createTextNode: text => ({textContent: text})},
    window: {confirm: () => confirmDelete, location: {href: 'http://p6:8081/'}, setInterval: fn => {poll = fn;}, addEventListener() {}},
    fetch: async (url, options) => {
        let data;
        if (url === '/api/settings') data = {areas: [], enabled: false, visual_alert: true};
        else if (url === '/api/status') data = {camera_ok: false, triggered_areas: [], ffmpeg_available: true, continuous_available: true};
        else if (url.endsWith('/delete')) {
            deleteRequests++;
            if (failDelete) { failDelete = false; return {ok: false, json: async () => ({error: 'delete failed'})}; }
            const entry = entries.find(entry => entry.id === url.split('/')[3]);
            const media = JSON.parse(options.body).media;
            if (media === 'snapshot') entry.snapshot_url = null;
            else for (const item of entries.filter(item => item.clip_id === entry.clip_id)) Object.assign(item, {video_url: null, playback_url: null, has_clip: false, clip_deletable: false});
            data = {deleted: media, clip_id: entry.clip_id, event: {...entry}};
        }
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
    const button = (index, text) => $('events').children[index].children.find(child => child.textContent === text);
    await button(0, 'Delete snapshot').listeners.click();
    assert.equal(deleteRequests, 0, 'canceling confirmation must not send deletion');
    confirmDelete = true; failDelete = true;
    await button(0, 'Delete snapshot').listeners.click();
    assert.match($('archive-status').textContent, /delete failed/);
    assert(button(0, 'Delete snapshot'), 'failed deletion keeps the media controls');
    await button(0, 'Delete snapshot').listeners.click();
    assert.equal(button(0, 'Delete snapshot'), undefined);
    assert(button(0, 'Delete clip'), 'snapshot removal preserves the clip');
    assert.equal(button(2, 'Delete clip').disabled, true, 'active clip cannot be deleted');
    await button(0, 'Delete clip').listeners.click();
    assert.equal(button(0, 'Delete clip'), undefined);
    assert.equal(button(1, 'Delete clip'), undefined, 'shared clip links update in every loaded event');
    assert.equal($('events').children.length, 50, 'deleting media preserves the expanded archive position');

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
    console.log('PASS 125 archive items, append/retry, polling preservation, duplicate requests, filter races, end-of-list, deletion confirmation/failure/shared clips, and empty archives');
})().catch(error => {console.error(error);process.exitCode = 1;});
