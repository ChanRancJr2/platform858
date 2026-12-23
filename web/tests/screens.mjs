import { chromium } from 'playwright'
import { mkdir, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const output=resolve('../.local/resume/proof/web')
await mkdir(output,{recursive:true})
const origin=process.env.ACADEMY_URL||'http://127.0.0.1:18580'
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin))throw Error('This test only runs on the local deployment')
const url=origin+'/'
const screens={home:'工作台总览',content:'多渠道内容运营',admissions:'微信 AI 招生顾问',data:'招生与教学数据中心',platform:'大模型服务平台',assessment:'智能组卷与分步评阅',tutor:'858 AI 私教'}
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
const failures=[],evidence=[]
try{
 const context=await browser.newContext({viewport:{width:1440,height:930},locale:'zh-CN'})
 const page=await context.newPage()
 page.on('pageerror',err=>failures.push('page '+err.message))
 page.on('response',r=>{if(r.status()>=400 && !r.url().endsWith('/session'))failures.push(r.status()+' '+r.url().slice(0,120))})
 page.on('console',m=>{if(m.type()==='error'&&!m.text().includes('401'))failures.push('console '+m.text().slice(0,120))})
 await page.goto(url)
 await page.getByRole('heading',{level:1,name:'工作台总览'}).waitFor({timeout:18000})
 for(const [key,title] of Object.entries(screens)){
   await page.goto(url+'#'+key)
   await page.getByRole('heading',{name:title,level:1,exact:true}).waitFor({timeout:10000})
   await page.waitForTimeout(470)
   for(const width of [1440,1024,768,390,320]){
     await page.setViewportSize({width,height:width>700?930:845})
     await page.waitForTimeout(140)
     const state=await page.evaluate(()=>({
       width:document.documentElement.scrollWidth,viewport:innerWidth,
       missing:Array.from(document.images).filter(n=>!n.complete||!n.naturalWidth).map(n=>n.alt),
       heading:document.querySelector("h1").textContent,buttons:document.querySelectorAll("button").length,
       alert:document.querySelector('[role="alert"]')?.textContent
     }))
     evidence.push({key,...state})
     if(state.width>width+1||state.missing.length||state.alert)failures.push([key,width,state])
     if([1440,390].includes(width))await page.screenshot({path:resolve(output,key+'-'+width+'.png')})
   }
   await page.setViewportSize({width:1440,height:930})
   console.log(key,title,failures.length)
 }
 await writeFile(resolve(output,'screen-check.json'),JSON.stringify({evidence,failures},null,2))
 console.log(JSON.stringify(failures).slice(0,1800))
 assert.equal(failures.length,0)
}finally{await browser.close()}
