import {useState} from 'react'
import {ArrowLeft, ArrowRight, Check, CheckCircle2, ChevronRight, CircleHelp, ClipboardCheck, FileCheck2, Plus, Printer, ScanLine, Signature, Upload} from 'lucide-react'
import {api, Busy, Empty, Failure, go, Heading, Item, key, kinds, Modal, Panel, Pill, Stats, Submit, Table, time, upload, useAction, useDesk, useResource} from './core'
import type {Row} from './core'
import {LearningSummary} from './core'

function Create({data,close}:{data:Row;close:()=>void}){
 const {act,pending}=useAction()
 const {session,notice}=useDesk()
 const [name,setName]=useState("阶段练习 "+(data.papers.length+1))
 const [formal,setFormal]=useState(false)
 const [bp,setBp]=useState<Row>({topics:Object.keys(session.topics),choice:1,number:1,proof:1,total:10,minutes:18,difficulty:3})
 const [roster,setRoster]=useState<string[]>(data.roster.map((r:Row)=>r.person))
 const [issue,setIssue]=useState("")
 const [candidate,setCandidate]=useState<Row>()
 const toggle=(arr:string[],v:string)=>arr.includes(v)?arr.filter(x=>x!==v):[...arr,v]
 const calc=bp.choice*2+bp.number*3+bp.proof*5
 const create=()=>act(()=>api('/assessment/papers',{name,blueprint:bp,formal,roster,key:key(),approved:candidate?.token}),r=>{
   if(r.status==='feasible'){notice("已组卷 · "+r.points+" 分，预计 "+r.minutes+" 分钟");close();go('assessment',r.id)}
   else if(r.candidate){setCandidate(r.candidate);setIssue("")}
   else setIssue(r.status==="conflict"?"条件冲突，"+r.conflicts.join("，"):"本次求解超时，请调整条件后重试")
 })
 const num=(field:string,label:string,max=10,min=0)=><label key={field}>{label}<input type="number" required min={min} max={max} value={bp[field]} onChange={e=>setBp({...bp,[field]:Number(e.target.value)})}/></label>
 const reset=()=>{setIssue("");setCandidate(undefined)}
 return <Modal title="智能组卷" onClose={close} large><form className="pad stack" onChange={reset} onSubmit={e=>{e.preventDefault();void create()}}>
  <div className="grid2"><label>任务名称<input required maxLength={60} value={name} onChange={e=>setName(e.target.value)}/></label>
  <label>评阅方式<select value={formal?"exam":"practice"} onChange={e=>setFormal(e.target.value==='exam')}><option value="practice">日常练习 · 复核后自动反馈</option><option value="exam">正式测验 · 由教师签分</option></select></label></div>
  <div className="between wrap"><h3>考点范围</h3><button type="button" className="link" disabled={pending} onClick={()=>{reset();setBp({topics:['shift'],choice:0,number:0,proof:7,total:35,minutes:50,difficulty:3})}}>试用题量不足示例</button></div>
  <div className="row wrap">{Object.entries(session.topics).map(([k,n])=><label className="check" key={k}><input type="checkbox" checked={bp.topics.includes(k)} onChange={()=>setBp({...bp,topics:toggle(bp.topics,k)})}/>{n}</label>)}</div>
  <div className="grid3">{num('choice','选择题 · 2 分 / 题')}{num('number','数值题 · 3 分 / 题')}{num('proof','推导题 · 5 分 / 题')}{num('total','目标总分',150,1)}{num("minutes","时间上限（分钟）",180,1)}{num("difficulty","难度上限（1–5）",5,1)}</div>
  <div className="between wrap"><small>按当前配置，合计 {calc} 分，至少 {bp.choice*2+bp.number*4+bp.proof*7} 分钟。</small><button className="link" type="button" onClick={()=>{reset();setBp({...bp,total:calc})}}>按题型更新总分</button></div>
  <h3>分配学员 · {roster.length} 人</h3>
  <div className="row wrap">{data.roster.map((r:Row)=><label className="check" key={r.person}><input type="checkbox" checked={roster.includes(r.person)} onChange={()=>setRoster(toggle(roster,r.person))}/>{r.name}</label>)}</div>
  {issue&&<div role="alert" className="warn">{issue}</div>}
  {candidate&&<section className="note stack">
   <div className="between wrap"><h3>需补充 1 道题</h3><Pill>验算通过</Pill></div>
   <small>采用已有 Qwen 输出 · {candidate.location} 第 {candidate.revision} 版 · 错因为{candidate.focus}</small>
   <p>{candidate.prompt}</p><p><b>参考解答　</b>{candidate.solution}</p>
   <div><b>评分点</b>{candidate.criteria.map((s:string,i:number)=><p key={i}>{i+1}. {s}</p>)}</div>
   <small>补充后可满足 {candidate.points} 分、{candidate.minutes} 分钟。确认后才分配给学员。</small>
  </section>}
  <div className="between wrap"><small>可选题库 {data.pool.n} 题 · {data.pool.families} 道母题</small><Submit waiting={pending} disabled={!roster.length||!bp.topics.length}>{candidate?'确认补题并分配':'求解并分配'} <ArrowRight size={15}/></Submit></div>
 </form></Modal>
}

