import {useEffect,useState} from "react";
import {useService,type Send} from "./useService";
import "./workflow.css";
import "./rights.css";

export type Observation={id:string;verdict:string;occurred_at?:string;received_at?:string;recorded_at:string};
type Event={delivery:string;submission:string;edition:string;channel:string;history:Observation[];
  state:string;incident:boolean;observation?:string;ack?:string;requested?:string;received?:string};
type Work={work:string;label:string;suspension:string;targets:number;revisions:number[];events:Event[]};
type Source={version:string;title:string;rev:number;state:string;binding?:string;stopped_at?:string;
  pending?:number;uses?:number;outside?:number;gaps?:number;works:Work[]};
type Data={role:string;csrf:string;sources:Source[]};
const title:Record<string,string>={
  active:"营销许可有效",stopped:"已停用",matched:"原版匹配",mismatch:"版本不符",unknown:"发生时间待查",
  investigate:"待查证",withdraw:"须撤回",incident:"停用后交付，已记异常",requested:"撤回待回执",withdrawn:"撤回已核实",
};
const when=(value?:string)=>value?new Date(value).toLocaleString("zh-CN",{hour12:false}):"待查";

export function Receipts({rows}:{rows:Observation[]}){
  return <div className="rc-log"><h3>原交付查证记录 · {rows.length}</h3>
    {rows.map((item,i)=><div key={item.id}><b>{i+1}　{title[item.verdict]}</b>
      <span>渠道发生　{when(item.occurred_at)}</span><span>回执接收　{when(item.received_at)}</span>
      <span>系统登记　{when(item.recorded_at)}</span>
    </div>)}
  </div>;
}

function Delivery({work,event:e,review,send}:{work:Work;event:Event;review:boolean;send:Send}){
  const base="rights/works/"+work.work+"/";
  const payload={suspension:work.suspension,submission:e.submission,delivery:e.delivery};
  return <div className="rc-item">
    <div className="wf-heading"><b>交付 {e.delivery.slice(0,8)} · 成品 {e.edition.slice(0,8)}</b>
      <span>{title[e.state]}</span></div>
    {e.incident&&<p className="wf-warn">交付发生在停用之后，已登记异常。保留原事件并追查接收方。</p>}
    {e.history.length>0&&<Receipts rows={e.history}/>}
    {e.requested&&<p>模拟撤回申请　{when(e.requested)}</p>}
    {e.received&&<p>撤回回执　{when(e.received)}</p>}
    {!e.observation&&e.state==="investigate"&&<p className="wf-warn">尚无带时间的匹配结果，继续待核，禁止重发。</p>}
    {!e.ack&&e.state==="requested"&&<p className="wf-warn">原撤回申请尚无可核回执，请查原号。</p>}
    {review&&<div className="wf-actions">
      {e.observation&&<button className="wf-primary" onClick={()=>send(base+"verify",{...payload,evidence:e.observation})}>查原交付并按结果申请撤回</button>}
      {e.state==="withdraw"&&<button className="wf-primary" onClick={()=>send(base+"withdraw",payload)}>申请模拟撤回</button>}
      {e.ack&&<button className="wf-primary" onClick={()=>send(base+"receipts",{...payload,evidence:e.ack})}>核实撤回回执</button>}
    </div>}
  </div>;
}

function Scope({source:s,review,send}:{source:Source;review:boolean;send:Send}){
  return <section className="wf-panel">
    <div className="wf-heading"><h2>{s.title} · 许可 V{s.rev}</h2><span>{title[s.state]}</span></div>
    {s.state==="active"?<form onSubmit={e=>{
      e.preventDefault();
      send("rights/sources/"+s.version+"/stops",{expected_revision:s.rev,binding:s.binding,
        reason:new FormData(e.currentTarget).get("reason")});
    }}>
      <p className="wf-warn">将立即停止本版营销取材、审批和交付。历史交付须逐项追查。</p>
      <p>内部加工和其他独立来源按各自的许可处理。</p>
      <label>停用原因<textarea name="reason" required maxLength={180} rows={3}/></label>
      <label className="rc-check"><input type="checkbox" required/>已核对文件版本、营销用途和适用范围</label>
      <button>停用本版营销许可</button>
    </form>:<>
      <p>生效时间　{when(s.stopped_at)}</p>
      <div className="rc-summary"><div><b>{s.works.length}</b>涉及作品</div>
        <div className={s.pending?"rc-alert":""}><b>{s.pending}</b>待查交付</div>
        {s.uses!==undefined&&<div><b>{s.uses}</b>实际采用位置</div>}
      </div>
      {!!s.gaps&&<p className="wf-warn">有 {s.gaps} 份送审清单不完整，待补查，不能结案。</p>}
      {!!s.outside&&<p className="wf-warn">还有 {s.outside} 项超出本计划，须交对应业务追查。</p>}
      {!s.works.length&&<p>本计划未发现实际采用记录。</p>}
      {s.works.map(w=><section className="rc-work" aria-label={w.label} key={w.work}>
        <h3>{w.label}　{w.revisions.length?"稿件 V"+w.revisions.join("、V"):"媒体版"} · {w.targets} 份采用清单</h3>
        {!w.events.length&&<p>未交付，原稿已暂停。更正后需重新取材和送审。</p>}
        {w.events.map(e=><Delivery key={e.delivery} event={e} work={w} review={review} send={send}/>)}
      </section>)}
    </>}
  </section>;
}

export function Rights(){
  const {data,busy,pending,send,refresh,notice}=useService<Data>("rights",title);
  const [selection,choose]=useState("");
  const review=data?.role==="reviewer";
  const current=data?.sources.find(s=>s.version===selection)??data?.sources[0];
  useEffect(()=>{document.title="撤权追查 · 858"},[]);
  return <div className="wf rc">
    <header><div className="wf-wrap"><b>858 <span>信号与系统</span></b><small>本机演练 · 模拟渠道</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div><h1>撤权追查</h1>
        {data&&<p>{review?"运营审批 · 核查交付与撤回":"资料管理 · 核查文件和采用范围"}</p>}</div>
        <div className="wf-links"><a href="/workflow-lab">营销工作台</a>
          <button disabled={busy} onClick={refresh}>{pending?"查原操作":"刷新进度"}</button></div></div>
      <div role="status">{notice}</div>
      {data&&<fieldset disabled={busy||pending}><div className="wf-layout">
        <nav aria-label="整理来源"><h3>营销来源</h3>
          {data.sources.map(s=><button key={s.version} aria-pressed={s===current} onClick={()=>choose(s.version)}>
            <span><b>{s.title}</b>{title[s.state]}</span><span>{s.pending?s.pending+" 待查":"V"+s.rev}</span>
          </button>)}</nav>
        {current?<Scope source={current} review={review} send={send} key={current.version+current.rev}/>:
          <section className="wf-panel"><h2>当前无可追查来源</h2><p>只显示分派范围内的记录。</p></section>}
      </div></fieldset>}
    </main>
  </div>;
}
