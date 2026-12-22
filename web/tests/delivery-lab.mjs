import assert from "node:assert/strict";
import {join} from "node:path";
import {chromium} from "playwright";

// One isolated desktop role per invocation. Never pass the synthetic cookie in argv or logs.
let raw="";
for await (const chunk of process.stdin) raw+=chunk;
const {origin,channel,profile,token,action,shots}=JSON.parse(raw);
assert.match(origin,/^https:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/);
assert.ok(["chrome","msedge"].includes(channel));
assert.ok(["edit","approve","recovery","cash","class"].includes(action));
let ctx, page, stage="launch";
const bad=[];
const result={channel,action};
async function shot(name){
  await page.evaluate(()=>document.fonts.ready);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.screenshot({path:join(shots,channel+"-"+name+".png"),fullPage:true});
}
const ready=()=>page.locator("main[aria-busy=false]").waitFor();
async function click(name){
  stage=String(name);
  await page.getByRole("button",{name,exact:typeof name==="string"}).click();
  await ready();
}
async function see(label){
  stage=String(label);
  await page.getByText(label,{exact:typeof label==="string"}).first().waitFor();
}
try {
  ctx=await chromium.launchPersistentContext(profile,{channel,headless:true,
    ignoreHTTPSErrors:false,serviceWorkers:"block",viewport:{width:1366,height:900},
    args:["--no-proxy-server","--disable-background-networking"]});
  await ctx.route("**/*",route=>{
    if(new URL(route.request().url()).origin===origin)return route.continue();
    bad.push("external");
    return route.abort();
  });
  await ctx.addCookies([{name:"__Host-platform858",value:token,url:origin+"/",
    httpOnly:true,secure:true,sameSite:"Strict"}]);
  page=ctx.pages()[0];
  page.setDefaultTimeout(12000);
  page.on("pageerror",()=>bad.push("script"));
  page.on("response",r=>{if(r.status()>=400)bad.push(r.status())});
  const path=action==="cash"?"/reception-lab":action==="class"?"/teaching-lab":"/workflow-lab";
  stage="https";
  const entry=await page.goto(origin+path);
  assert.equal(entry.status(),200);
  const security=await entry.securityDetails();
  assert.ok(/^TLS 1\.[23]$/.test(security.protocol));
  result.protocol=security.protocol;
  result.version=ctx.browser().version();
  assert.equal(page.url(),origin+path);
  assert.ok(await page.evaluate(()=>isSecureContext&&!document.cookie.includes("platform858")));
  stage="desk";
  await ready();
  if(action==="edit"){
    await click(/XHS-A/);
    await page.getByLabel("取材范围").selectOption("independent");
    await click("建立简报");
    await page.getByLabel("行动引导",{exact:true}).fill("私信发送你画的卷积图");
    await click("保存草稿");
    await click("提交审核");
    await see("V1 · 待审");
    await shot("01-draft");
  }else if(action==="approve"){
    await click(/XHS-A/);
    await see("私信发送你画的卷积图");
    result.charts=await page.locator("figure svg").count();
    assert.equal(result.charts,4);
    await page.getByLabel("位置").fill("第 1 至 4 页");
    await page.getByLabel("依据").fill("已核等宽条件与不等宽反例");
    await click("签认此版");
    await click("发起模拟交付");
    await click("查证原回执");
    await see("V1 · 已确认交付");
    await shot("02-delivered");
  }else if(action==="recovery"){
    await click(/BL-A/);
    await see("当前素材许可已变更，请重新核准取材范围。");
    assert.equal(await page.locator("video").count(),0);
    await shot("03-revoked");
    await click(/DY-B/);
    await see("V2 · 已确认交付");
    stage="playback";
    const v=page.locator("video");
    await v.evaluate(async node=>{node.muted=true;node.playbackRate=2;await node.play()});
    await page.waitForFunction(()=>document.querySelector("video")?.currentTime>2);
    await shot("04-play");
    await page.waitForFunction(()=>document.querySelector("video")?.ended,null,{timeout:30000});
    result.movie=await v.evaluate(node=>({width:node.videoWidth,height:node.videoHeight,
      seconds:node.duration,played:node.played.end(0)-node.played.start(0),
      frames:node.getVideoPlaybackQuality().totalVideoFrames}));
    const m=result.movie;
    assert.ok(m.width*16===m.height*9&&Math.abs(m.seconds-21)<0.2&&m.played>=20.7&&m.frames>20);
    await click(/XHS-A/);
    await see("私信发送你画的卷积图");
    await see("V1 · 已确认交付");
  }else if(action==="cash"){
    await see(/M01/);
    await shot("05-core");
  }else{
    await see(/甲同学/);
    await shot("06-grades");
  }
  assert.deepEqual(bad,[]);
  console.log(JSON.stringify(result));
}catch(e){
  if(page)await shot("failed-"+action).catch(()=>{});
  console.log(JSON.stringify({stage,error:e.name,bad}));
  process.exitCode=1;
}finally{
  if(ctx)await ctx.close();
}
