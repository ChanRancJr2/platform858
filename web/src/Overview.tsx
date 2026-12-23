import {useState} from 'react'
import {ArrowRight, ArrowUpRight, BookOpen, CheckCheck, ChevronRight, Hourglass, Layers3, Play, Sparkles} from 'lucide-react'
import {useDesk, go, labels, kinds, time, Pill, Table, Empty, Panel} from './core'
import type {Module,Row} from './core'
import {icons} from './navigation'

const summary:Record<Module,string>={
 content:"一次策划，制作五个渠道的图文和视频。",
 admissions:"接收咨询、推荐试听，跟进模拟报名。",
 data:"整理课程资料，核对班级和学情。",
 platform:"查找依据，查看调用明细与评测结果。",
 assessment:"设置组卷条件，逐点评阅并确认成绩。",
 tutor:"从失分步骤开始，分层提示和换题复练。"
}
const picture:Record<Module,string>={
 content:"#087866",admissions:"#3474b8",data:"#985f24",platform:"#715ead",assessment:"#317284",tutor:"#b95b42"
}
function Illustration({name}:{name:Module}){
 const ink=picture[name]
 const panel=(x:number,y:number,w:number,h:number)=> <rect x={x} y={y} width={w} height={h} rx="5" fill="white"/>
 const lines=(x:number,y:number,width:number,n:number)=>Array.from({length:n},(_,i)=>
  <path key={i} opacity={i===0?1:.38} d={'M'+x+' '+(y+i*8)+' h'+(i===n-1?width*.65:width)}/>)
 return <svg className="illustration" viewBox="0 0 152 112" fill="none" stroke={ink} strokeWidth="2.15" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
  <g opacity=".09" fill={ink} stroke="none"><circle cx="86" cy="57" r="43"/><ellipse cx="81" cy="92" rx="53" ry="5.5"/></g>
  <g opacity=".5" strokeWidth="1.7"><path d="M20 36h8m-4-4v8M124 15v12m-6-6h12M132 79h7m-3.5-3.5v7"/><circle cx="31" cy="81" r="2.5"/></g>
  {name==='content'?<>
   <g transform="rotate(-10 70 53)">{panel(41,19,52,68)}<path d="M51 31h26M51 39h18"/><rect x="51" y="48" width="32" height="27" rx="2" fill={ink} opacity=".16"/></g>
   <g transform="rotate(5 91 58)">{panel(69,38,50,45)}<path d="M78 73V48h32v25Z" fill={ink} opacity=".15"/><path d="M78 68l8-8 7 6 6-9 10 12"/><circle cx="86" cy="54" r="2.4"/></g>
   <circle cx="57" cy="75" r="15" fill={ink}/><path d="M54 69v12l9-6z" fill="white" stroke="white"/>
  </>:name==='admissions'?<>
   <path d="M42 24h50q9 0 9 9v25q0 9-9 9H62L47 79V67h-5q-9 0-9-9V33q0-9 9-9Z" fill="#fff"/>
   {lines(47,37,40,3)}
   <path d="M80 50h36q8 0 8 8v17q0 8-8 8h-2v10l-14-10H80q-8 0-8-8V58q0-8 8-8Z" fill={ink}/>
   <path d="M83 67h4m4-5v10m5-15v19m5-16v12m5-8v5m4-2h3" stroke="white" strokeWidth="2.7"/>
  </>:name==='data'?<>
   <path d="M38 35q0-12 32-12t32 12v40q0 12-32 12T38 75Z" fill="white"/>
   <ellipse cx="70" cy="35" rx="32" ry="12" fill={ink} fillOpacity=".17"/>
   <path d="M38 48q0 12 32 12t32-12M38 61q0 12 32 12t32-12"/><path d="M47 51h2m-2 13h2m-2 14h2"/>
   {panel(78,51,45,37)}<path strokeWidth="5" d="M88 79v-8m9 8V63m9 16V68m9 11V59"/>
  </>:name==='platform'?<>
   <path d="M46 28l60 11 11 36-62 12-20-33zM46 28l36 29 24-18M35 54l47 3-27 30m27-30 35 18" opacity=".8"/>
   {[[46,28],[106,39],[117,75],[55,87],[35,54]].map(([x,y])=><circle key={x} cx={x} cy={y} r="6" fill="#fff"/>)}
   <path d="M82 34l20 12v22L82 80 62 68V46z" fill="white"/><path d="M82 42l13 8v14l-13 8-13-8V50z" fill={ink} opacity=".28"/>
   <path d="M62 46l20 12 20-12M82 58v22"/>
  </>:name==='assessment'?<>
   <g transform="rotate(7 80 60)">{panel(52,18,54,70)}<path d="M63 34h32m-32 10h23m-23 10h28"/></g>
   {panel(39,31,54,60)}<path d="M48 45l3 3 5-6m-8 16 3 3 5-6m-8 16 3 3 5-6"/><path d="M63 46h20M63 59h20M63 72h13" opacity=".55"/>
   <circle cx="102" cy="76" r="16" fill={ink}/><path d="M94 75l6 6 10-11" stroke="white" strokeWidth="3"/>
  </>:<>
   <path d="M32 47q22-6 44 6 22-12 44-6v40q-24-7-44 5-20-12-44-5z" fill="white"/>
   <path d="M76 55v37m-34-34q13-2 24 4m-24 5q13-2 24 4m-24 5q13-2 19 2m26-16q11-6 23-4m-23 13q11-6 23-4m-23 13q11-6 19-5" opacity=".6"/>
   <path d="M75 13c1 14 7 20 21 22-14 2-20 7-21 21-2-14-8-19-22-21 14-2 20-8 22-22Z" fill={ink}/>
   <path d="M106 22v14m-7-7h14"/>
  </>}
 </svg>
}

