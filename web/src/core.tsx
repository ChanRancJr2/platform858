import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { AlertCircle, Check, ChevronRight, CircleHelp, Download, Inbox, LoaderCircle, X } from 'lucide-react'

export type Row = Record<string, any>
export type Module = 'content' | 'admissions' | 'data' | 'platform' | 'assessment' | 'tutor'
export type Page = Module | 'home'
export type Role = 'admin'|'advisor'|'teacher'|'student'|'editor'
export type Person = {id:string;name:string;duty:Role}
export type Category = {slug:Module;title:string;ordinal:number}
export type Session = {user:Person;accounts:Person[];modules:Category[];topics:Record<string,string>;jobs:Row[];year:number}
export type Route = {page:Page;id:string;tab:string}
export const labels:Record<Page,string>={home:"工作台总览",content:"内容运营",admissions:"招生顾问",data:"数据中心",platform:"模型平台",assessment:"组卷与评阅",tutor:"AI 私教"}
export const roles:Record<Role,string>={admin:"管理员",teacher:"教师",editor:"运营",advisor:"招生顾问",student:"学员"}
export const states:Record<string,string>={queued:"等待中",running:"处理中",succeeded:"已完成",failed:"失败",blocked:"待处理",cancelled:"已取消",published:"已发布",review:"待审核",planned:"制作中",submitted:"待评",final:"已出分",appeal:"复核中",diagnosed:"待诊断",followup:"复练中",retest:"独立复测",mastered:"已掌握",teacher:"教师跟进",revisit:"需要巩固",superseded:"已更新",wait:"待补充",completed:"完成",unknown:"待确认",won:"成交",lost:"未成交",reused:"已复用"}
export const kinds:Record<string,string>={ingest:"导入咨询",production:"制作五渠道内容",review:"分步评阅",reply:"生成顾问回复",edit:"更新稿件",search:"检索资料",recognize:"解析附件",index:"更新索引",diagnosis:"诊断与复练",choice:"选择题",proof:"推导题",number:"数值题",work:"运营作品",video:"课程试听",review_material:"学习反馈",score:"成绩资料",sample:"样例资料",note:"课程讲义"}
export const key=()=>crypto.randomUUID()
export const money=(n:number)=>'¥'+(n/100).toLocaleString("zh-CN",{maximumFractionDigits:2})
export const time=(iso?:string)=>iso?new Date(iso).toLocaleString('zh-CN',{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false}):"—"
export const short=(id?:string)=>id?.slice(0,8)??""
export const readHash=():Route=>{
  const [page='home',id='',tab='']=location.hash.slice(1).split('/')
  return {page:(Object.hasOwn(labels,page)?page:'home') as Page,id:decodeURIComponent(id),tab}
}
export const go=(page:Page,id='',tab='')=>{
  location.hash=[page,encodeURIComponent(id),tab].join('/').replace(/\/+$/,'')
}

export class ApiError extends Error {code:number;constructor(msg:string,code:number){super(msg);this.code=code}}
export async function api<T=Row>(path:string,body?:unknown,signal?:AbortSignal):Promise<T>{
  const form=body instanceof FormData
  const options:RequestInit={method:body===undefined?'GET':'POST',signal,credentials:"same-origin",
    headers:{'X-858':'desktop',...(!form&&body!==undefined?{'Content-Type':'application/json'}:{})},
    body:body===undefined?undefined:form?body:JSON.stringify(body)}
  let response
  try{response=await fetch('/api'+path,options)}
  catch(e){if((e as Error).name==='AbortError')throw e;throw new ApiError('工作台服务暂时不可用，请检查本机服务',0)}
  const data=await response.json().catch(()=>({}))
  if(!response.ok)throw new ApiError(typeof data.detail==="string"?data.detail:"请求失败，请稍后再试",response.status)
  return data
}
export async function upload(file:File,kind:'ocr'|'asr'){
  const body=new FormData()
  body.set("file",file)
  body.set("kind",kind)
  return (await api<{path:string}>("/files",body)).path
}

export function useResource<T=Row>(path:string,stamp=0){
  const [state,setState]=useState<{path:string;data?:T;error?:string}>({path})
  const [version,setVersion]=useState(0)
  const refresh=useCallback(()=>setVersion(n=>n+1),[])
  useEffect(()=>{
    if(!path)return
    const controller=new AbortController()
    api<T>(path,undefined,controller.signal).then(data=>{if(!controller.signal.aborted)setState({path,data})})
     .catch(e=>{if(!controller.signal.aborted)setState({path,error:e.message})})
    return ()=>controller.abort()
  },[path,stamp,version])
  return {data:state.path===path?state.data:undefined,error:state.path===path?state.error:undefined,refresh}
}

export async function watch(id:string,step:(message:string)=>void=()=>{}):Promise<Row>{
  return await new Promise((resolve,reject)=>{
    let closed=false,last=0,checking=false
    const connection=new EventSource('/api/jobs/'+id+'/events')
    const end=()=>{closed=true;connection.close();window.clearInterval(timer)}
    const check=async()=>{
      if(closed||checking)return
      checking=true
      try{
        const result=await api('/jobs/'+id)
        if(result.events.length)step(result.events.at(-1).step)
        if(result.state==='succeeded'){end();resolve(result.result??{})}
        else if(!['queued','running'].includes(result.state)){end();reject(new Error(result.error||"任务暂未完成"))}
      }catch(e){if(++last>=3){end();reject(e)}}
      finally{checking=false}
    }
    connection.addEventListener('progress',e=>step(JSON.parse((e as MessageEvent).data).step))
    connection.addEventListener('done',()=>{connection.close();void check()})
    connection.onerror=()=>void check()
    const timer=window.setInterval(check,2400)
  })
}

