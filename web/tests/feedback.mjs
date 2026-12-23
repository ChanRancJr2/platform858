/** Trace one synthetic repeat enquiry from a delivered item to the originating thread. */
import {chromium} from 'playwright'
import {randomUUID} from 'node:crypto'
import assert from 'node:assert/strict'
import {mkdir,writeFile} from 'node:fs/promises'
import {resolve} from 'node:path'

const url=process.env.ACADEMY_URL||'http://127.0.0.1:18580'
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/)
const root=resolve('../.local/resume/proof')
await mkdir(root,{recursive:true})
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
const p=await browser.newPage({viewport:{width:1480,height:1000},locale:'zh-CN'})
const press=(name,where=p)=>where.getByRole('button',{name,exact:true}).click()
const stamp=randomUUID().slice(0,7)
const student='咨询回访 '+stamp
const errors=[]
const get=async path=>{
 const r=await p.request.get(url+'/api/hub/'+path,{headers:{'X-858':'desktop'}})
 assert.ok(r.ok())
 return r.json()
}
p.on('pageerror',e=>errors.push(e.message))
p.on('response',r=>{if(r.status()>=400&&!r.url().endsWith('/session'))errors.push(r.status())})
try{
 await p.goto(url+'/#admissions',{waitUntil:'networkidle'})
 await press("新建咨询")
 await p.getByLabel("模拟学员昵称").fill(student)
 await press("进入咨询")
 await p.locator('.chat h2').filter({hasText:student}).waitFor()
 const thread=new URL(p.url()).hash.split('/')[1]
 await press("时间与试听")
 await press("发送")
 await p.locator(".bot").first().waitFor({timeout:185000})
 await p.getByLabel("次日发送").check()
 const text="周末能看回放吗？"
 await p.getByLabel("模拟学员消息").fill(text)
 await press("发送")
 await p.locator(".bot").nth(1).waitFor({timeout:120000})
 await p.locator('nav a[href="#data"]').click()
 await press('资料库')
 const current=(await get('data')).feedback.find(r=>r.code==='weekly'&&r.concern==='时间安排')
 assert.ok(current&&current.repeated>=1&&current.received>=current.repeated)
 assert.equal(current.received,new Set(current.examples.map(x=>x.thread_id)).size)
 assert.equal(current.repeated,current.examples.filter(x=>x.followup).length)
 const sample=current.examples.find(x=>x.thread_id===thread)
 assert.equal(sample.followup.excerpt,text)
 assert.equal(sample.followup.seq,2)
 const line=p.getByRole('row').filter({hasText:current.name}).filter({hasText:current.concern})
 const percentage=(100*current.ratio).toFixed(1)+'%'
 await line.getByText(percentage,{exact:true}).waitFor()
 await press('查看发送记录',line)
 const modal=p.getByRole('dialog')
 const recording=modal.locator('section').filter({hasText:sample.receipt})
 await recording.getByText(text,{exact:false}).waitFor()
 await press('打开原会话',recording)
 await p.locator('.chat h2').filter({hasText:student}).waitFor()
 assert.equal(new URL(p.url()).hash.split('/')[1],thread)
 await p.locator('nav a[href="#platform"]').click()
 await press('工具回执')
 await p.getByText('工具成功率',{exact:false}).first().waitFor()
 const tools=(await get('platform')).tool_counts
 assert.ok(tools.total>0&&tools.total===tools.completed+tools.failed+tools.pending)
 assert.deepEqual(errors,[])
 const result={synthetic:true,code:current.code,version:current.rev,concern:current.concern,
    received:current.received,repeated:current.repeated,ratio:current.ratio,percentage,first:sample.through,
    sent:sample.sent,receipt:sample.receipt,followup:sample.followup,thread,returned:true,tools,errors}
 await writeFile(resolve(root,'feedback.json'),JSON.stringify(result,null,2)+'\n')
 console.log('PASS',percentage,'→ original conversation',tools)
}finally{await browser.close()}
