import assert from "node:assert/strict";
import {join} from "node:path";
import {chromium} from "playwright";

const env=process.env, origin=env.LAB_ORIGIN;
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
const mode=env.LAB_HOME_MODE;
assert.ok(["normal","partial","empty"].includes(mode));
const browser=await chromium.launch({channel:"msedge"});
try{
  const ctx=await browser.newContext({viewport:{width:1366,height:850}});
  await ctx.addCookies([{name:"__Host-platform858",value:env.LAB_EDITOR,
    url:"https://127.0.0.1/",httpOnly:true,secure:true,sameSite:"Lax"}]);
  const page=await ctx.newPage();
  page.setDefaultTimeout(9500);
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("console",m=>{if(m.type()==="error"&&!/401/.test(m.text()))errors.push(m.text())});
  const ready=()=>page.locator("main[aria-busy=false]").waitFor();
  const see=s=>page.getByText(s,{exact:true}).waitFor();
  async function shot(id){
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(env.LAB_SHOTS)await page.screenshot({path:join(env.LAB_SHOTS,"home-"+id+".png"),fullPage:true});
  }
  await page.goto(origin+"/workbench-lab");
  await ready();
  assert.equal(await page.title(),"统一工作台 · 858");
  assert.equal(await page.locator("h1").innerText(),"统一工作台");
  assert.equal(await page.locator("vite-error-overlay").count(),0);
  if(mode==="normal"){
    await see("我的待办 · 2");
    await see("消息 · 1");
    await see("已签认 9 / 10");
    await see("已确认交付 8 / 10");
    assert.equal(await page.locator("article").count(),2);
    await shot("normal");
    await page.getByRole("button",{name:"只看异常 · 1"}).click();
    assert.equal(await page.locator("article").count(),1);
    await page.getByText("查看原任务").click();
    await see("V-02 · 讲师转写");
    await see("转写明确失败");
    const url=page.url();
    await page.getByText("返回统一工作台").click();
    await ready();
    await page.setViewportSize({width:390,height:844});
    await shot("mobile");
    await ctx.clearCookies();
    await page.getByRole("button",{name:"刷新待办"}).click();
    await see("当前账号无权查看，请核对登录与分派。");
    assert.equal(await page.locator("article,aside,a").count(),0);
    await shot("denied");
    await page.goto(url);
    await see("当前账号无权查看，请核对登录与分派。");
    assert.equal(await page.locator("article,aside,a").count(),0);
  }else if(mode==="partial"){
    await see("已获取 1 项，素材任务暂不可用");
    assert.equal(await page.getByText("暂无待办").count(),0);
    await shot("partial");
    await page.getByRole("button",{name:"重新查询"}).click();
    await ready();
    await page.getByText("修订稿件").click();
    await see("V1 · 已退修");
    await see("DY-B · 抖音视频");
  }else{
    await see("暂无待办");
    assert.equal(await page.locator("article").count(),0);
    await shot("empty");
    await page.goto(origin+"/workbench-lab?task="+env.LAB_TASK);
    await see("转写已完成");
    await see("版本 5");
  }
  assert.deepEqual(errors,[]);
  console.log("UI-HOME-01 msedge",mode);
}finally{await browser.close()}