const paths=[
 {name:"招生演示",items:[["data","导入资料"],["platform","检索依据"],["content","制作内容"],["admissions","接待咨询"],["data","核对报名"]]},
 {name:"教学演示",items:[["data","核对班级"],["assessment","组卷评阅"],["tutor","诊断复练"],["assessment","独立复测"],["data","学情快照"]]}
] as const

export function Overview({openTask}:{openTask:(id:string)=>void}){
 const {session}=useDesk()
 const [track,setTrack]=useState(0)
 const allowed=session.modules.map(m=>m.slug)
 const segments=paths[track].items.filter(([page])=>allowed.includes(page))
 return <>
   <div className="page-head home-title"><div><h1>工作台总览</h1><p>{session.year} 届信号与系统 · {session.modules.length} 个工作区</p></div>
   {allowed.length>2&&<div className="switch" aria-label="演示路线">{paths.map((path,i)=><button key={path.name} aria-pressed={i===track} onClick={()=>setTrack(i)}>{i===0?<Layers3 size={15}/>:<BookOpen size={15}/>}{path.name}</button>)}</div>}</div>
   {segments.length>0&&<div className="path-bar"><span><Play size={14} fill="currentColor"/>演示流程</span>
     <div className="path">{segments.map(([page,name],i)=><div key={i} className="row"><button onClick={()=>go(page,'',track===0&&i===4?'money':track===1&&i===4?'learning':'')}>{name}</button>{i<segments.length-1&&<ChevronRight size={14}/>}</div>)}</div>
   </div>}
   <div className="entries">{session.modules.map(({title,slug,ordinal})=>{
    const Icon=icons[slug]
    return <a className={'entry '+slug} href={'#'+slug} key={slug}><span className="entry-number"><Icon size={17}/> {String(ordinal).padStart(2,'0')}</span>
      <Illustration name={slug}/><h2>{labels[slug]}</h2><p>{summary[slug]}</p>
      <span className="entry-open">进入工作区 <ArrowRight size={16}/></span><span className="sr-only">{title}</span></a>
   })}</div>
   <Panel title="最近任务" tools={allowed.includes("platform")?<button className="link" onClick={()=>go("platform","","jobs")}>全部任务 <ArrowUpRight size={14}/></button>:null}>
    {session.jobs.length?<Table headers={["任务","工作区","进度","时间",""]}>{session.jobs.slice(0,5).map(item=><tr key={item.id}>
     <td><button className="plain" onClick={()=>openTask(item.id)}>{kinds[item.kind]||item.kind}</button></td>
     <td>{labels[item.module as Module]}</td><td><Pill state={item.state}/></td><td>{time(item.created_at)}</td>
     <td><button className="link" onClick={()=>openTask(item.id)}>查看 <ChevronRight size={15}/></button></td></tr>)}</Table>:<Empty>还没有任务，进入上方工作区开始操作。</Empty>}
   </Panel>
 </>
}
