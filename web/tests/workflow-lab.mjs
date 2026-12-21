import assert from "node:assert/strict";
import {join} from "node:path";
import {chromium} from "playwright";

const env=process.env, origin=env.LAB_ORIGIN, channel=env.LAB_CHANNEL;
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(["chrome","msedge"].includes(channel));
const url=origin+"/workflow-lab";
const browser=await chromium.launch({channel});
const errors=[];
const ready=p=>p.locator("main[aria-busy=false]").waitFor();
const see=(p,text)=>p.getByText(text,{exact:true}).first().waitFor();
const button=(p,text)=>p.getByRole("button",{name:text,exact:true});
async function click(p,text){
  await button(p,text).click();
  await ready(p);
}
async function open(role){
  const ctx=await browser.newContext({viewport:{width:1366,height:880}});
  await ctx.addCookies([{name:"__Host-platform858",value:env["LAB_"+role],
    url:"https://127.0.0.1/",httpOnly:true,secure:true,sameSite:"Lax"}]);
  const p=await ctx.newPage();
  p.setDefaultTimeout(9000);
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.type()==="error"&&!/ERR_FAILED|401/.test(m.text()))errors.push(m.text())});
  await p.goto(url);
  await ready(p);
  assert.equal(p.url(),url);
  assert.equal(await p.title(),"营销工作台 · 858");
  assert.equal(await p.locator("h1").innerText(),"营销工作台");
  assert.equal(await p.locator("vite-error-overlay").count(),0);
  return p;
}
async function shot(p,id){
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(env.LAB_SHOTS)await p.screenshot({path:join(env.LAB_SHOTS,channel+"-"+id+".png"),fullPage:true});
}
async function play(p,seconds,wide=false){
  if(!env.LAB_SHOTS){
    await see(p,"合成元数据演练，未装载视频文件。");
    return;
  }
  const video=p.locator("video");
  await video.evaluate(async v=>{v.muted=true;await v.play()});
  await p.waitForFunction(()=>document.querySelector("video")?.currentTime>0.25);
  const info=await video.evaluate(v=>{v.pause();return [v.videoWidth,v.videoHeight,v.duration]});
  assert.ok(info[0]*(wide?9:16)===info[1]*(wide?16:9) && Math.abs(info[2]-seconds)<0.2);
}
async function review(p,decision,where,reason){
  await p.getByLabel("位置").fill(where);
  await p.getByLabel("依据").fill(reason);
  await click(p,decision);
}
async function batch(){
  const reviewer=await open("REVIEWER");
  const editor=await open("EDITOR");
  const count=async(a,b)=>{
    await see(reviewer,"已签认 "+a+" / 10");
    await see(reviewer,"已确认交付 "+b+" / 10");
  };
  const choose=(page,label)=>page.getByRole("button",{name:new RegExp(label)}).click();
  await count(9,8);
  assert.equal(await reviewer.locator("nav button[aria-pressed]").count(),10);
  for(const label of ["XHS-A","XHS-B","WX-A","WX-B","ZH-A","ZH-B"]){
    await choose(reviewer,label);
    assert.ok(await reviewer.locator("figure svg").count()>=2);
  }
  await choose(reviewer,"DY-A");
  await play(reviewer,19);
  await choose(reviewer,"BL-A");
  await play(reviewer,29,true);
  await click(reviewer,"只看未交付");
  assert.equal(await reviewer.locator("nav button[aria-pressed]").count(),2);
  await choose(editor,"DY-B");
  await editor.getByLabel("授权取材").selectOption("DY-B");
  await click(editor,"保存新版");
  await click(editor,"提交审核");
  await click(reviewer,"刷新进度");
  await choose(reviewer,"DY-B");
  await play(reviewer,21);
  await review(reviewer,"签认此版","开场","等宽已补");
  await count(10,8);
  await click(reviewer,"发起模拟交付");
  await count(10,8);
  await click(reviewer,"查证原回执");
  await count(10,9);
  await choose(reviewer,"BL-B");
  await play(reviewer,37,true);
  for(const result of ["待查证","回执不匹配","已确认交付"]){
    await click(reviewer,"查证原回执");
    await see(reviewer,"操作已记录 · "+result);
    if(result!=="已确认交付"){
      await count(10,9);
      assert.equal(await button(reviewer,"发起模拟交付").count(),0);
    }
    if(result==="回执不匹配")await shot(reviewer,"mismatch");
  }
  await count(10,10);
  await see(reviewer,"暂无未交付作品。");
  await click(reviewer,"显示全部");
  await choose(reviewer,"BL-B");
  await play(reviewer,37,true);
  await shot(reviewer,"batch");
  await reviewer.reload();
  await count(10,10);
  assert.deepEqual(errors,[]);
  console.log(channel,"MKT-DEL-01 9/8 -> 10/8 -> 10/9 -> 10/10, no resend");
}
try{
  if(env.LAB_BATCH==="1")await batch();
  else{
  const editor=await open("EDITOR");
  await editor.getByLabel("目标受众").focus();
  await editor.keyboard.press("Tab");
  assert.equal(await editor.evaluate(()=>document.activeElement.name),"stage");
  await click(editor,"建立简报");
  await editor.getByLabel("行动引导").fill("私信发送你画的卷积图");
  await click(editor,"保存草稿");
  await click(editor,"提交审核");
  const reviewer=await open("REVIEWER");
  await see(reviewer,"私信发送你画的卷积图");
  assert.equal(await reviewer.locator("figure svg").count(),4);
  await shot(reviewer,"article");
  await review(reviewer,"签认此版","第 1 至 4 页","已检查等宽与不等宽两种情形");
  await click(reviewer,"发起模拟交付");
  await click(reviewer,"查证原回执");
  await see(reviewer,"V1 · 已确认交付");
  await editor.getByRole("button",{name:/DY-B/}).click();
  await click(editor,"建立简报");
  await click(editor,"保存草稿");
  await click(editor,"提交审核");
  await click(reviewer,"刷新进度");
  await reviewer.getByRole("button",{name:/DY-B/}).click();
  await play(reviewer,9);
  assert.ok(await button(reviewer,"签认此版").isDisabled());
  await shot(reviewer,"return");
  await review(reviewer,"退回修改","00:00","缺失等宽条件，补入开场");
  await click(editor,"刷新进度");
  await see(editor,"V1 · 已退修");
  const title=await editor.getByLabel("标题").inputValue();
  await editor.getByLabel("授权取材").selectOption("DY-B");
  await click(editor,"保存新版");
  await see(editor,"V2 · 草稿");
  assert.equal(await editor.getByLabel("标题").inputValue(),title);
  await click(editor,"提交审核");
  await click(reviewer,"刷新进度");
  await play(reviewer,21);
  await reviewer.getByText("查对字幕与时间轴").click();
  await reviewer.getByText(/00:00:04.840/).waitFor();
  await shot(reviewer,"corrected");
  await review(reviewer,"签认此版","00:00","已恢复等宽前提");
  let sends=0;
  await reviewer.route("**/works/*/deliveries",async route=>{
    sends++;
    const response=await route.fetch();
    assert.equal(response.status(),202);
    await route.abort("failed");
  });
  await click(reviewer,"发起模拟交付");
  await see(reviewer,"响应中断，请查原操作。");
  assert.ok(await reviewer.evaluate(()=>sessionStorage.length===1));
  await reviewer.reload();
  await ready(reviewer);
  await see(reviewer,"已找回原操作 · 待查证");
  await reviewer.getByRole("button",{name:/DY-B/}).click();
  assert.equal(await button(reviewer,"发起模拟交付").count(),0);
  await reviewer.setViewportSize({width:390,height:844});
  await play(reviewer,21);
  await shot(reviewer,"mobile");
  await click(reviewer,"查证原回执");
  await see(reviewer,"V2 · 已确认交付");
  assert.equal(sends,1);
  await reviewer.getByText(/^流转记录 ·/).click();
  await reviewer.getByText(/缺失等宽条件，补入开场/).waitFor();
  await editor.context().close();
  await reviewer.context().close();
  const sales=await open("ADMISSIONS");
  await click(sales,"登记人工咨询");
  await click(sales,"确认报名");
  await click(sales,"确认归因至 XHS-A");
  const cashier=await open("CASHIER");
  for(const amount of [500,1980]){
    await button(cashier,"登记凭据").first().click();
    await ready(cashier);
    await click(cashier,"核实收款");
    await see(cashier,"已核净额 ¥"+amount+".00　·　缴费人数 1");
  }
  await button(cashier,"复核原凭据").last().click();
  await ready(cashier);
  await see(cashier,"操作已记录 · 原凭据已核款");
  await shot(cashier,"cashier");
  await click(sales,"刷新进度");
  await see(sales,"已核净额 ¥1980.00　·　缴费人数 1");
  assert.equal(await sales.getByText("P01",{exact:false}).count(),0);
  await sales.context().clearCookies();
  await click(sales,"刷新进度");
  await see(sales,"当前账号无法查看工作台");
  assert.equal(await sales.locator("fieldset").count(),0);
  assert.deepEqual(errors,[]);
  console.log(channel,"workflow, sessions, lost 202, one delivery, lookup, M01 verified",env.LAB_SHOTS?"mp4":"metadata");
  }
}finally{await browser.close()}
