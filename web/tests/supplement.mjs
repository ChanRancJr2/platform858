/** Exercise only the stored Qwen candidate. Browser requests never generate additional material. */
import {chromium} from 'playwright'
import assert from 'node:assert/strict'
import {mkdir,writeFile} from 'node:fs/promises'
import {resolve} from 'node:path'
import {randomUUID} from 'node:crypto'

const url=process.env.ACADEMY_URL||'http://127.0.0.1:18580'
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/)
const root=resolve('../.local/resume/proof')
await mkdir(root,{recursive:true})
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER||'msedge',headless:true})
const p=await browser.newPage({viewport:{width:1480,height:1050},locale:'zh-CN'})
const press=name=>p.getByRole('button',{name,exact:true}).click()
const stamp=randomUUID().slice(0,7)
const name='候选复核 · '+stamp
const submit=async button=>{
 const next=p.waitForResponse(r=>r.url().endsWith('/api/assessment/papers')&&r.request().method()==='POST')
 await press(button)
 const response=await next
 assert.equal(response.status(),200)
 return response.json()
}
const get=async path=>{
 const r=await p.request.get(url+'/api/'+path,{headers:{'X-858':'desktop'}})
 assert.ok(r.ok())
 return r.json()
}
const errors=[]
p.on('pageerror',e=>errors.push(e.message))
try{
 await p.goto(url+'/#assessment',{waitUntil:'networkidle'})
 await press("智能组卷")
 await p.getByLabel('任务名称').fill(name)
 await press('试用题量不足示例')
 const checkboxes=p.locator('dialog input[type=checkbox]')
 for(let i=4;i<await checkboxes.count();i++)await checkboxes.nth(i).uncheck()
 const preview=await submit('求解并分配')
 assert.equal(preview.status,'conflict')
 assert.ok(!preview.id&&preview.candidate.token&&preview.candidate.call)
 assert.equal(preview.candidate.criteria.length,2)
 await p.getByText('需补充 1 道题').waitFor()
 assert.equal((await get('hub/assessment')).papers.filter(x=>x.name===name).length,0)
 await p.locator('dialog section.note').screenshot({path:resolve(root,'supplement.png')})
 const result=await submit('确认补题并分配')
 assert.equal(result.status,'feasible')
 assert.equal(result.approved,preview.candidate.token)
 assert.equal(result.minutes,49)
 assert.equal(result.points,35)
 await p.locator('.panel-head h2').filter({hasText:name}).waitFor()
 const paper=await get('assessment/papers/'+result.id)
 const questions=paper.questions
 assert.equal(questions.length,7)
 assert.equal(paper.roster.length,1)
 assert.equal(questions.filter(q=>q.id==='variant-shift-1'&&q.prompt===preview.candidate.prompt).length,1)
 assert.equal(new Set(questions.map(q=>q.id.replace(/-v\d+$/,''))).size,7)
 assert.deepEqual(errors,[])
 const proof={synthetic:true,cloud_calls:0,origin:'verified Qwen receipt',receipt:preview.candidate.call,
    first_solver:preview.solver,assigned_before_approval:false,verified_criteria:preview.candidate.criteria.length,
    source:preview.candidate.location,approved:result.approved,paper:result.id,second_solver:result.solver,
    count:questions.length,points:result.points,minutes:result.minutes,selected:result.selected,errors}
 await writeFile(resolve(root,'supplement.json'),JSON.stringify(proof,null,2)+'\n')
 console.log('PASS',preview.solver,'→',result.solver,result.selected.length,'questions',result.points,'points',result.minutes,'minutes')
}finally{await browser.close()}
