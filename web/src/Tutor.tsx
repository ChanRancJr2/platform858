import {useState,useEffect} from 'react'
import {ArrowRight, BookOpen, CheckCircle2, ChevronRight, CircleHelp, GraduationCap, Lightbulb, PlayCircle, Save, Send, TimerReset, UserRoundCheck} from 'lucide-react'
import {api,Busy,Empty,Failure,go,Heading,Item,key,Modal,Panel,Pill,Submit,time,useAction,useDesk,useResource} from './core'
import type {Row} from './core'
import {LearningSummary} from './core'
import {Question,fieldHelp} from './Assessment'

function Guidance({plan,reload}:{plan:Row;reload:()=>void}){
 const {act,track,pending}=useAction()
 const d=plan.diagnosis
 const explain=()=>act(async()=>{
  const r=await api('/tutor/plans/'+plan.id+'/explain',{key:key()})
  await track(r.job)
 },reload,"已经更新学习计划")
 return <Panel title="学习诊断" tools={<Pill state={plan.state}/>}>
   <div className="pad stack">
    <div className="row wrap"><Pill state="review">{d.root}</Pill><b>{d.first}</b><small>{d.quote?'原答 “'+d.quote+'”':'漏答'}</small></div>
    {!!d.propagated.length&&<small>还需核对　{d.propagated.join('、')}</small>}
    <details><summary>回看原题和作答</summary><div className="stack"><Question q={plan.question}/><div className="original"><small>原答</small><p className="article">{d.original||'漏答'}</p></div></div></details>
    {d.explanation&&<div className="note"><p className="article">{d.explanation}</p><small>{d.adopted?(d.local?'本机 Qwen · 按错因选择讲义和复习步骤':'Qwen · 取自模型回复'):'评分点复习建议'}</small></div>}
    {d.refs?.length>0&&<div className="study-links">{d.refs.map((v:Row)=><details key={v.id}>
     <summary>{v.kind==="video"?<PlayCircle size={16}/>:<BookOpen size={16}/>} {v.location}</summary>
     <StudySource id={v.id} title={v.title} location={v.location} uid={plan.id}/>
    </details>)}</div>}
    {d.rounds?.length>0&&<details><summary>查看检索依据</summary><div className="stack">
      {d.rounds.map((r:Row,i:number)=><div key={i}><b>{i+1} · {r.step}</b>
       <p>{r.codes.map((code:string)=>d.refs.find((v:Row)=>v.code===code)?.location||code).join('、')||'首条未关联到母题'}</p>
       <small>{r.ms} ms · {r.missing.length?'还需'+r.missing.map((k:string)=>k==='note'?'讲义':'录播').join('、'):'已找到讲义和录播'}</small>
      </div>)}
    </div></details>}
    {["diagnosed","wait"].includes(plan.state)&&<Submit waiting={pending} onClick={explain}><GraduationCap size={17}/>开始诊断与复练</Submit>}
   </div>
 </Panel>
}
function StudySource({id,title,location,uid}:{id:string;title:string;location:string;uid:string}){
 const {data,error}=useResource('/tutor/plans/'+uid+'/sources/'+id)
 if(error)return <Failure message={error}/>
 if(!data)return <Busy/>
 return <div className="stack"><b>{title}</b>{data.playable&&<video controls preload="none" src={'/api/tutor/plans/'+uid+'/sources/'+id+'/file#t='+data.start+','+data.end}/>}<p className="article">{data.body}</p></div>
}
function Practice({p,reload}:{p:Row;reload:()=>void}){
 const {act,pending}=useAction()
 const {role}=useDesk()
 const [answer,setAnswer]=useState("")
 const [feedback,setFeedback]=useState("")
 const last=p.history.at(-1)
 useEffect(()=>{setAnswer(last?.phase===p.state&&last?.correct!==true?last?.draft||'':'')},[p.current?.id,p.id,p.seq])
 const turn=(action:string)=>act(()=>api('/tutor/plans/'+p.id+'/attempts',{action,draft:answer,seq:p.seq}),reload,action==="draft"?"草稿已保存":undefined)
 const respond=()=>act(()=>api('/tutor/plans/'+p.id+'/feedback',{seq:p.seq,feedback}),reload,"已登记教师反馈")
 const follow=p.state==='followup'
 const handoff=p.state==='teacher'||p.state==='revisit'
 const done=p.state==='mastered'
 return <>
  {p.current&&<Panel title={follow?"换题复练":"独立复测"} tools={<small>{follow?"可逐层获取提示":"由组卷系统另选未见题"}</small>}>
   <div className="pad stack">
    <Question q={p.current}/>
    {last?.message&&<p className="note"><Lightbulb size={16}/> {last.message}</p>}
    <textarea aria-label="当前作答" rows={3} maxLength={480} placeholder={fieldHelp(p.current.kind)} value={answer} onChange={e=>setAnswer(e.target.value)}/>
    <div className="between wrap"><div className="row wrap">
      {follow&&<button onClick={()=>turn('hint')} disabled={pending}><Lightbulb size={15}/>查看提示</button>}
      <button onClick={()=>turn('draft')} disabled={pending||!answer.trim()}><Save size={15}/>存草稿</button>
      <button onClick={()=>turn('handoff')} disabled={pending}>请老师讲解</button></div>
     <Submit onClick={()=>turn('answer')} waiting={pending} disabled={!answer.trim()}>提交作答 <Send size={14}/></Submit></div>
   </div>
  </Panel>}
  {done&&<Panel><div className="mastered"><CheckCircle2 size={31}/><div><h2>已完成独立复测</h2><p>换题后首次作答正确，本轮练习已记入学习记录。</p></div></div></Panel>}
  {handoff&&<Panel title="教师跟进"><div className="stack pad">
   <p className="note">{last?.message||"等待老师查看本次尝试。"}</p>
   {role!=="student"&&<><label>讲解与下一步建议<textarea value={feedback} maxLength={380} onChange={e=>setFeedback(e.target.value)}/></label>
   <Submit waiting={pending} disabled={!feedback.trim()} onClick={respond}><UserRoundCheck size={16}/>保存讲解并安排复练</Submit></>}
  </div></Panel>}
  {p.history.length>0&&<Panel title="学习过程" tools={<small>{p.seq} 次记录</small>}>
   <div className="pad"><ol className="history">{[...p.history].reverse().map((v:Row)=><li key={v.seq}>
    <div className="between wrap"><b>{v.phase==="teacher"?"教师讲解":v.phase==="followup"?"复练":"复测"} · 第 {v.seq} 步</b><small>{time(v.created_at)}</small></div>
    {v.draft&&<p className="article">作答　{v.draft}</p>}<p>{v.message}</p>
    <div className="row wrap">{v.correct!==null&&<Pill state={v.correct?"good":"review"}>{v.correct?"正确":"待订正"}</Pill>}
    {v.hint>0?<small>第 {v.hint} 层提示</small>:v.independent?<small>独立首答</small>:null}</div>
   </li>)}</ol></div>
  </Panel>}
 </>
}
function Detail({plan}:{plan:Row}){
 const {stamp}=useDesk()
 const {data:p,error,refresh}=useResource('/tutor/plans/'+plan.id,stamp)
 if(error)return <Failure message={error} retry={refresh}/>
 if(!p)return <Busy/>
 return <div className="stack">
  <div className="between wrap"><b>{plan.learner} · {plan.name}</b><button className="link" onClick={()=>go('assessment',plan.submission_id,'graded')}>查看原评阅 <ArrowRight size={14}/></button></div>
  <Guidance plan={p} reload={refresh}/>
  <Practice p={p} reload={refresh}/>
 </div>
}
export function Tutor({data}:{data:Row;openTask:(id:string)=>void}){
 const {route,session,role,notice}=useDesk()
 const {act,pending,track}=useAction()
 const [person,setPerson]=useState("")
 const [demo,setDemo]=useState(false)
 const startDemo=()=>act(async()=>{
    const paper=await api('/assessment/papers',{key:'tutor-standalone-v1',name:'私教体验 · 模拟练习',
       formal:false,roster:['S02'],blueprint:{topics:['sample'],choice:0,number:1,proof:0,total:3,minutes:6,difficulty:3}})
    if(paper.status!=='feasible')throw Error("本次练习暂时无法组卷，请检查题库")
    const r=await api('/assessment/papers/'+paper.id+'/submissions',{answers:{[paper.selected[0]]:"0 s"},person:'S02'})
    await track(r.job)
    return await api('/assessment/submissions/'+r.id)
 },s=>{
    setDemo(false)
    setPerson("")
    if(s.plans.length){go("tutor",s.plans[0].id);notice("已从模拟练习生成复习计划")}
    else{go("assessment",s.id,"graded");notice("请先核对模型意见并完成教师签分")}
 })
 const current=data.plans.filter((p:Row)=>p.state!=='superseded'&&(!person||p.person===person))
 const chosen=current.find((p:Row)=>p.id===route.id)??current[0]
 const people=Array.from(new Map<string,string>(data.plans.map((p:Row)=>[p.person,p.learner])).entries())
 return <>
   <Heading title="858 AI 私教" desc="回看原答，查看学习建议，完成复练和独立复测。">
    {role==="admin"&&<button onClick={()=>setDemo(true)}><GraduationCap size={16}/>体验模拟答卷</button>}
    {people.length>1&&<select aria-label="筛选学员" value={person} onChange={e=>setPerson(e.target.value)}><option value="">全部学员</option>{people.map(([id,name])=><option key={id} value={id}>{name}</option>)}</select>}
    <button onClick={()=>go('assessment')}>前往组卷与评阅 <ArrowRight size={15}/></button>
   </Heading>
   {demo&&<Modal title="体验模拟答卷" onClose={()=>setDemo(false)}><div className="pad stack">
     <p>使用演示学员的一份模拟作答，运行组卷系统和本机模型评阅。系统将据此创建复习计划。重复打开会沿用同一份记录。</p>
     <Submit waiting={pending} onClick={startDemo}>提交模拟练习</Submit>
   </div></Modal>}
   <LearningSummary report={data.learning}/>
   {chosen?<div className="split">
    <Panel title="学习计划" tools={<small>{current.length} 项</small>}><div className="list">{current.map((p:Row)=><Item key={p.id} active={p.id===chosen.id} onClick={()=>go('tutor',p.id)}>
      <b>{p.learner} · {session.topics[p.topic]}</b><small>{p.mistake} · {p.turns} 次记录</small><small>{p.name}</small>
      <span className="item-state"><Pill state={p.state}/></span></Item>)}</div>
    </Panel>
    <Detail key={chosen.id} plan={chosen}/></div>:<Panel><Empty>目前没有待复习的步骤。完成评阅后，可从成绩单进入私教。</Empty></Panel>}
 </>
}
