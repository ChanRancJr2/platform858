import {useEffect, useRef, useState} from 'react'
import {ArrowRight, ArrowUpFromLine, CalendarPlus, CheckCheck, ChevronDown, FileText, Headphones, MessageCircleMore, Mic, Paperclip, Plus, Send, UserRound, Wallet} from 'lucide-react'
import {api,Busy,Empty,Failure,go,Heading,Item,key,Material,Modal,money,Panel,Pill,Submit,time,upload,useAction,useDesk,useResource} from './core'
import type {Row} from './core'

function NewChat({data,work,close}:{data:Row;work?:string;close:()=>void}){
 const [person,setPerson]=useState("体验学员 "+String(data.threads.length+1).padStart(2,'0'))
 const [source,setSource]=useState(work||data.works[0]?.id||"unknown")
 const {act,pending}=useAction()
 const open=()=>act(()=>api('/admissions/threads',{person,...(['referral','unknown'].includes(source)?{channel:source}:{work:source})}),r=>{go('admissions',r.id);close()})
 return <Modal title="新建模拟咨询" onClose={close}><form className="pad stack" onSubmit={e=>{e.preventDefault();void open()}}>
   <label>模拟学员昵称<input autoFocus required maxLength={42} value={person} onChange={e=>setPerson(e.target.value)}/></label>
   <label>咨询来源<select value={source} onChange={e=>setSource(e.target.value)}>
    {data.works.map((w:Row)=><option key={w.id} value={w.id}>{data.channels[w.channel]} · {w.title} · V{w.published_revision}</option>)}
    <option value="referral">同学转介绍</option><option value="unknown">其他来源</option>
   </select></label>
   <small>同一届的同名学员会继续原会话。这里使用模拟微信通道，消息仅保存在本机。</small>
   <Submit waiting={pending}>进入咨询 <ArrowRight size={16}/></Submit>
  </form></Modal>
}

function Payment({order,data}:{order:Row;data:Row}){
 const {act,pending}=useAction()
 const [action,setAction]=useState("")
 const offer=data.offers.find((v:Row)=>v.code===order.group_code)
 const [price,setPrice]=useState(offer?.price??0)
 const [original,setOriginal]=useState("")
 const [nonce,setNonce]=useState(key)
 const sources=order.ledger.filter((v:Row)=>!v.refund_of)
 const start=(what:string)=>{setAction(what);setNonce(key());setOriginal(sources[0]?.id??"");setPrice(what==="refund"?Math.min(100,order.net/100):offer?.price)}
 const settle=()=>act(()=>api('/admissions/bookings/'+order.id+'/settle',{key:nonce,cents:Math.round(price*100),refund_of:action==="refund"?original:null}),()=>setAction(""),action==="refund"?"已登记模拟退款":"已核对模拟款项")
 return <div className="stack">
  <div><b>{offer?.name} · 已报名</b><p className="muted">实收 {money(order.net)}</p></div>
  {order.ledger.map((entry:Row)=><div key={entry.id} className="between mini"><span>{entry.refund_of?"退款":"核款"} · {entry.id.slice(-5)}</span><b>{entry.refund_of?"−":"+"}{money(entry.amount)}</b></div>)}
  <div className="row wrap"><button className="ghost small" onClick={()=>start("income")}><Wallet size={14}/>模拟核款</button>{order.net>0&&<button className="small" onClick={()=>start("refund")}>退款</button>}</div>
  {action&&<Modal title={action==="refund"?"登记模拟退款":"模拟核款"} onClose={()=>setAction("")}><form className="pad stack" onSubmit={e=>{e.preventDefault();void settle()}}>
    <b>{order.cohort} 届 · {offer?.name}</b>
    {action==="refund"&&<label>原始凭据<select value={original} onChange={e=>setOriginal(e.target.value)}>{sources.map((v:Row)=><option key={v.id} value={v.id}>{v.id.slice(-8)} · {money(v.amount)}</option>)}</select></label>}
    <label>金额（元）<input type="number" required min={0.01} max={10000} step={.01} value={price} onChange={e=>setPrice(Number(e.target.value))}/></label>
    <p className="note">仅用于演示对账，不会发生资金转移。</p><Submit waiting={pending}>确认登记</Submit></form></Modal>}
 </div>
}

