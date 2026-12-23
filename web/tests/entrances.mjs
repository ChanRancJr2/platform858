import {chromium} from 'playwright'
import {writeFile,mkdir} from 'node:fs/promises'
import {resolve} from 'node:path'
import assert from 'node:assert/strict'

const base=process.env.ACADEMY_URL||'http://127.0.0.1:18580'
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base))throw Error('Only loopback instances are allowed')
const out=resolve('../.local/resume/proof/entrances')
await mkdir(out,{recursive:true})
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
const modules={content:"多渠道内容运营",admissions:"微信 AI 招生顾问",data:"招生与教学数据中心",
    platform:"大模型服务平台",assessment:"智能组卷与分步评阅",tutor:"858 AI 私教"}
const checks=[],bad=[]
const click=(page,label)=>page.getByRole('button',{name:label,exact:true}).click()
const instrument=p=>{
 p.setDefaultTimeout(25000)
 p.on('pageerror',e=>bad.push(e.message.slice(0,140)))
 p.on('response',r=>{if(r.status()>=400&&!r.url().endsWith('/session'))bad.push([new URL(r.url()).pathname,r.status()])})
}
let p
try{
 for(const [id,title] of Object.entries(modules)){
   p=await browser.newPage({viewport:{width:1366,height:880},locale:'zh-CN'})
   instrument(p)
   await p.goto(base+'/#'+id,{waitUntil:"networkidle"})
   await p.getByRole('heading',{name:title,exact:true,level:1}).waitFor()
   await click(p,"使用说明")
   const tips=p.getByRole('dialog').locator('.guide li')
   await tips.first().waitFor()
   const count=await tips.count()
   assert.ok(count>=3)
   await p.keyboard.press('Escape')
   await p.getByRole('dialog').waitFor({state:'hidden'})
   assert.equal(await p.getByRole('alert').count(),0)
   checks.push({id,title,tips:count})
   console.log(id,count)
   if(id!=='tutor')await p.close()
 }
 const workflows=[]
 for(const i of [0,1]){
   await click(p,'体验模拟答卷')
   await click(p,'提交模拟练习')
   await p.locator('.panel').filter({hasText:'学习诊断'}).or(p.locator('.panel').filter({hasText:'教师签分'})).first()
     .waitFor({timeout:170000})
   await p.getByRole('dialog').waitFor({state:'hidden',timeout:175000})
   await p.waitForTimeout(850)
   if(p.url().includes('#assessment')){
      await click(p,'教师签分')
      await p.getByLabel('签分说明').fill('模拟教师已核对本机评阅与原答')
      await click(p,'确认签分')
      await p.locator('.sticky button').filter({hasText:'私教复练'}).first().click()
   }
   await p.locator('.list button.active').filter({hasText:'私教体验 · 模拟练习'}).waitFor()
   assert.equal(await p.locator('.list button').filter({hasText:'私教体验 · 模拟练习'}).count(),1)
   const fragment=new URL(p.url()).hash
   workflows.push(fragment)
   if(!i)await p.screenshot({path:resolve(out,'tutor.png')})
 }
 assert.ok(workflows[0].length>15&&workflows[0]===workflows[1])
 assert.deepEqual(bad,[])
 await writeFile(resolve(out,'report.json'),JSON.stringify({modules:checks,direct_tutor:workflows,errors:bad},null,2)+'\n')
 console.log('Six links, contextual help and direct tutoring verified')
}catch(e){
 if(p&&!p.isClosed())await p.screenshot({path:resolve(out,'failure.png')})
 console.error(e.message.slice(0,750),JSON.stringify(bad).slice(0,280))
 process.exitCode=1
}finally{await browser.close()}
