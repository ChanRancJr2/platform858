import { createRoot } from 'react-dom/client'
import { Component, useState, useEffect, useCallback, useRef } from 'react'
import type { ReactNode } from 'react'
import { Activity, ArrowRight, Bell, Check, ChevronDown, ChevronRight, CircleAlert, CircleCheck, CircleHelp, LoaderCircle, Menu, RefreshCw, X } from 'lucide-react'
import { api, ApiError, Busy, DeskContext, Failure, go, kinds, labels, Modal, Pill, readHash, roles, short, time, useDesk, useResource, watch } from './core'
import type {Desk,Module,Row,Session} from './core'
import {icons} from './navigation'
import {Overview} from './Overview'
import {Content} from './Content'
import {Admissions} from './Admissions'
import {Centre} from './Centre'
import {Platform} from './Platform'
import {Assessment} from './Assessment'
import {Tutor} from './Tutor'
import './style.css'
import './workspace.css'

const pages={content:Content,admissions:Admissions,data:Centre,platform:Platform,assessment:Assessment,tutor:Tutor}
const guides:Record<Module,string[]>={
 content:["根据选题建议调整受众、标题和期望行动。","提交后可离开页面，后台会生成五个渠道的作品。","选择作品改稿、下载或批准模拟发布，并将来源带到招生顾问。"],
 admissions:["新建模拟咨询，或打开来自已发布作品的咨询。","输入文字、语音或使用示例消息。回复会保留已确认信息。","确认届别和班型，完成模拟报名后即可核款。"],
 data:["在咨询加工页导入固定批次，核对清洗结果和案例。","在资料库检索、新增或修订文档，查看解析文本。","在报名对账中查看作品带来的咨询，可模拟观察满 14 天。","在学情与题库中核对母题关系，生成学情快照供两个教学应用读取。"],
 platform:["输入检索问题，可以让本地模型根据检索结果回答。","打开各检索阶段对照原文、出处和排名。","在工具回执中按调用号核对参数、结果和耗时。","查看各应用的调用用量、任务进度和评测样本。"],
 assessment:["选择考点、题型和分值，生成练习或正式考试。","选定学员后提交作答，可从演示数据填入答案。","核对逐点评阅结果并签分。需要复习的步骤会进入私教。"],
 tutor:["打开有失分记录的计划。首次使用时，演示管理员可直接体验模拟答卷。","查看诊断、讲义页和录播。完成复练，必要时逐层查看提示。","独立复测时需换题作答，复测结果同步到教学记录。"]
}

class Boundary extends Component<{children:ReactNode},{error:boolean}>{
 state={error:false}
 static getDerivedStateFromError(){return {error:true}}
 render(){return this.state.error?<Failure message="页面未能加载，请重新打开" retry={()=>location.reload()}/>:this.props.children}
}
async function enter(){
 try{return await api<Session>('/session')}
 catch(e){if(e instanceof ApiError&&e.code===401)return await api<Session>('/session',{account:"demo"});throw e}
}
function Task({id,close}:{id:string;close:()=>void}){
 const {stamp,track,run,session}=useDesk()
 const {data,error,refresh}=useResource('/jobs/'+id,stamp)
 useEffect(()=>{if(data&&['queued','running'].includes(data.state)){
  const h=setInterval(refresh,1200);return ()=>clearInterval(h)
 }},[data,refresh])
 return <Modal title={data?(kinds[data.kind]||"后台任务")+" · "+short(id):"任务进度"} onClose={close}>
  {error?<Failure message={error}/>:!data?<Busy/>:<div className="pad stack">
    <div className="between"><Pill state={data.state}/><small>{data.lane==='live'?'在线':'后台'} · 第 {data.attempt} 次运行</small></div>
    <ol className="timeline">{data.events.map((e:Row)=><li key={e.seq}><span>{e.step}</span><small>{time(e.at)}</small></li>)}</ol>
    {data.error&&<p className="warn">{data.error}</p>}
    <div className="row">
     {data.actor===session.user.id&&['failed','blocked'].includes(data.state)&&<button onClick={()=>run(async()=>{await api('/jobs/'+id+'/retry',{});await track(id)},refresh)}>重试</button>}
     <button className="primary" onClick={()=>{go(data.module,data.result?.project||data.result?.thread||data.result?.plan||"");close()}}>进入工作区 <ArrowRight size={16}/></button>
    </div></div>}
 </Modal>
}
function Workspace({task}:{task:(id:string)=>void}){
 const {route,stamp,session}=useDesk()
 const {data,error,refresh}=useResource(route.page==='home'?"":'/hub/'+route.page,stamp)
 if(route.page==='home')return <Overview openTask={task}/>
 if(!session.modules.find(m=>m.slug===route.page))return <Failure message="请选择当前身份的工作区" retry={()=>go("home")}/>
 if(error)return <Failure message={error} retry={refresh}/>
 if(!data)return <Busy/>
 const Screen=pages[route.page]
 return <Screen data={data} openTask={task}/>
}

