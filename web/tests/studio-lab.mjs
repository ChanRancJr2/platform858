import assert from "node:assert/strict";
import {join} from "node:path";
import {button,capture,click,ready,scenario,see} from "./steps.mjs";

await scenario(async open=>{
  const page=await open("editor","/studio-lab");
  await see(page,"混合稿等待来源");
  await see(page,"V-01 可单独使用");
  await click(page,/00:41:55/);
  await see(page,/从 00:41:55 直接截取/);
  const media=process.env.APP858_COURSE_RUN;
  if(media){
    await page.waitForFunction(()=>document.querySelector(".st-view img")?.naturalWidth>0);
    assert.equal(await page.locator(".st-view img").evaluate(x=>x.naturalWidth),960);
  }
  await capture(page,"studio-track",[320,768,1024,1440,1366]);
  assert.ok(await button(page,"生成混合预览").isDisabled());
  await click(page,"预览当前课");
  await see(page,"内部预览 · 70 秒");
  await click(page,/V-02.*45 分钟/);
  await page.route("**/tasks/*/retry",async route=>{
    const original=await route.fetch();
    assert.equal(original.status(),200);
    await route.fulfill({status:200,contentType:"application/json",body:"{}"});
  },{times:1});
  await click(page,"仅重试本课转写");
  await see(page,"响应中断，请查原操作。");
  await click(page,"查原操作");
  await see(page,/已查回原记录/);
  await see(page,"额外重试 45 分钟");
  await click(page,/V-02.*45 分钟/);
  await click(page,"查证原尝试");
  await see(page,/原结果待查/);
  assert.equal(await button(page,"仅重试本课转写").count(),0);
  await click(page,"查证原尝试");
  await see(page,"混合稿可以取材");
  await see(page,/这幅图仅作示意/);
  await click(page,"生成混合预览");
  await see(page,"内部预览 · 130 秒");
  if(media){
    const video=page.getByLabel("内部预览片");
    await video.scrollIntoViewIfNeeded();
    await video.evaluate(async v=>{v.muted=true;await v.play()});
    await page.waitForFunction(()=>document.querySelector("video")?.currentTime>0.3);
    await video.evaluate(v=>{v.currentTime=v.duration-0.25});
    await page.waitForFunction(()=>{const v=document.querySelector("video");return v&&(v.currentTime>69||v.currentSrc.endsWith("/1"))});
    try{
      await page.waitForFunction(()=>document.querySelector("video")?.currentSrc.endsWith("/1")&&document.querySelector("video")?.currentTime>0.1);
    }catch(error){
      console.error("player",await video.evaluate(v=>[v.currentSrc.split("/").at(-1),v.currentTime,v.duration,v.paused,v.muted,v.readyState,v.error?.code]));
      throw error;
    }
    const facts=await video.evaluate(v=>{v.pause();return [v.videoWidth,v.videoHeight,v.duration]});
    assert.equal(facts[0]*9,facts[1]*16);
    assert.ok(Math.abs(facts[2]-60)<0.2);
    await capture(page,"studio-sequence");
  }
  await click(page,"模板首件");
  await see(page,/横轴右端越界/);
  await page.getByLabel("首件意见").fill("故意裁去右端，测试防护");
  await click(page,"核验并登记");
  await see(page,/关键区域截断，已暂停/);
  await capture(page,"studio-axis");
  await click(page,/视频 16:9/);
  await page.getByLabel("首件意见").fill("横屏独立展示");
  await click(page,"核验并登记");
  await see(page,"首件已通过");
  await click(page,/视频 9:16.*版本 2/);
  await page.getByLabel("首件意见").fill("已保留完整横轴");
  await click(page,"核验并登记");
  await capture(page,"studio-portrait",[320,768,1024,1440,1366]);
  await click(page,"外编回传");
  await click(page,"登记外编清单");
  if(media){
    assert.match(media,/^p07-[a-z0-9-]+$/);
    const select=page.getByLabel("核对本机成片");
    await select.setInputFiles(join("..",".local",media,"DY-B-r1.mp4"));
    await see(page,/文件与已复核的合成片不符/);
    assert.ok(await button(page,"确认回传").isDisabled());
    await select.setInputFiles(join("..",".local",media,"DY-B.mp4"));
    await see(page,"摘要匹配，可回传。");
  }else await see(page,"仅验证元数据，不接收文件。");
  await click(page,"确认回传");
  await see(page,"已核验回传");
  await click(page,"核对重复回传");
  await see(page,/已识别重复文件/);
  await page.getByRole("link",{name:"查看当前稿 V2"}).click();
  await ready(page);
  await see(page,/DY-B · 抖音视频/);
  await click(page,"提交审核");
  await see(page,/V2 · 待审/);
  console.log("verified production title, source, attempt receipt, axis, external file and submission",media?"MP4":"metadata");
});