export function Question({q,index}:{q:Row;index?:number}){
 return <div className="question"><div className="row wrap">{index!=null&&<b>第 {index+1} 题</b>}<Pill>{kinds[q.kind]}</Pill><small>{q.points} 分 · {q.minutes} 分钟</small></div><p className="article">{q.prompt}</p></div>
}
export function fieldHelp(kind:string){
 return kind==="choice"?"填写选项字母":kind==="number"?"填写数值和单位":"列式与结果间用分号隔开，结果需含单位"
}
export function simulated(q:Row,a:Row){
 if(q.kind==="choice")return a.letter
 return (q.kind==="proof"?a.expr+"；":"")+a.value+" "+a.unit
}
function AnswerForm({paper,person}:{paper:Row;person:string}){
 const {act,pending,track}=useAction()
 const [answers,setAnswers]=useState<Record<string,string>>({})
 const [images,setImages]=useState<Record<string,string>>({})
 const [review,setReview]=useState(false)
 const {role,notice}=useDesk()
 function fill(){
   const result:Record<string,string>={}
   const target=paper.questions.find((q:Row)=>q.topic==="sample")||paper.questions[0]
   paper.questions.forEach((q:Row,i:number)=>{
    result[q.id]=target.id===q.id?(q.kind==='choice'?(paper.criteria[i].answer.letter==='D'?'A':'D'):'0 s'):simulated(q,paper.criteria[i].answer)
   })
   setAnswers(result);setImages({});notice("已填入一份含失分步骤的模拟作答")
 }
 const addImage=(q:string,file:File)=>act(async()=>{
  const path=await upload(file,'ocr')
  const job=(await api("/recognize",{key:key(),kind:"ocr",path})).job
  const output=await track(job)
  return {job,output}
 },r=>{setAnswers({...answers,[q]:r.output.text});setImages({...images,[q]:r.job})})
 const submit=()=>act(async()=>{
  const r=await api('/assessment/papers/'+paper.id+'/submissions',{answers,person,images,review})
  await track(r.job)
  return r.id
 },id=>go("assessment",id,"graded"),"已提交并完成初评")
 return <form className="stack" onSubmit={e=>{e.preventDefault();void submit()}}>
   {role!=='student'&&<div className="between wrap no-print">
    <button type="button" onClick={fill}><ClipboardCheck size={15}/>填入模拟作答</button>
    {!paper.formal&&<label className="check"><input type="checkbox" checked={review} onChange={e=>setReview(e.target.checked)}/>列入教师抽检</label>}
   </div>}
   {paper.questions.map((q:Row,i:number)=><div className="answer stack" key={q.id}>
    <Question q={q} index={i}/>
    <input aria-label={'第 '+(i+1)+' 题作答'} value={answers[q.id]||""} maxLength={480} placeholder={fieldHelp(q.kind)} onChange={e=>setAnswers({...answers,[q.id]:e.target.value})}/>
    <details className="no-print"><summary><ScanLine size={14}/> {images[q.id]?"已关联答卷原图":"从答卷原图识别"}</summary><input aria-label="上传答卷" type="file" accept=".png,.jpg,.jpeg,.webp" onChange={e=>{const f=e.target.files?.[0];if(f)void addImage(q.id,f)}}/></details>
   </div>)}
   <div className="between wrap"><small>空白项记为漏答，交卷后保留原始记录。</small><Submit waiting={pending} disabled={!person}>提交评阅 <ArrowRight size={15}/></Submit></div>
  </form>
}
function Paper({p,names}:{p:Row;names:Record<string,string>}){
 const {data,error}=useResource('/assessment/papers/'+p.id)
 const [person,setPerson]=useState(p.roster.find((n:string)=>!p.submissions.some((s:Row)=>s.person===n))||p.roster[0])
 const sub=p.submissions.find((s:Row)=>s.person===person)
 if(error)return <Failure message={error}/>
 if(!data)return <Busy/>
 return <Panel title={p.name} tools={<button className="small no-print" onClick={()=>window.print()}><Printer size={14}/>打印</button>}>
  <div className="pad stack">
   <div className="between wrap"><div className="row wrap"><Pill>{p.formal?'正式测验':'练习'}</Pill><b>{p.blueprint.total} 分</b><small>{data.questions.length} 道题 · 限时 {p.blueprint.minutes} 分钟</small></div>
    <select aria-label="选择答卷" className="compact" value={person} onChange={e=>setPerson(e.target.value)}>{p.roster.map((r:string)=><option key={r} value={r}>{names[r]||r} · {p.submissions.some((s:Row)=>s.person===r)?'已交':'未交'}</option>)}</select></div>
   {sub?<><div className="between note wrap"><b>{names[person]} 已交卷　{sub.points??'待签'}{sub.points!=null?' 分':''}</b><button className="link" onClick={()=>go('assessment',sub.id,'graded')}>逐点评阅 <ArrowRight size={14}/></button></div>
    {data.questions.map((q:Row,i:number)=><Question q={q} index={i} key={q.id}/>)}</>:<AnswerForm paper={data} person={person} key={person}/>}
   {!!p.submissions.length&&<div className="no-print"><h3>已交答卷</h3><Table headers={["学员","状态","总分",""]}>{p.submissions.map((s:Row)=><tr key={s.id}><td>{names[s.person]||s.person}</td><td><Pill state={s.state}/></td><td>{s.points??'—'}</td><td><button className="link" onClick={()=>go('assessment',s.id,'graded')}>逐点评阅</button></td></tr>)}</Table></div>}
  </div></Panel>
}