function Dialogue({data,id}:{data:Row;id:string}){
 const {stamp,notice,refresh,role}=useDesk()
 const {data:t,error,refresh:reload}=useResource('/admissions/threads/'+id,stamp)
 const [text,setText]=useState("")
 const [pending,setPending]=useState(0)
 const [next,setNext]=useState(false)
 const [shown,setShown]=useState("")
 const [file,setFile]=useState<File>()
 const viewport=useRef<HTMLDivElement>(null)
 const field=useRef<HTMLInputElement>(null)
 const {act,track,pending:booking}=useAction()
 useEffect(()=>{if(viewport.current)viewport.current.scrollTop=viewport.current.scrollHeight},[t?.messages.length,t?.replies.length,pending])
 if(error)return <Failure message={error} retry={reload}/>
 if(!t)return <Busy/>
 const send=async(message?:string,audio?:string)=>{
   if(!audio&&!message?.trim()&&!file)return
   setPending(n=>n+1)
   try{
    if(file&&!audio)audio=await upload(file,"asr")
    const reply=await api('/admissions/threads/'+id+'/messages',{key:key(),...(audio?{audio}:{message}),next_day:next})
    setFile(undefined);setText("");setNext(false);reload()
    await track(reply.job)
   }catch(e){notice((e as Error).message,true)}
   finally{setPending(n=>n-1);reload();refresh()}
 }
 const examples=[
  '我在职备考，平时只有晚上能学，先看看试听和一周安排。',
  '试听听懂了，但是自己做不出来。',
  '推导中间会卡住。比较一下各班学费、批改次数和答疑。',
  '确认报名 2027 届基础班。'
 ]
 const f=t.facts
 const order=t.bookings[0]
 const book=()=>act(()=>api('/admissions/threads/'+id+'/book',{}),undefined,"模拟报名确认成功")
 const source=data.channels[t.channel]||({referral:'转介绍',unknown:'其他来源'} as Row)[t.channel]
 return <div className="chat-body">
  <section className="chat">
   <div className="panel-head"><h2>{t.person}</h2><small>{source} · {t.cohort} 届</small></div>
   <div className="thread" ref={viewport} aria-label="对话记录">
     {!t.messages.length&&<Empty>用下方示例或自己的消息开始模拟咨询。</Empty>}
     {t.messages.map((m:Row)=>{
       const reply=t.replies.find((v:Row)=>v.through===m.seq)
       return <div key={m.seq}>
        <div className="chat-time">{time(m.at)}</div>
        <div className="bubble from"><div>{m.kind==='voice'&&<audio controls preload="none" src={'/api/admissions/threads/'+id+'/audio/'+m.seq}/>}<span>{m.content??'语音转写中…'}</span></div></div>
        {reply&&<div className="bubble bot"><img src="/mark.svg" alt="顾问" width="28"/><div>
         <p>{reply.body}</p>
         {reply.attachments.map((a:Row)=><button className="attachment" key={a.id} onClick={()=>setShown(a.id)}>{a.kind==='video'?<Headphones size={15}/>:<FileText size={15}/>}{a.name}</button>)}
         <small className="receipt" title={reply.receipt}><CheckCheck size={13}/>已模拟送达 · {reply.receipt.slice(-7)}</small>
         {reply.tools?.length>0&&<details className="model-info"><summary>回复依据</summary>
          {reply.facts.case_count>0&&<p>参考同类咨询 {reply.facts.case_count} 段</p>}
          {reply.tools.map((source:Row,i:number)=><p key={i}>{source.type} {source.tool==='lookup_price'?'· 核对当期班型':''}{source.adopted!=null?(source.adopted?' · 已采用':' · 使用核验原文'):''} {source.id?.slice(0,8)}
           {source.matches?.map((m:Row)=><span key={m.id}> · {m.outcome==='won'?'成交':m.outcome==='lost'?'未成交':'待确认'} {Number(m.score).toFixed(2)}</span>)}
          </p>)}
         </details>}
        </div></div>}
       </div>
     })}
     {pending>0&&<div className="typing"><i className="dot"/>正在整理回复…</div>}
   </div>
   <div className="composer">
    <div className="row wrap chips">{['时间与试听','试听后追问','班型对比','确认报名'].map((name,i)=><button key={i} className="small" onClick={()=>{setFile(undefined);setText(examples[i])}}>{name}</button>)}</div>
    <textarea rows={2} aria-label="模拟学员消息" maxLength={450} placeholder="输入模拟学员消息，按 Enter 发送" value={file?'已选语音 · '+file.name:text} readOnly={!!file} onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();void send(text)}}} onChange={e=>setText(e.target.value)}/>
    <div className="between wrap">
     <div className="row wrap tools">
      <button className="plain" onClick={()=>void send(undefined,"samples/inquiry.wav")}><Mic size={15}/>示例语音</button>
      <input hidden ref={field} type="file" accept="audio/wav,.wav" onChange={e=>{setFile(e.target.files?.[0]);e.target.value=""}}/>
      <button className="plain" onClick={()=>file?setFile(undefined):field.current?.click()}><Paperclip size={14}/>{file?"取消附件":"WAV"}</button>
      <label className="check mini"><input type="checkbox" checked={next} onChange={e=>setNext(e.target.checked)}/>次日发送</label>
     </div>
     <Submit disabled={!file&&!text.trim()} onClick={()=>void send(text)}>发送 <Send size={14}/></Submit>
    </div>
   </div>
  </section>
  <div className="profile-pane stack">
   <h3>咨询进度</h3><div><Pill state={order?'good':f.ready?'new':'running'}>{order?'已报名':f.ready?'待确认报名':t.latest?'跟进中':'待接待'}</Pill></div>
   <dl>{Object.entries({来源:source,状态:f.employment,时间:f.available,基础:f.level,预算:f.budget?money(f.budget*100):'',顾虑:f.concern,卡点:f.obstacle} as Row).map(([name,value])=><div key={name}><dt>{name}</dt><dd>{value||"待了解"}</dd></div>)}</dl>
   {order?<Payment key={order.id} order={order} data={data}/>:f.ready&&<Submit waiting={booking} onClick={book}>确认模拟报名</Submit>}
   {order&&role==='admin'&&<button className="link" onClick={()=>go('data','','money')}>查看对账 <ArrowRight size={14}/></button>}
   <div className="topline stack offer-list"><h3>当期班型</h3>{data.offers.map((o:Row)=><div className="between mini" key={o.code}><span>{o.name}</span><b>{money(o.price_cents)}</b></div>)}</div>
  </div>
  {shown&&<Material id={shown} close={()=>setShown("")}/>}
 </div>
}

