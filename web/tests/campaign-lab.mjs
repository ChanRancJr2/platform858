import assert from "node:assert/strict";
import {chromium} from "playwright";

const origin=process.env.LAB_ORIGIN;
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
for(const channel of ["msedge","chrome"]){
  const browser=await chromium.launch({channel});
  try{
    const ctx=await browser.newContext({viewport:{width:1366,height:850}});
    await ctx.addCookies([{name:"__Host-platform858",value:process.env.LAB_SESSION,
      url:"https://127.0.0.1/",httpOnly:true,secure:true,sameSite:"Lax"}]);
    const page=await ctx.newPage();
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.setDefaultTimeout(6000);
    await page.goto(origin+"/campaign-lab");
    const see=s=>page.getByText(s,{exact:true}).waitFor();
    await see("9 / 10");
    await see("8 / 10");
    assert.equal(await page.locator("li").count(),10);
    await page.getByText("只看待处理").click();
    assert.equal(await page.locator("li").count(),2);
    assert.match(await page.locator("li").filter({hasText:"BL-B"}).innerText(),/查原回执/);
    assert.match(await page.locator("li").filter({hasText:"DY-B"}).innerText(),/退修/);
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.getByText("显示全部").click();
    await page.reload();
    await see("9 / 10");
    await ctx.clearCookies();
    await page.getByText("刷新进度").click();
    await see("当前账号无法查看这个批次");
    assert.equal(await page.locator("li").count(),0);
    assert.deepEqual(errors,[]);
    console.log(channel,"campaign 9/8, filter, reload, lost session passed");
  }finally{await browser.close()}
}