function Review({id}:{id:string}){
 const {stamp,role}=useDesk()
 const {act,track,pending}=useAction()
 const {data:s,error}=useResource('/assessment/submissions/'+id,stamp)
 const [reason,setReason]=useState("")
 const [action,setAction]=useState("")
 const [changes,setChanges]=useState<Record<string,number>>({})
 if(error)return <Failure message={error}/>
 if(!s)return <Busy/>
 const g=s.grade
 const staff=role!=="student"
 const apply=()=>act(()=>api('/assessment/submissions/'+id+'/'+action,{version:s.version,reason,...(action==="sign"?{changes}:{})}),()=>{setAction("");setReason("");setChanges({})},action==="sign"?"已签分，同步更新学情":"已提交复核申请")
 return <>
  <Heading title="逐点评阅" desc={s.name+' · '+s.person}><button onClick={()=>go("assessment",s.paper_id)}><ArrowLeft size={15}/>返回试卷</button></Heading>
  <div className="review-grid">
   <div className="stack">{s.items.map((q:Row,i:number)=>{
    const d=g?.decisions[i]
    return <Panel key={q.id}><div className="pad stack"><Question q={q} index={i}/>
     <div className="original"><small>学员原答</small><p className="article">{s.original[q.id]||"未作答"}</p>
      {s.images[q.id]&&<details><summary>查看原图</summary><img alt="答卷原图" src={'/api/assessment/submissions/'+id+'/image/'+q.id}/></details>}</div>
     {d&&<><div className="between"><b>评分点</b><Pill state={d.call?'good':''}>{d.call?"模型初评 + 程序复核":"程序复核"}</Pill></div>
      {d.flags.length>0&&<p className="warn">{d.flags.join(' · ')}</p>}
      {d.steps.map((x:Row,j:number)=>{
        const key=q.id+"/"+j
        return <div className="point" key={j}>
          <div className="between"><b>{x.label}</b><div className="row">{x.cause&&<Pill state="review">{x.cause}</Pill>}
          {staff?<select className="compact" aria-label={q.id+" "+x.label+" 得分"} value={changes[key]??x.score} onChange={e=>setChanges({...changes,[key]:Number(e.target.value)})}>{Array.from({length:x.maximum+1},(_,n)=><option key={n} value={n}>{n} / {x.maximum}</option>)}</select>:<b>{x.score} / {x.maximum}</b>}</div></div>
          <small>{x.quote?'原答 “'+x.quote+'” · 字符 '+x.start+'–'+x.end:'未找到作答片段'}</small>
          <p>{x.basis}</p>{x.advice&&<p className="highlight">{x.advice}</p>}
          {staff&&x.suggested&&<details><summary>模型建议 · {x.suggested.score} 分</summary><p>{x.suggested.basis} {x.suggested.advice}</p></details>}
         </div>
      })}</>}
    </div></Panel>
   })}</div>
   <Panel title="成绩单" tools={<Pill state={s.state}/>} className="sticky"><div className="pad stack">
     <div className="mark">{g?.points??'—'} <small>/ {s.items.reduce((sum:number,q:Row)=>sum+q.points,0)} 分</small></div>
     <p className="muted">{g?.reason??"等待教师签分"}</p>
     {staff&&g&&<button className="primary" onClick={()=>{setReason("");setAction("sign")}}><Signature size={16}/>{g.final?'复核改判':'教师签分'}</button>}
     {s.state==="final"&&<button onClick={()=>{setReason("");setAction("appeal")}}>申请复核</button>}
     {s.appeals.map((r:Row,i:number)=><p key={i} className="warn">{r.reason}</p>)}
     {s.plans.map((p:Row)=><button key={p.id} className="ghost" onClick={()=>go("tutor",p.id)}>私教复练 · {p.mistake}<ArrowRight size={14}/></button>)}
     <h3>成绩记录</h3>{s.history.map((v:Row)=><div className="mini" key={v.version}><b>V{v.version}　{v.points} 分　{v.final?"已签发":"初评"}</b><p>{time(v.issued_at)} · {v.reason}</p></div>)}
   </div></Panel>
  </div>
  {action&&<Modal title={action==='sign'?'确认签分':'复核申请'} onClose={()=>setAction("")}>
   <form className="pad stack" onSubmit={e=>{e.preventDefault();void apply()}}>
    {action==='sign'&&<p>已调整 {Object.keys(changes).length} 个评分点，将保留上一版本。</p>}
    <label>{action==="sign"?"签分说明":"申请理由"}<textarea autoFocus required maxLength={190} value={reason} onChange={e=>setReason(e.target.value)}/></label>
    <Submit waiting={pending} disabled={!reason.trim()}>{action==="sign"?"确认签分":"提交申请"}</Submit>
   </form></Modal>}
 </>
}