export function Admissions({data}:{data:Row;openTask:(id:string)=>void}){
 const {route}=useDesk()
 const [adding,setAdding]=useState(route.tab==="new")
 const selected=route.tab==='new'?data.threads[0]?.id:route.id||data.threads[0]?.id
 return <>
  <Heading title="微信 AI 招生顾问" desc="模拟微信通道 · 学员消息、课程资料与报名回执均保存在本机。"><button className="primary" onClick={()=>setAdding(true)}><Plus size={17}/>新建咨询</button></Heading>
  <div className="chat-grid"><Panel title="会话" tools={<small>{data.threads.length} 位学员</small>}>
    <div className="list">{data.threads.map((t:Row)=><Item key={t.id} active={selected===t.id} onClick={()=>go('admissions',t.id)}>
      <b className="truncate">{t.person}</b><small className="truncate">{t.preview??'待接待'}</small>
      <small>{time(t.last_at||t.opened_at)} · {t.confirmed_at?'已报名':t.latest>t.answered?'待回复':'咨询中'}</small>
    </Item>)}</div>
   </Panel>
   <Panel>{selected?<Dialogue key={selected} data={data} id={selected}/>:<Empty>点击新建咨询开始接待。</Empty>}</Panel>
  </div>
  {adding&&<NewChat data={data} close={()=>setAdding(false)} work={route.tab==="new"?route.id:undefined}/>}
 </>
}
