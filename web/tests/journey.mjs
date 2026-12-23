import { chromium } from 'playwright'
import { mkdir, writeFile, stat, readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'
import { randomUUID, createHash } from 'node:crypto'

const url=process.env.ACADEMY_URL||'http://127.0.0.1:18580'
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('This test only runs on the local deployment')
const output=resolve('../.local/resume/proof/journey')
await mkdir(output,{recursive:true})
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
const p=await browser.newPage({viewport:{width:1520,height:990},locale:'zh-CN',acceptDownloads:true})
p.setDefaultTimeout(19000)
const bad=[],actions=[],jobs=new Map()
const stamp=process.env.ACADEMY_CASE||randomUUID().slice(0,5)
const title="学习计划 · "+stamp
const student="体验学员 "+stamp
const button=(name,root=p)=>root.getByRole('button',{name,exact:true})
const press=(name,root=p)=>button(name,root).click()
const shown=(text,ms=25000)=>p.getByText(text,{exact:false}).first().waitFor({timeout:ms})
const done=async(name,shot=false)=>{
 await p.waitForTimeout(320)
 const error=await p.getByRole("alert").allTextContents()
 if(error.length)throw Error(error.join(','))
 if(shot)await p.screenshot({path:resolve(output,name+'.png')})
 actions.push(name)
 console.log(name)
}
const open=async(slug)=>{
 await p.locator('nav a[href="#'+slug+'"]').click()
 await p.locator('main h1').first().waitFor()
}
p.on('pageerror',e=>bad.push(e.message.slice(0,240)))
p.on('response',async r=>{
 const key=new URL(r.url()).pathname
 if(r.status()>=400 && key!=='/api/session')bad.push([key,r.status()])
 if(/^\/api\/jobs\/[a-f0-9-]+$/.test(key)&&r.ok()){
   try{
     const data=await r.json()
     jobs.set(data.id,{id:data.id,kind:data.kind,state:data.state,steps:data.events.map(e=>e.step)})
   }catch{}
 }
})
const scenario=process.env.ACADEMY_PART||"all"
const downloads=[]
const snapshots=[]
const include=x=>scenario==='all'||scenario.split(',').includes(x)
try{
 console.log('RUN',stamp,scenario)
 await p.goto(url,{waitUntil:"networkidle"})
 await shown("个工作区")
 await done("overview",true)
 if(include("platform")){
   await open('platform')
   await press("检索")
   await shown("回答草稿",185000)
   assert.ok((await p.locator('.search-hit').count())>0)
   for(const s of ["关键词","向量","融合结果","关联路径","重排结果"])await press(s)
   await done("retrieval",true)
   await press("调用与用量")
   await p.locator("table").last().locator("button").first().click()
   await p.getByRole('dialog').waitFor()
   await p.keyboard.press("Escape")
   await press("评测结果")
   await shown("宏平均 F1")
   const metrics=p.locator("tr").filter({hasText:/M\d\d/})
   assert.equal(await metrics.count(),11)
   await press("口径",metrics.filter({hasText:"M08"}))
   await shown("超过 30 秒")
   const evidence=p.waitForEvent("download")
   await p.getByRole('link',{name:"导出逐条记录"}).click()
   const report=await evidence
   assert.equal(report.suggestedFilename(),"M08.jsonl")
   assert.ok((await stat(await report.path())).size>1000)
   await done("metrics",true)
   await p.keyboard.press("Escape")
   await done("platform")
 }
 if(include("data")){
   await open("data")
   await press('导入模拟咨询')
   await shown('已核对。同一批次',240000)
   await done("import")
   await press("资料库")
   await press("添加资料")
   await press("解析示例截图")
   await p.getByLabel("确认文本").evaluate(el=>el.focus())
   await p.waitForFunction(()=>document.querySelector("dialog textarea")?.value.length>10,undefined,{timeout:150000})
   await p.getByLabel("资料名称").fill("反馈节选 "+stamp)
   await press("保存并更新索引")
   await shown("反馈节选 "+stamp,160000)
   await done("ocr-index",true)
 }
 if(include("content")){
   await open('content')
   const existing=p.locator('.list button').filter({hasText:title})
   if(await existing.count()){
     await existing.first().click()
   }else{
     await press('新建内容计划')
     const dialog=p.getByRole("dialog")
     await dialog.locator(".brief-options button").filter({hasText:"采样"}).click()
     await p.getByLabel("内容标题").fill(title)
     await press("开始制作")
   }
   await p.locator('.list button.active').filter({hasText:title}).waitFor()
   await p.locator('.list button.active').filter({hasText:title}).filter({hasText:"5/5 成品"}).waitFor({timeout:290000})
   await p.locator('.preview h2').filter({hasText:title}).waitFor({timeout:25000})
   await done('production',true)
   for(const channel of ['微信公众号','知乎','哔哩哔哩','抖音','小红书']){
     await press(channel)
     await p.locator('.preview h2').filter({hasText:title}).waitFor()
     if(['哔哩哔哩','抖音'].includes(channel)){
       await p.waitForFunction(()=>{const v=document.querySelector('video');return v?.readyState>=1&&v.duration>1},undefined,{timeout:23000})
       const shape=await p.locator('video').evaluate(v=>[v.videoWidth,v.videoHeight,v.duration])
       assert.equal(shape[0]>shape[1],channel==='哔哩哔哩')
       const download=p.waitForEvent("download")
       await p.getByRole("link",{name:"MP4",exact:true}).click()
       const video=await download
       const bytes=(await stat(await video.path())).size
       assert.ok(bytes>10000)
       const sha256=createHash('sha256').update(await readFile(await video.path())).digest('hex')
       downloads.push({channel,shape,bytes,sha256})
       console.log(channel,shape)
     }
   }
   await press("图卡 2")
   await press("改单张")
   await p.getByLabel('图卡文字').fill('读清题目给出的单位，先记录已知量，再逐步核对推导。')
   await press("另存新版本")
   await shown("读清题目给出的单位",120000)
   await press("审核发布")
   await press("确认模拟发布")
   await shown("转入咨询")
   await done("publish",true)
   await press("转入咨询")
   await p.getByRole("dialog").waitFor()
   assert.match(await p.locator('dialog option:checked').textContent(),new RegExp(stamp))
 }
 if(include("sales")){
   if(!include("content")){await open("admissions");await press("新建咨询")}
   await p.getByLabel("模拟学员昵称").fill(student)
   await press("进入咨询")
   await p.locator('.chat h2').filter({hasText:student}).waitFor()
   await press("示例语音")
   await p.locator(".bot").first().waitFor({timeout:185000})
   await shown("1,200")
   await p.locator('.bubble .attachment').first().click()
   await p.getByRole("dialog").waitFor()
   await p.keyboard.press("Escape")
   for(const [n,choice] of ["试听后追问","班型对比","确认报名"].entries()){
     await press(choice)
     if(n===0)await p.getByLabel("次日发送").check()
     await press("发送")
     await p.locator(".bot").nth(n+1).waitFor({timeout:65000})
   }
   await press("确认模拟报名")
   await press("模拟核款")
   await press("确认登记")
   await press("退款")
   await p.getByLabel("金额（元）").fill("100")
   await press("确认登记")
   await shown("实收 ¥880")
   await done("sales",true)
   await press("查看对账")
   const tr=p.locator('tr').filter({hasText:student}).filter({hasText:"确认入班"})
   await press("确认入班",tr)
   await p.locator("tr").filter({hasText:student}).filter({hasText:'已核对'}).waitFor()
   await done("reconciliation",true)
   if(include("content")){
     const traffic=p.locator('tr').filter({hasText:title}).filter({hasText:"1.25"})
     await traffic.first().waitFor()
     await press('模拟观察满 14 天')
     await shown("模拟截止日已延后")
     await p.locator('tr').filter({hasText:"小红书"}).filter({hasText:"%"}).first().waitFor()
     await traffic.first().scrollIntoViewIfNeeded()
     await done("attribution",true)
   }
 }
 if(include("learning")){
   await open("assessment")
   await press("智能组卷")
   await p.getByLabel("任务名称").fill(title)
   await p.getByLabel("评阅方式").selectOption('exam')
   const choices=p.locator("dialog input[type=checkbox]")
   await choices.first().uncheck()
   const learner=include("sales")?student:"S04"
   const selected=p.getByRole("checkbox",{name:learner,exact:true})
   await selected.waitFor()
   for(let i=3;i<await choices.count();i++){
     const box=choices.nth(i)
     if((await box.locator('..').innerText()).trim()!==learner)await box.uncheck()
   }
   assert.ok(await selected.isChecked())
   await press("求解并分配")
   await p.locator('.panel-head h2').filter({hasText:title}).waitFor()
   await press('填入模拟作答')
   await press('提交评阅')
   await shown('教师签分')
   await shown("模型初评 + 程序复核")
   await done("review",true)
   await press('教师签分')
   await p.getByLabel("签分说明").fill("已核对原答和评分点")
   await press("确认签分")
   await p.locator('.sticky button').filter({hasText:'私教复练'}).first().click()
   await press("开始诊断与复练")
   await shown("换题复练",150000)
   await shown("按错因选择讲义和复习步骤",150000)
   await p.getByText("查看检索依据",{exact:true}).click()
   await shown("已找到讲义和录播")
   await shown("沿母题和课次补查")
   const lesson=p.locator(".study-links details").filter({has:p.locator('video')}).first()
   await lesson.locator("summary").click()
   const playback=lesson.locator('video')
   await playback.evaluate(el=>{el.muted=true;el.load()})
   await p.waitForFunction(()=>Array.from(document.querySelectorAll('.study-links video')).some(v=>v.duration>=20),undefined,{timeout:32000})
   await playback.evaluate(async el=>{el.currentTime=3; await el.play()})
   await p.waitForFunction(()=>[...document.querySelectorAll('.study-links video')].some(v=>v.readyState>=2&&v.currentTime>3.3&&v.videoWidth>0),undefined,{timeout:18000})
   await playback.evaluate(el=>{el.pause();el.scrollIntoView({block:'center'})})
   await done("evidence-path",true)
   await lesson.locator("summary").click()
   await p.getByText("查看检索依据",{exact:true}).click()
   await p.getByLabel("当前作答").fill("已记录已知条件")
   await press("存草稿")
   await shown("草稿已保存")
   await p.reload({waitUntil:'networkidle'})
   await p.getByLabel("当前作答").waitFor()
   assert.equal(await p.getByLabel("当前作答").inputValue(),"已记录已知条件")
   await press("查看提示")
   await shown("第 1 层提示")
   await done("hints",true)
   for(const s of ['换题复练','独立复测']){
     const area=p.locator("section.panel").filter({has:p.getByRole("heading",{name:s,exact:true})})
     const text=await area.locator(".question").innerText()
     const hz=/最高频率为 (\d+) kHz/.exec(text)
     assert.ok(hz,"expected previously seeded numerical item")
     await p.getByLabel("当前作答").fill(String(2*Number(hz[1]))+' kHz')
     await press("提交作答")
     await shown(s==='换题复练'?"由组卷系统另选":"已完成独立复测")
   }
   await done("retest",true)
   await open("data")
   await press("学情与题库")
   await press("生成当前快照")
   await shown("提示后订正")
   await done("snapshot",true)
   const familyRow=p.locator("tr").filter({hasText:"理想采样"}).filter({hasText:"推导题"})
   await press("核对相似题",familyRow)
   await shown("模拟跨届编号")
   await shown("讲义第 36 页")
   await done("families",true)
   await p.keyboard.press('Escape')
   for(const route of ['assessment','tutor']){
     await open(route)
     await p.locator('details.learning-summary').waitFor()
     const snap=await p.locator('details.learning-summary summary').innerText()
     assert.match(snap,/快照 [a-f0-9]{12}/)
     snapshots.push(snap.slice(-12))
   }
   assert.equal(snapshots[0],snapshots[1])
   await done("shared-learning")
 }
 if(scenario==="all"){
   await open("platform")
   await press("工具回执")
   const tools=p.locator('tr').filter({hasText:"查当前班型"})
   await tools.first().locator("button").first().click()
   await shown("返回 3 条")
   await shown("基础班")
   await done("tool-receipt",true)
   await p.keyboard.press("Escape")
 }
 assert.deepEqual(bad,[])
} catch(e){
 await p.screenshot({path:resolve(output,'failure.png')})
 console.error('FAILED',e.message.slice(0,900),JSON.stringify(bad).slice(0,380))
 process.exitCode=1
} finally {
 await writeFile(resolve(output,'evidence-'+scenario+'.json'), JSON.stringify({stamp,actions,bad,downloads,snapshots,jobs:[...jobs.values()]},null,2))
 await browser.close()
}