export type Desk = {session:Session;route:Route;stamp:number;refresh:()=>void;
  notice:(msg:string,bad?:boolean)=>void;track:(id:string)=>Promise<Row>;role:Role;busy:boolean;
  run:<T>(action:()=>Promise<T>,success?:(result:T)=>void,msg?:string)=>Promise<void>}
export const DeskContext=createContext<Desk>(null!)
export const useDesk=()=>useContext(DeskContext)
export function useAction(){
  const {run,track}=useDesk()
  const [pending,setPending]=useState(false)
  const act=async<T,>(fn:()=>Promise<T>,done?:(r:T)=>void,msg?:string)=>{
    if(pending)return
    setPending(true)
    try{await run(fn,done,msg)}finally{setPending(false)}
  }
  return {pending,act,track}
}

export function Busy({text='正在读取数据'}:{text?:string}){return <div role="status" className="loading"><LoaderCircle className="spin" size={18}/>{text}</div>}
export function Failure({message,retry}:{message:string;retry?:()=>void}){return <div className="empty" role="alert"><AlertCircle size={22}/>{message}{retry&&<button onClick={retry}>重试</button>}</div>}
export function Empty({children}:{children:ReactNode}){return <div className="empty"><Inbox size={26}/>{children}</div>}
export function Pill({state,children}:{state?:string;children?:ReactNode}){return <span className={'pill '+(state||'')}>{children||states[state||'']||state}</span>}
export function Panel({title,tools,children,className=''}:{title?:ReactNode;tools?:ReactNode;children:ReactNode;className?:string}){
  return <section className={'panel '+className}>{(title||tools)&&<div className="panel-head"><h2>{title}</h2><div className="row">{tools}</div></div>}{children}</section>
}
export function Tabs({options,active,select}:{options:Record<string,string>;active:string;select:(s:string)=>void}){return <div className="tabs">{Object.entries(options).map(([k,v])=><button key={k} aria-pressed={active===k} onClick={()=>select(k)}>{v}</button>)}</div>}
export function Modal({title,children,onClose,large=false}:{title:string;children:ReactNode;onClose:()=>void;large?:boolean}){
  const dialog=useRef<HTMLDialogElement>(null)
  useEffect(()=>{const d=dialog.current!;d.showModal();return ()=>d.close()},[])
  return <dialog ref={dialog} aria-label={title} className={large?"large":""} onCancel={e=>{e.preventDefault();onClose()}} onClick={e=>{if(e.target===dialog.current)onClose()}}><div className="modal-content">
   <div className="modal-head"><h2>{title}</h2><button className="icon soft" aria-label="关闭" onClick={onClose}><X size={19}/></button></div>{children}
  </div></dialog>
}
export function Table({headers,children}:{headers:string[];children:ReactNode}){
  return <div className="scroll"><table><thead><tr>{headers.map((v,i)=><th key={i}>{v}</th>)}</tr></thead><tbody>{children}</tbody></table></div>
}
export function Stats({entries}:{entries:[string,ReactNode,string?][]}){return <div className="stats">{entries.map(([title,value,caption])=><section key={title}><span>{title}</span><strong>{value}</strong>{caption&&<small>{caption}</small>}</section>)}</div>}
export function Heading({title,desc,children}:{title:string;desc:string;children?:ReactNode}){
  return <div className="page-head"><div><h1>{title}</h1><p>{desc}</p></div><div className="row">{children}</div></div>
}

export function LearningSummary({report}:{report?:Row}){
 if(!report)return null
 return <details className="panel learning-summary">
  <summary>{report.scope}学情 · 截至 {time(report.cutoff)} <small>共 {report.denominator} 次应交 · 快照 {report.digest}</small></summary>
  <div className="row wrap">{Object.entries(report.counts).map(([state,n])=><span key={state}>{state} <b>{String(n)} / {report.denominator}</b></span>)}</div>
 </details>
}
export function Submit({children,waiting=false,disabled=false,onClick}:{children:ReactNode;waiting?:boolean;disabled?:boolean;onClick?:()=>void}){
  return <button className="primary" type={onClick?"button":"submit"} disabled={waiting||disabled} onClick={onClick}>{waiting&&<LoaderCircle className="spin" size={16}/>}{children}</button>
}
export function Item({children,active=false,onClick}:{children:ReactNode;active?:boolean;onClick:()=>void}){
  return <button className={"item"+(active?" active":"")} aria-pressed={active} onClick={onClick}><div>{children}</div><ChevronRight size={15}/></button>
}

export function Material({id,close}:{id:string;close:()=>void}){
  const {data,error}=useResource('/materials/'+id)
  const source='/api/materials/'+id+'/file'
  return <Modal title={data?.name||"资料预览"} onClose={close}>{error?<Failure message={error}/>:!data?<Busy/>:
   <div className="pad stack"><div className="row"><Pill>{data.cohort} 届</Pill><Pill>第 {data.revision} 版</Pill><span className="muted">{data.location}</span></div>
    {data.playable&&<video controls src={source+'#t='+data.attributes.start+','+data.attributes.end}/>}
    {(data.code==='feedback'||data.attributes.file?.endsWith('png'))&&<img className="full" src={source} alt="课程资料原图"/>}
    {data.attributes.file?.endsWith('.wav')&&<audio controls src={source}/>}
    <p className="article">{data.body}</p>
    {data.linked.length>0&&<><h3>同一主题</h3>{data.linked.map((v:Row)=><div className="between mini" key={v.id}><b>{v.name}</b><small>{v.location}</small></div>)}</>}
   </div>}</Modal>
}
export function exportText(name:string,text:string){
 const url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}))
 const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
}
