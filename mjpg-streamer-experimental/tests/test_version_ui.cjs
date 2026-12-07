const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '../www');
const pages = fs.readdirSync(root).filter(name => name.endsWith('.html') && fs.readFileSync(path.join(root,name),'utf8').includes('id="sidebar"'));
assert.equal(pages.length, 6);
for (const page of pages) {
    const html = fs.readFileSync(path.join(root,page), 'utf8');
    assert(html.includes('data-project-version'), page);
    assert(html.includes('data-camera-fps'), page);
    assert(html.includes('src="version.js"'), page);
}
assert(fs.readFileSync(path.join(root,'javascript.html'), 'utf8').includes('id="ravgfps"'));
function element() { return {children: [], appendChild(child) { this.children.push(child); }}; }
const versions = pages.map(element), runtime = pages.map(element);
let interval, callback, hidden = false, calls = 0;
let reply = {fps: 29.97, samples: 8}, fail = false;
const context = {
    document: {readyState: 'loading', get hidden() {return hidden;},
        querySelectorAll: selector => selector === '[data-project-version]' ? versions : runtime,
        createElement: element, createTextNode: text => ({textContent: text}),
        addEventListener: (name, fn) => {assert.equal(name, 'DOMContentLoaded'); callback = fn;}},
    window: {setInterval(fn, ms) {assert.equal(ms, 3000); interval = fn;}},
    fetch: async (url, options) => {
        assert.equal(url, 'stats_0.json'); assert.equal(options.cache, 'no-store'); calls++;
        if (fail) throw new Error('offline');
        return {ok: true, json: async () => reply};
    }, isFinite
};
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    vm.runInNewContext(fs.readFileSync(path.join(root, 'version.js'), 'utf8'), context);
    callback(); await flush();
    assert(versions[0].children.some(node => node.textContent === 'Web UI 2026.12.07'));
    assert(runtime.every(panel => panel.textContent === 'Camera: 30.0 fps'));
    hidden = true; const before = calls; interval(); await flush(); assert.equal(calls, before);
    hidden = false; reply = {fps: null}; interval(); await flush();
    assert(runtime.every(panel => panel.textContent === 'Camera FPS unavailable'));
    fail = true; interval(); await flush(); assert(runtime.every(panel => panel.textContent === 'Camera FPS unavailable'));
    fail = false; reply = {fps: 15}; interval(); await flush();
    assert(runtime.every(panel => panel.textContent === 'Camera: 15.0 fps'));
    console.log('PASS FPS on six sidebars, version rendering, legacy runtime preservation, hidden-tab pause, and recovery');
})().catch(error => {console.error(error); process.exitCode = 1;});
