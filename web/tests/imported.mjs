// Reuse an existing synthetic handout. No new course text, accounts or cloud requests.
import {chromium} from 'playwright'
import assert from 'node:assert/strict'
import {randomUUID, createHash} from 'node:crypto'
import {resolve} from 'node:path'
import {mkdir, writeFile} from 'node:fs/promises'

const url=process.env.ACADEMY_URL||'http://127.0.0.1:18580'
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/)
const output=resolve('../.local/resume/proof')
await mkdir(output,{recursive:true})
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
const p=await browser.newPage({viewport:{width:1520,height:990},locale:'zh-CN'})
p.setDefaultTimeout(22000)
const errors=[]
p.on('pageerror',e=>errors.push(e.message))
p.on('response',r=>{if(r.status()>=400&&!r.url().endsWith('/api/session'))errors.push(r.status())})
const press=(name,root=p)=>root.getByRole('button',{name,exact:true}).click()
const get=async path=>{
 const response=await p.request.get(url+'/api/'+path,{headers:{'X-858':'desktop'}})
 assert.ok(response.ok(),path+' '+response.status())
 return response.json()
}
const stamp=randomUUID().slice(0,7)
const name='复习讲义 · '+stamp
const dialog=p.getByRole('dialog')
const save=async()=>{
 const request=p.waitForResponse(r=>r.url().endsWith('/api/data/materials')&&r.request().method()==='POST')
 await press('保存并更新索引')
 const data=await (await request).json()
 await dialog.waitFor({state:'hidden',timeout:180000})
 console.log('indexed',data.revision)
 return data
}
try{
 await p.goto(url+'/#data',{waitUntil:'networkidle'})
 await press('资料库')
 const course=(await get('hub/data')).sources.find(s=>s.code==='sample-note')
 const original=await get('materials/'+course.id)
 await press('添加资料')
 await dialog.getByLabel('资料名称').fill(name)
 await dialog.getByLabel('主题').selectOption({value:course.topic})
 await dialog.getByLabel('类别').selectOption({value:'note'})
 await dialog.getByLabel('资料位置').fill(original.location)
 await dialog.getByLabel('确认文本').fill(original.body)
 const first=await save()
 assert.equal(first.revision,1)
 const line=p.getByRole('row').filter({hasText:name})
 await press('修订',line)
 const location='复习版 · '+original.location
 await dialog.getByLabel('资料位置').fill(location)
 const second=await save()
 assert.equal(second.revision,2)
 assert.notEqual(first.id,second.id)
 await line.getByText('V2',{exact:true}).waitFor()
 await p.locator('nav a[href="#content"]').click()
 await press('新建内容计划')
 await dialog.locator(".brief-options button").filter({hasText:"采样"}).click()
 const control=dialog.getByLabel('制作讲义')
 assert.equal(await control.locator('option').filter({hasText:name}).count(),1)
 await control.selectOption({value:second.id})
 assert.equal(await dialog.getByLabel('视频来源').inputValue(),'slides')
 assert.equal(await dialog.getByLabel('内容标题').inputValue(),name)
 await dialog.screenshot({path:resolve(output,'choose-handout.png')})
 await press('开始制作')
 await p.locator('.list button.active').filter({hasText:name}).filter({hasText:'5/5 成品'}).waitFor({timeout:300000})
 const hub=await get('hub/content')
 assert.ok(!hub.handouts.some(x=>x.id===first.id))
 const project=hub.projects.find(x=>x.headline===name)
 assert.equal(project.evidence.source.id,second.id)
 const works=[]
 for(const w of project.works){
   const d=await get('content/works/'+w.id)
   assert.deepEqual(d.sources,[second.id])
   assert.equal(d.evidence[0].location,location)
   assert.ok(d.storyboard.every(s=>s.source===location))
   assert.equal(d.storyboard.length,3)
   const files=[]
   for(const [i,file] of d.files.entries()){
     const download=await p.request.get(url+'/api/content/works/'+d.id+'/media/'+d.revision+'/'+i)
     assert.ok(download.ok())
     const bytes=await download.body()
     assert.equal(file.bytes,bytes.length)
     assert.equal(file.sha256,createHash('sha256').update(bytes).digest('hex'))
     if(file.kind==='video')assert.equal(file.origin,'slides+tts')
     if(file.kind==='captions')assert.ok(bytes.toString().includes('-->'))
     if(file.kind==='copy'&&w.channel==='wechat')assert.ok(bytes.toString().includes(original.body.split('。')[0]))
     files.push(file)
   }
   works.push({channel:w.channel,revision:w.revision,source:d.sources[0],files})
   console.log(w.channel,files.length)
 }
 assert.equal(works.length,5)
 assert.equal(works.flatMap(w=>w.files).filter(f=>f.kind==='video').length,2)
 assert.deepEqual(errors,[])
 await writeFile(resolve(output,'handout.json'),JSON.stringify({
   case:stamp,source:'existing synthetic note',first,second,project:project.id,works,errors
 },null,2)+'\n')
 console.log('PASS',stamp)
}finally{await browser.close()}
