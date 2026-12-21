import assert from "node:assert/strict";
import {join} from "node:path";
import {chromium} from "playwright";

const env=process.env;
const origin=env.LAB_ORIGIN;
const channel=env.LAB_CHANNEL;
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(["chrome","msedge"].includes(channel));
export const ready=page=>page.locator("main[aria-busy=false]").waitFor();
export const button=(page,name)=>page.getByRole("button",{name,exact:typeof name==="string"});
export async function click(page,name){
  await button(page,name).click();
  await ready(page);
}
export const see=(page,text)=>page.getByText(text,{exact:typeof text==="string"}).first().waitFor();
export async function capture(page,label,widths=[1366]){
  for(const width of widths){
    await page.setViewportSize({width,height:900});
    const result=await page.evaluate(async()=>{
      await document.fonts.ready;
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
      return document.documentElement.scrollWidth-innerWidth;
    });
    assert.ok(result<=0,label+" overflow by "+result+" on "+width);
    if(env.LAB_SHOTS&&(width===1366||width===320)){
      await page.screenshot({path:join(env.LAB_SHOTS,channel+"-"+label+"-"+width+".png"),fullPage:true});
    }
  }
}
export async function scenario(run){
  const browser=await chromium.launch({channel});
  const issues=[];
  const timings=[];
  async function open(role,pathname="/workflow-lab"){
    const ctx=await browser.newContext({viewport:{width:1366,height:900}});
    await ctx.addCookies([{name:"__Host-platform858",value:env["LAB_"+role.toUpperCase()],
      url:"https://127.0.0.1/",httpOnly:true,secure:true,sameSite:"Lax"}]);
    const p=await ctx.newPage();
    p.setDefaultTimeout(9000);
    p.on("pageerror",e=>issues.push(e.name));
    p.on("console",m=>{if(["error","warning"].includes(m.type()))issues.push(m.type())});
    p.on("request",r=>{if(new URL(r.url()).origin!==origin)issues.push("non-loopback")});
    p.on("response",r=>{if(r.status()>=400)issues.push(r.status())});
    const t=performance.now();
    await p.goto(origin+pathname);
    await ready(p);
    timings.push(Math.round(performance.now()-t));
    assert.equal(await p.locator("h1").count(),1);
    return p;
  }
  try{
    await run(open,channel);
    assert.deepEqual(issues,[]);
    console.log("verified",channel,"initial navigation to ready (ms)",timings.join(","));
  }finally{await browser.close()}
}
