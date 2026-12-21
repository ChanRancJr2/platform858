import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';

const run = process.argv[2];
assert.match(run, /^p07-[a-z0-9-]+$/);
const folder = new URL('../../.local/'+run+'/',import.meta.url);
const report = JSON.parse(await readFile(new URL('report.json',folder),'utf8'));
for(const channel of ['msedge','chrome']){
  const browser=await chromium.launch({channel});
  try{
    const page=await browser.newPage({offline:true});
    const errors=[];
    page.on('pageerror', e=>errors.push(e.message));
    await page.goto(new URL('index.html',folder).href);
    await page.locator('summary').click();
    assert.ok(await page.locator('details[open]').count());
    await page.locator('summary').click();
    const tabs=page.locator('nav button');
    assert.equal(await tabs.count(),11);
    for(const width of [390,1366]){
      await page.setViewportSize({width,height:864});
      for(const tab of await tabs.all()){
        const id=await tab.innerText();
        await tab.click();
        const active=page.locator('article:visible');
        assert.equal(await active.getAttribute('id'),id);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        if(!report.cuts[id]){
          assert.equal(await active.locator('svg').count(),id.startsWith('XHS')?4:3);
          continue;
        }
        const v=active.locator('video');
        const m=report.cuts[id];
        await page.waitForFunction(()=>document.querySelector('article:not([hidden]) video')?.readyState>=1);
        const shots=active.locator('aside button');
        for(const shot of await shots.all()){
          await shot.click();
          const time=Number(await shot.getAttribute('data-at'));
          await page.waitForFunction(t=>{
            const el=document.querySelector('article:not([hidden]) video');
            return !el.seeking && Math.abs(el.currentTime-t)<0.1 && el.readyState>=2;
          },time);
        }
        if(width===390)continue;
        const meta=await v.evaluate(async el=>{
          el.currentTime=0;
          el.playbackRate=4;
          await el.play();
          await new Promise((resolve,reject)=>{
            const timer=setTimeout(()=>reject(Error('playback timeout')),20000);
            el.onended=()=>{clearTimeout(timer);resolve()};
          });
          return [el.videoWidth,el.videoHeight,el.duration,el.getVideoPlaybackQuality().totalVideoFrames,
                  el.webkitAudioDecodedByteCount];
        });
        console.log(channel,id,meta);
        assert.deepEqual(meta.slice(0,2),[m.width,m.height]);
        assert.ok(Math.abs(meta[2]-m.duration)<0.1 && meta[3]>0 && meta[4]>0);
      }
    }
    assert.deepEqual(errors,[]);
  }finally{await browser.close()}
}
