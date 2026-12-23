// Package only the 16 screenshots whose hashes were verified against a synthetic journey.
import {mkdir,readFile,writeFile} from 'node:fs/promises'
import {resolve} from 'node:path'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {createHash} from 'node:crypto'
import assert from 'node:assert/strict'
import {chromium} from 'playwright'

const proof=fileURLToPath(new URL('../../.local/resume/proof/',import.meta.url))
const journey=resolve(proof,'journey')
const read=async path=>JSON.parse(await readFile(path,'utf8'))
const record=await read(resolve(journey,'evidence-all.json'))
assert.match(record.stamp,/^[A-Za-z0-9_-]{1,20}$/)
const verified=await read(resolve(proof,'verified-'+record.stamp+'.json'))
assert.ok(verified.synthetic && verified.cloud_calls===0 && verified.scenario===record.stamp)
assert.deepEqual(verified.browser_steps,record.actions)
assert.equal(verified.models.jobs.length,13)
assert.equal(verified.models.calls.length,15)
const stages=[
 ['overview','总览','六个工作区','从左侧进入四个应用和两个共享平台。首页把招生与教学分为两条演示路线。'],
 ['retrieval','04','追溯答案来源','同一个问题分别展示关键词、向量、融合、重排与证据关联。打开引用可核对页码或录播位置。'],
 ['metrics','04','复核小样本结果','打开指标口径，导出逐条记录。人工动作、考生表现与账务来自模拟数据。'],
 ['ocr-index','03','把截图转为资料','在资料库核对本机 OCR 识别的文字，保存版本并更新检索索引。'],
 ['production','01','生成五个渠道的成品','一次计划生成公众号、知乎、小红书图文和两个视频版本。实测下载了 1280×720 横版和 720×1280 竖版。'],
 ['publish','01','改一张图再发布','只修改小红书第 2 张图。确认模拟发布第 2 版后，已发布作品会成为新咨询的来源。'],
 ['sales','02','从语音接待到报名','示例音频在本机转写。模拟学员次日继续询问班型，核款 980 元后退回 100 元，实收 880 元。'],
 ['reconciliation','03','按报名记录核班','将已核款的模拟学员加入对应班级。核准后的名单会出现在组卷页面。'],
 ['attribution','03','回看作品带来的咨询','核对作品版本、浏览和咨询记录。咨询观察窗为 7 天，缴费转化观察窗为 14 天。'],
 ['review','05','逐点评阅并签分','从刚才的名单选择同一位学员，检查模型建议、程序复核和原始作答，正式测验由教师签分。'],
 ['evidence-path','06','用讲义和录播定位首错','诊断先找到讲义，再沿母题与课次补查录播。实测在浏览器定位到 3 秒处并播放。'],
 ['hints','06','保留草稿和提示记录','保存草稿，刷新页面后继续作答。系统单独记录使用提示后的订正。'],
 ['retest','06','换题独立复测','由组卷系统另选一道未做过的题完成独立复测，首答和提示后订正分开统计。'],
 ['snapshot','03','核对同一版学情','按任务、人和轮次汇总。组卷与私教读取同一快照，核对分子、分母和截止时点。'],
 ['families','03','对照跨届母题','通过指纹、相似度和参数复核，核对同一母题的不同编号、讲义位置和讲解片段。'],
 ['tool-receipt','04','查回执，核对工具结果','按调用编号打开当时的查价结果。后台已逐项核对 13 个任务与 15 次本机模型调用。']
]
assert.deepEqual(stages.map(x=>x[0]),record.actions.filter(k=>verified.screenshots[k]))
for(const stage of stages){
 const data=await readFile(resolve(journey,stage[0]+'.png'))
 assert.equal(createHash('sha256').update(data).digest('hex'),verified.screenshots[stage[0]])
 stage.push('data:image/png;base64,'+data.toString('base64'))
}
assert.equal(stages.length,16)
const template=await readFile(new URL('replay.html',import.meta.url),'utf8')
const exported=template.replace('/*frames*/',()=>JSON.stringify(stages).replaceAll('<','\\u003c'))
await mkdir(proof,{recursive:true})
const target=resolve(proof,'858-replay.html')
await writeFile(target,exported)
console.log('Verified and embedded',stages.length,'frames of',verified.scenario,'in .local/resume/proof/858-replay.html')
if(process.argv.includes('--check')){
 const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
 const errors=[]
 try{
   const p=await browser.newPage({viewport:{width:1440,height:900},locale:'zh-CN',offline:true})
   p.on('pageerror',e=>errors.push(e.message))
   p.on('request',r=>{if(/^https?:/.test(r.url()))errors.push('unexpected network request')})
   await p.goto(pathToFileURL(target).href)
   for(let i=0;i<16;i++){
     await p.locator('nav button').nth(i).click()
     assert.equal(await p.locator('h1').textContent(),stages[i][2])
     const dims=await p.locator('#shot').evaluate(async img=>{await img.decode();return [img.naturalWidth,img.naturalHeight]})
     assert.deepEqual(dims,[1520,990])
   }
   assert.ok(await p.locator('#next').isDisabled())
   await p.keyboard.press('ArrowLeft')
   assert.equal(await p.locator('h1').textContent(),stages[14][2])
   await p.locator('#enlarge').click()
   assert.ok(await p.locator('dialog').isVisible())
   await p.keyboard.press('Escape')
   await p.locator('nav button').nth(0).click()
   for(const width of [1440,1100,768,390,320]){
      await p.setViewportSize({width,height:width>768?900:820})
      assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
      if(width===1440||width===390)await p.screenshot({path:resolve(proof,'replay-'+width+'.png'),animations:'disabled'})
   }
   assert.deepEqual(errors,[])
   const report={scenario:verified.scenario,offline:true,frames:verified.screenshots,errors,
      widths:[1440,1100,768,390,320],zoom:true,keyboard:true,
      html_sha256:createHash('sha256').update(await readFile(target)).digest('hex')}
   await writeFile(resolve(proof,'replay-check.json'),JSON.stringify(report,null,2)+'\n')
   console.log('PASS offline playback, 16 frames, zoom, arrow keys and five widths')
 }finally{await browser.close()}
}
