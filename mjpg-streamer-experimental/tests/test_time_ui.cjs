const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const time = require('../www/time.js');
const base = Date.UTC(2026, 11, 8, 0, 0, 0);
assert.equal(time.format(base, 480), '2026-12-08 08:00:00 UTC+08:00');
assert.equal(time.format(base, -330), '2026-12-07 18:30:00 UTC-05:30');
assert.equal(time.format(base, 0), '2026-12-08 00:00:00 UTC');
const timeline = {fps: 2, frames: [{unix: base/1000, local: 'camera 08:00:00'},
    {unix: base/1000 + 5, local: 'camera 08:00:05'}, {unix: base/1000 + 7, local: 'camera 08:00:07'}]};
assert.equal(time.frameAt(timeline, .5).unix, base/1000 + 5);
assert.equal(time.frameAt(timeline, 99).unix, base/1000 + 7);
assert.equal(time.frameAt(timeline, -1).unix, base/1000);
assert.equal(time.frameAt(null, 10), null);
const variable = {fps:30, frames:[{offset:0,unix:1},{offset:.1,unix:2},{offset:.37,unix:3}]};
assert.equal(time.frameAt(variable,.11).unix,2);
assert.equal(time.frameAt(variable,.5).unix,3);
class Element {
    constructor() {this.children=[];this.listeners={};this.style={};this.hidden=false;this.checked=false;this.value='local';this.currentTime=0;}
    appendChild(child) {this.children.push(child);return child;}
    addEventListener(name, fn) {this.listeners[name]=fn;}
    setAttribute() {}
}
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    // Live clock follows the server's clock and camera offset, independent of browser timezone.
    const controls=new Element(), frame=new Element(); let tick=0, interval, clock;
    const store=new Map();
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../www/time-overlay.js'),'utf8'), {
        CameraTime: time, performance:{now:()=>tick}, localStorage:{getItem:key=>store.get(key),setItem:(key,value)=>store.set(key,value)},
        document:{readyState:'complete',getElementById:id=>id==='time-controls'?controls:frame,
            createElement:()=>new Element(),createTextNode:text=>({textContent:text}),
            addEventListener:(name,fn)=>{if(name==='camera-clock')clock=fn;}},
        window:{setInterval:fn=>{interval=fn;}}
    });
    const enabled=controls.children[0].children[0], zone=controls.children[1], overlay=frame.children[0];
    assert.equal(overlay.hidden,true);
    enabled.checked=true; enabled.listeners.change();
    clock({detail:{server_time_ms:base,utc_offset_minutes:480,fps:30}});
    assert.equal(overlay.textContent,'2026-12-08 08:00:00 UTC+08:00');
    tick=2000;interval();assert.equal(overlay.textContent,'2026-12-08 08:00:02 UTC+08:00');
    zone.value='UTC';zone.listeners.change();assert.equal(overlay.textContent,'2026-12-08 00:00:02 UTC');
    tick=9000;interval();assert.match(overlay.textContent,/Waiting/);
    clock({detail:{server_time_ms:base,utc_offset_minutes:480,fps:null}});assert.equal(overlay.textContent,'Camera unavailable');
    enabled.checked=false;enabled.listeners.change();assert.equal(overlay.hidden,true);
    // Playback maps the media position to stored capture times, including seeks and gaps.
    const elements={};for(const id of ['recorded-video','show-recorded-time','playback-zone','playback-time','download-video','playback-status','timestamp-note'])elements[id]=new Element();
    elements['playback-zone'].value='UTC'; let render;
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../motion/playback.js'),'utf8'), {
        CameraTime:time,URLSearchParams,Date,Math,
        localStorage:{getItem:()=>null,setItem(){}},document:{getElementById:id=>elements[id]},
        window:{location:{search:'?event=20261208T000000-deadbeef'},setInterval:fn=>{render=fn;}},
        fetch:async url=>({ok:true,json:async()=>url.startsWith('/api/')?{timestamp:new Date(base).toISOString(),video_url:'/clip.mp4',timeline_url:'/timeline.json'}:timeline})
    });
    await flush();
    const video=elements['recorded-video'], show=elements['show-recorded-time'], output=elements['playback-time'];
    show.checked=true;show.listeners.change();
    assert.equal(output.textContent,'camera 08:00:00');
    video.currentTime=.5;video.listeners.seeked();assert.equal(output.textContent,'camera 08:00:05');
    elements['playback-zone'].value='UTC';elements['playback-zone'].listeners.change();assert.equal(output.textContent,'2026-12-08 00:00:05 UTC');
    render();assert.equal(output.textContent,'2026-12-08 00:00:05 UTC'); // paused position stays fixed
    video.currentTime=0;video.listeners.seeked();assert.equal(output.textContent,'2026-12-08 00:00:00 UTC');
    show.checked=false;show.listeners.change();assert.equal(output.hidden,true);
    console.log('PASS optional live/server time, zones, stale-camera handling, per-frame playback, pause, and seeking');
})().catch(error=>{console.error(error);process.exitCode=1;});