export function Assessment({data}:{data:Row;openTask:(id:string)=>void}){
 const {route,role}=useDesk()
 const [adding,setAdding]=useState(false)
 const p=data.papers.find((q:Row)=>q.id===route.id)??data.papers[0]
 const names=Object.fromEntries(data.roster.map((p:Row)=>[p.person,p.name]))
 if(route.tab==="graded"&&route.id)return <Review key={route.id} id={route.id}/>
 return <>
  <Heading title="智能组卷与分步评阅" desc="根据题型、考点、分值与时间组卷，保留作答、评分点和签分记录。">{role!=="student"&&<button className="primary" onClick={()=>setAdding(true)}><Plus size={16}/>智能组卷</button>}</Heading>
  <LearningSummary report={data.learning}/>
  {p?<div className="split paper-layout"><Panel title="试卷" tools={<small>{data.papers.length} 份</small>} className="no-print"><div className="list">{data.papers.map((q:Row)=><Item key={q.id} active={p.id===q.id} onClick={()=>go('assessment',q.id)}>
    <b>{q.name}</b><small>{time(q.created_at)} · {q.formal?"正式测验":"练习"}</small><small>{q.submissions.length} / {q.roster.length} 已交</small>
   </Item>)}</div></Panel>
   <Paper p={p} key={p.id} names={names}/></div>:<Panel><Empty>暂无已分配的试卷</Empty></Panel>}
  {adding&&<Create data={data} close={()=>setAdding(false)}/>}
 </>
}