function App(){
 const [route,setRoute]=useState(readHash)
 const [session,setSession]=useState<Session>()
 const [error,setError]=useState('')
 const [stamp,setStamp]=useState(0)
 const [toast,setToast]=useState({text:'',bad:false})
 const [menu,setMenu]=useState(false)
 const [modal,setModal]=useState('')
 const [task,setTask]=useState('')
 const [activity,setActivity]=useState<Record<string,string>>({})
 const [health,setHealth]=useState<Row>()
 const h=useRef<number>(undefined)
 const notice=useCallback((text:string,bad=false)=>{
   setToast({text,bad});clearTimeout(h.current)
   h.current=window.setTimeout(()=>setToast({text:'',bad:false}),bad?9000:4000)
 },[])
 const refresh=useCallback(()=>{setStamp(n=>n+1);api<Session>('/session').then(setSession).catch(e=>notice(e.message,true))},[notice])
 useEffect(()=>{
  const change=()=>{setRoute(readHash());setMenu(false);setModal('');setTask('');window.scrollTo(0,0)}
  addEventListener('hashchange',change)
  enter().then(setSession).catch(e=>setError(e.message))
  const probe=()=>api('/health').then(setHealth).catch(()=>setHealth({ok:false}))
  void probe()
  const interval=setInterval(probe,30000)
  return ()=>{removeEventListener('hashchange',change);clearInterval(interval)}
 },[])
 const run:Desk['run']=async(fn,done,msg)=>{
   try{const r=await fn();done?.(r);refresh();if(msg)notice(msg)}
   catch(e){notice(e instanceof Error?e.message:"操作未完成",true);refresh()}
 }
 const track=async(id:string)=>{
  setActivity(a=>({...a,[id]:'等待处理'}))
  try{return await watch(id,label=>setActivity(a=>({...a,[id]:label})))}
  finally{setActivity(a=>{const next={...a};delete next[id];return next})}
 }
 if(!session)return <div className="boot"><img src="/mark.svg" width="42" alt="858"/>{error?<Failure message={error} retry={()=>location.reload()}/>:<Busy text="正在连接教学工作台"/>}</div>
 const user=session.user
 const current=session.modules.find(m=>m.slug===route.page)
 const active=Object.entries(activity)
 const modules=session.modules
 const state={session,stamp,route,notice,refresh,run,track,role:user.duty,busy:active.length>0}
 const footnote=health?.ok?(health.batch&&health.live?'本机服务正常':'任务服务连接中'):'检查本机服务'
 const choose=(account:string)=>run(()=>api<Session>('/session',{account}),s=>{setModal('');setSession(s);go('home')})
 return <DeskContext.Provider value={state}>
  <div className={'app '+(menu?'menu-open':'')}>
   {menu&&<button className="veil" aria-label="关闭导航" onClick={()=>setMenu(false)}/>}
   <aside>
    <a href="#home" className="brand" onClick={()=>setMenu(false)}><img src="/mark.svg" alt="" width="36"/><b>858</b> <span>教学工作台</span></a>
    <nav aria-label="主导航">{(['home',...modules.map(m=>m.slug)] as const).map((key,i)=>{
      const Icon=icons[key],entry=i===0?null:modules[i-1]
      return <div key={key}>{i===1&&<h3>工作区</h3>}<a href={'#'+key} onClick={()=>setMenu(false)} aria-current={route.page===key?"page":undefined}><Icon size={18}/>{labels[key]}{entry&&<small>{String(entry.ordinal).padStart(2,'0')}</small>}</a></div>
    })}</nav>
    <div className="side-bottom"><div className="status"><i className={health?.ok&&health.live&&health.batch?'dot':'dot waiting'}/>{footnote}</div>
      <button className="profile" onClick={()=>setModal('role')}><span className="avatar">{user.name.slice(0,1)}</span><span><b>{user.name}</b><small>{roles[user.duty]}</small></span><ChevronDown size={15}/></button>
    </div>
   </aside>
   <div className="body">
    <header className="top">
     <div className="row crumb"><button className="icon soft menu-button" aria-label="打开导航" onClick={()=>setMenu(true)}><Menu size={19}/></button>
      <a href="#home">858 信号与系统</a><ChevronRight size={15}/><strong>{current?.title||'工作台总览'}</strong></div>
     <div className="row"><Pill>模拟环境</Pill><button className="icon soft" title="刷新数据" aria-label="刷新数据" onClick={()=>{refresh();notice('已刷新工作区数据')}}><RefreshCw size={17}/></button>
      <button className="icon soft" title="使用说明" aria-label="使用说明" onClick={()=>setModal("help")}><CircleHelp size={18}/></button></div>
    </header>
    <main><Boundary key={route.page+user.id}><Workspace task={setTask}/></Boundary></main>
   </div>
   {active.length>0&&<button className="active-task" onClick={()=>setTask(active[0][0])}><LoaderCircle className="spin" size={16}/><span>{active[0][1]}</span><ChevronRight size={16}/></button>}
   {toast.text&&<div role={toast.bad?'alert':'status'} className={'toast '+(toast.bad?'bad':'')}>{toast.bad?<CircleAlert size={18}/>:<CircleCheck size={18}/>}<span>{toast.text}</span><button className="icon" aria-label="收起消息" onClick={()=>setToast({text:'',bad:false})}><X size={15}/></button></div>}
   {task&&<Task id={task} close={()=>setTask('')}/>}
   {modal==="role"&&<Modal title="切换演示身份" onClose={()=>setModal('')}><div className="pad stack roles">{session.accounts.map(acc=><button key={acc.id} onClick={()=>choose(acc.id)} className="between"><span>{acc.name} · {roles[acc.duty]}</span>{user.id===acc.id&&<Check size={18}/>}</button>)}</div></Modal>}
   {modal==="help"&&<Modal title={current?.title||"使用说明"} onClose={()=>setModal('')}><div className="pad stack"><p className="muted">本地演示使用合成数据。发布、微信和支付均在本机模拟。工作台输入只在本机处理。</p>
    {(current?[current]:modules).map(m=><section key={m.slug}><h3>{m.title}</h3><ol className="guide">{guides[m.slug].map(v=><li key={v}>{v}</li>)}</ol></section>)}</div></Modal>}
  </div>
 </DeskContext.Provider>
}
createRoot(document.getElementById('root')!).render(<App/>)
