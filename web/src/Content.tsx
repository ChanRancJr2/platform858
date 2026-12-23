import {useState,useEffect} from 'react'
import {ArrowRight, Check, ChevronDown, Download, FileText, ListVideo, PencilLine, Plus, Radio, Save, Send, Video} from 'lucide-react'
import {api, Busy, Empty, Failure, go, Heading, Item, key, Material, Modal, Panel, Pill, Submit, Tabs, time, useAction, useDesk, useResource} from './core'
import type {Row} from './core'

function Brief({data,close}:{data:Row;close:()=>void}){
 const {notice}=useDesk()
 const {act,pending,track}=useAction()
 const [brief,setBrief]=useState<Row>({...data.topics[0],mode:'recording'})
 const change=(field:string,v:string)=>setBrief(b=>({...b,[field]:v}))
 const handouts:Row[]=data.handouts.filter((s:Row)=>s.topic===brief.topic)
 const choose=(id:string)=>setBrief(b=>{
   const source=handouts.find(s=>s.id===id)
   const original=data.topics.find((s:Row)=>s.topic===b.topic).headline
   const auto=handouts.find(s=>s.id===b.source_id)?.name.slice(0,45)||original
   const headline=b.headline===auto?(source?.name.slice(0,45)||original):b.headline
   return {...b,source_id:id,mode:id?'slides':'recording',headline}
 })
 const start=()=>act(()=>api("/content/projects",{key:key(),topic:brief.topic,headline:brief.headline,audience:brief.audience,aim:brief.aim,mode:brief.mode,source_id:brief.source_id||undefined}),r=>{
   close();go('content',r.project);notice("已提交制作，可在后台继续处理")
   void act(()=>track(r.job),undefined,'五个渠道的作品已生成')
 })
 return <Modal title="新建内容计划" onClose={close} large><form className="pad stack" onSubmit={e=>{e.preventDefault();void start()}}>
   <h3>选择主题</h3>
   <div className="grid3 brief-options">{data.topics.map((v:Row)=><button type="button" key={v.topic} aria-pressed={brief.topic===v.topic} onClick={()=>setBrief({...v,mode:brief.mode})}>
    <b>{v.headline}</b><span>{v.stage} · {v.concern}</span></button>)}</div>
   <p className="note">{brief.reason}</p>
   <label>制作讲义<select value={brief.source_id||''} onChange={e=>choose(e.target.value)}>
    <option value="">配套讲义和录播</option>
    {handouts.map(s=><option key={s.id} value={s.id}>{s.name} · 第 {s.revision} 版 · {s.location}</option>)}
   </select></label>
   <small>{brief.source_id?'将引用所选版本，横竖版视频均用本机配音。':'在数据中心添加同主题的课程讲义，索引完成后即可在这里选择。'}</small>
   <label>内容标题<input required maxLength={45} value={brief.headline} onChange={e=>change('headline',e.target.value)}/></label>
   <div className="grid2">
    <label>目标读者<input required maxLength={45} value={brief.audience} onChange={e=>change('audience',e.target.value)}/></label>
    <label>期望行动<input required maxLength={48} value={brief.aim} onChange={e=>change('aim',e.target.value)}/></label>
   </div>
   <label>视频来源<select disabled={!!brief.source_id} value={brief.mode} onChange={e=>change("mode",e.target.value)}><option value="recording">横版剪辑录播，竖版使用图卡配音</option><option value="slides">两种视频均用讲义图卡和本机配音</option></select></label>
   <div className="between wrap"><small>包含三篇图文、两条视频。使用本机资料编排。</small><Submit waiting={pending}>开始制作 <ArrowRight size={16}/></Submit></div>
  </form></Modal>
}
function Preview({selected,openTask}:{selected:Row;openTask:(id:string)=>void}){
 const {stamp,notice}=useDesk()
 const [version,setVersion]=useState(0)
 const {data:w,error}=useResource('/content/works/'+selected.id+(version?'?rev='+version:''),stamp)
 const [card,setCard]=useState(0)
 const [edit,setEdit]=useState<"card"|"article">()
 const [draft,setDraft]=useState({title:"",body:"",text:""})
 const [publish,setPublish]=useState(false)
 const [views,setViews]=useState(800)
 const {act,pending,track}=useAction()
 if(error)return <Failure message={error}/>
 if(!w)return <Busy/>
 const prev=w.revision!==w.current_revision
 const live=w.published_revision===w.revision
 const files=w.files.map((v:Row,i:number)=>({...v,url:'/api/content/works/'+w.id+'/media/'+w.revision+'/'+i}))
 const images=files.filter((f:Row)=>f.kind==='image')
 const video=files.find((f:Row)=>f.kind==='video')
 const captions=files.find((f:Row)=>f.kind==='captions')
 const openEdit=(which:"card"|"article")=>{setDraft({title:w.title,body:w.body,text:w.storyboard[card].text});setEdit(which)}
 const save=()=>act(async()=>{
   const payload=edit==='article'?{title:draft.title,body:draft.body}:{card,text:draft.text}
   const r=await api('/content/works/'+w.id+'/edit',{key:key(),revision:w.revision,...payload})
   setEdit(undefined);setVersion(0)
   await track(r.job)
 },undefined,"已保存新版本")
 const approve=()=>act(()=>api('/content/works/'+w.id+'/publish',{revision:w.revision,views}),r=>{
   setPublish(false);notice("模拟发布成功 · "+r.receipt)
   void track(r.job).catch(()=>notice('索引任务暂未完成，可到模型平台查看',true))
 })
 return <>
  <div className="pad stack preview">
   <div className="between wrap"><div className="row wrap"><Pill state={live?"published":prev?"old":"review"}>{live?"已发布":prev?"历史版本":"待审核"}</Pill>
    <select className="compact" aria-label="历史稿件" value={w.revision} onChange={e=>setVersion(Number(e.target.value))}>{w.history.map((r:Row)=><option key={r.revision} value={r.revision}>第 {r.revision} 版</option>)}</select>
    <small>{selected.engine}</small></div>
    <div className="row wrap">
     {!prev&&<button className="small" onClick={()=>openEdit("article")}><PencilLine size={14}/>修改文案</button>}
     {live?<button className="primary small" onClick={()=>go("admissions",w.id,"new")}>转入咨询 <ArrowRight size={14}/></button>:!prev&&<button className="primary small" onClick={()=>setPublish(true)}><Send size={14}/>审核发布</button>}
    </div>
   </div>
   <h2>{w.title}</h2>
   {live&&selected.traffic&&<div className="row wrap">
     <Pill state="good">发布后 7 天 · 模拟</Pill>
     <small>{selected.traffic.views} 次浏览 · {selected.traffic.qualified} 位有效咨询 · 每千次浏览 {selected.traffic.per_thousand??"—"} 位</small>
     <button className="link" onClick={()=>go("data","","money")}>查看归因 <ArrowRight size={14}/></button>
   </div>}
   <div className={'preview-grid '+(video?"video-preview":"")}>
    <div className="stack">
      {video?<video key={video.url} controls preload="metadata" src={video.url} poster={images[0]?.url}/>:<img className="hero-image" src={images[card].url} alt={w.storyboard[card].title}/>}
      <div className="row wrap download-links">
       <a className="button small" href={files[0].url+"?save=1"}><Download size={14}/>文稿</a>
       {video&&<><a className="button small" href={video.url+"?save=1"}><Video size={14}/>MP4</a><a className="button small" href={captions.url+'?save=1'}>字幕</a></>}
      </div>
    </div>
    <div><div className="article copy">{w.body}</div></div>
   </div>
   <div className="between wrap"><h3>{video?'分镜':'知识图卡'} · {card+1} / {w.storyboard.length}</h3>
    <div className="row"><a className="button small" href={images[card].url+'?save=1'}><Download size={14}/>原图</a>
     {!prev&&<button className="small" onClick={()=>openEdit('card')}><PencilLine size={14}/>改单张</button>}</div></div>
   <div className="thumbs">{images.map((v:Row,i:number)=><button key={v.url} aria-label={'图卡 '+(i+1)} aria-pressed={i===card} onClick={()=>setCard(i)}><img alt="" src={v.url}/><span>{i+1}</span></button>)}</div>
   <div className="stack caption"><b>{w.storyboard[card].title}</b><p>{w.storyboard[card].text}</p></div>
   <div className="row wrap"><small>引用资料</small>{w.evidence.map((e:Row)=><Pill key={e.kind+e.location}>{e.location} · 第 {e.revision} 版</Pill>)}</div>
  </div>
  {edit&&<Modal title={edit==='card'?'修改第 '+(card+1)+' 张图卡':'修改标题和正文'} onClose={()=>setEdit(undefined)}>
   <form className="pad stack" onSubmit={e=>{e.preventDefault();void save()}}>
    {edit==='card'?<><img className="edit-card" src={images[card].url} alt="当前图卡"/><label>图卡文字<textarea required rows={4} maxLength={120} value={draft.text} onChange={e=>setDraft({...draft,text:e.target.value})}/></label></>:
    <><label>标题<input required maxLength={60} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label>
    <label>正文<textarea required minLength={10} maxLength={2400} rows={12} value={draft.body} onChange={e=>setDraft({...draft,body:e.target.value})}/></label></>}
    {video&&<small>更新分镜后会用图卡与配音合成新版视频。</small>}
    <Submit waiting={pending}><Save size={16}/>另存新版本</Submit>
   </form></Modal>}
  {publish&&<Modal title="审核与模拟发布" onClose={()=>setPublish(false)}><div className="pad stack">
    <h3>{w.title}</h3><p>发布后，招生顾问可以在咨询中使用第 {w.revision} 版。不会向真实平台发送内容。</p>
    <label>模拟发布后 7 天浏览量<input type="number" min={0} max={2000000} value={views} onChange={e=>setViews(Number(e.target.value))}/></label>
    <Submit onClick={approve} waiting={pending}><Check size={16}/>确认模拟发布</Submit>
   </div></Modal>}
 </>
}

export function Content({data,openTask}:{data:Row;openTask:(id:string)=>void}){
 const {route,refresh}=useDesk()
 const [newProject,setNewProject]=useState(false)
 const [ch,setCh]=useState(route.tab||"red")
 const p=data.projects.find((x:Row)=>x.id===route.id)||data.projects[0]
 const outstanding=p&&['queued','running'].includes(p.state)
 useEffect(()=>{if(outstanding){const t=setInterval(refresh,4500);return()=>clearInterval(t)}},[outstanding,refresh])
 const w=p?.works.find((x:Row)=>x.channel===ch)||p?.works[0]
 return <>
  <Heading title="多渠道内容运营" desc="选择制作计划，查看各渠道的稿件、分镜与发布记录。"><button className="primary" onClick={()=>setNewProject(true)}><Plus size={17}/>新建内容计划</button></Heading>
  {p?<div className="split">
   <Panel title="制作计划" tools={<small>{data.projects.length} 份</small>}>
    <div className="list">{data.projects.map((v:Row)=><Item key={v.id} active={v.id===p.id} onClick={()=>go("content",v.id)}>
     <b>{v.headline}</b><small>{v.audience}</small><small>{time(v.created_at)} · {v.works.filter((a:Row)=>a.revision).length}/5 成品</small>
    </Item>)}</div>
    <div className="pad topline stack"><h3>选题依据</h3><p className="muted mini">{p.evidence.reason}</p><b>期望行动</b><p>{p.aim}</p>
    <button className="small" onClick={()=>openTask(p.job)}><ListVideo size={15}/>制作进度</button></div>
   </Panel>
   <Panel className="works"><Tabs options={data.channels} active={w.channel} select={setCh}/>
    {w.revision?<Preview key={w.id} selected={w} openTask={openTask}/>:outstanding?<Busy text="正在制作，成品会陆续显示"/>:<Failure message={p.error||"该渠道尚无成品"} retry={()=>openTask(p.job)}/>}
   </Panel></div>:<Panel><Empty>还没有制作计划<button onClick={()=>setNewProject(true)}>新建第一份计划</button></Empty></Panel>}
  {newProject&&<Brief data={data} close={()=>setNewProject(false)}/>}
 </>
}
