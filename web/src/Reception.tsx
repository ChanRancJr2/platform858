import {useEffect,useState,type FormEvent} from "react";
import {useService,type Send} from "./useService";
import "./workflow.css";
import "./reception.css";

type Contact={id:string;channel:"dm"|"wechat";when:string;owner?:string;revision:number};
type Receipt={number:string;cents:number;original?:string;when:string;paid:boolean;ready:boolean};
type Dispute={id:string;number:string;original:number;reported:number;complete:boolean;mine:boolean};
type Case={case:string;label:string;alias:string;net:number;contacts:Contact[];receipts:Receipt[];disputes:Dispute[];
  notes:{note:string;at:string;author:string}[];handler?:string;own:boolean;revision:number;offer?:string;
  linked:boolean;ready:boolean;removed:boolean;enrolled:boolean;sources:string[];attr_revision:number;
  attribute?:string;source?:string;channel?:string;proposal?:{id:string;reason:string;mine:boolean;source:string}};
type Desk={role:string;operator:string;items:Case[];csrf:string};
const labels:Record<string,string>={identified:"接触已关联",corrected_link:"已更正接触归属",consulted:"已登记人工咨询",noted:"已追加跟进",
  offered:"已发起交接，等待接手确认",transferred:"已接手",accept:"凭据已核实",reuse:"原凭据已核，金额不变",
  enrolled:"报名已核实",conflict:"同号异额，转另一人复核",retained:"保留原账",refunded:"退款已核实",
  sequence:"已留接触顺序，仍待判",channel:"已核到渠道，作品待核",pending:"多来源待判",unknown:"未知来源",confirmed:"唯一来源已确认",proposed:"来源变更待复核",
  attributed:"已补充唯一来源",reassigned:"已按复核结果调整来源"};
const date=(when:string)=>new Date(when).toLocaleString("zh-CN",{hour12:false,timeZone:"Asia/Shanghai"});
const money=(n:number)=>"¥"+(n/100).toFixed(2);
const root=(x:Case)=>"reception/"+x.case+"/";

function Reason({item:x,action,label,send,extra,revision,title}:{
  item:Case;action:string;label:string;send:Send;extra?:object;revision?:number;title?:string}){
  const [value,write]=useState("");
  return <form onSubmit={e=>{
    e.preventDefault();
    if(!value.trim())return;
    send(root(x)+action,{...extra,...(action==="resolve-conflict"?{}:{expected_revision:revision??x.revision}),reason:value});
  }}><label>{title??label+"依据"}<input required maxLength={180} value={value} onChange={e=>write(e.target.value)}/></label>
    <button disabled={!value.trim()} className="wf-primary">{label}</button></form>;
}

function Proofs({item:x,cash,send}:{item:Case;cash:boolean;send:Send}){
  function record(e:FormEvent<HTMLFormElement>,r:Receipt){
    e.preventDefault();
    const raw=String(new FormData(e.currentTarget).get("amount")??"");
    if(!/^[0-9]{1,8}(\.[0-9]{1,2})?$/.test(raw))return;
    const [unit,frac=""]=raw.split(".");
    const cents=Number(unit)*100+Number(frac.padEnd(2,"0"));
    if(cents>0)send(root(x)+"post",{number:r.number,cents});
  }
  return <>
    <div className="wf-heading"><h3>收退凭据</h3><span>净收款 {money(x.net)}</span></div>
    {!x.receipts.length&&<p>没有收到本期凭据。</p>}
    {x.receipts.map(r=><section className="rp-slip" key={r.number}>
      <div><b>{r.number}　{r.original?"退回原款 "+r.original:"分笔实收"}　{money(r.cents)}</b>
        <p>发生于 {date(r.when)} · {r.paid?"已核实":r.ready?"待核实":"等待原款"}</p></div>
      {cash&&r.ready&&<form onSubmit={e=>record(e,r)}><label>{r.number} 核对金额（元）
        <input required name="amount" defaultValue={(r.cents/100).toFixed(2)} inputMode="decimal"
         pattern="[0-9]{1,8}([.][0-9]{1,2})?" maxLength={11}/></label>
        <button className="wf-primary">{r.paid?"复核原号":r.original?"核实退款":"核实收款"} {r.number}</button>
      </form>}
    </section>)}
    {cash&&x.disputes.map(d=><div key={d.id} className="wf-brief">
      <b>{d.number}　原账 {money(d.original)}　另报 {money(d.reported)}</b>
      {d.complete?<p>已复核，保留原账。</p>:d.mine?<p className="wf-warn">请交另一位核款人员复核，未增加收款。</p>:
        <Reason item={x} action="resolve-conflict" label="驳回异额并保留原账" send={send} extra={{conflict:d.id}}/>}
    </div>)}
  </>;
}

function Sales({item:x,items,send}:{item:Case;items:Case[];send:Send}){
  const choices=items.filter(i=>i.alias===x.alias);
  const variants=x.sources.filter(s=>s!==x.source&&(x.attribute!=="channel"||s.split("-")[0]===x.channel));
  const [basis,setBasis]=useState(x.source||x.channel?"work":"");
  const [source,select]=useState("");
  return <>
    <div className="rp-metrics">
      <span>人工咨询<b>{x.revision?"已登记":"未登记"}</b></span>
      <span>报名确认<b>{x.enrolled?"已确认":"待核"}</b></span>
      <span>缴费报名<b>{x.enrolled&&x.net>0?1:0} 人</b></span>
    </div>
    <h3>接触与身份核对</h3>
    <p>同名不自动合并。核对正确信息后再关联，纠正接触记录不会挪动原账。</p>
    {!x.ready&&<p className="wf-warn">来源作品尚无已核实的模拟交付记录。</p>}
    {x.contacts.map((t,i)=><div className="rp-touch" key={t.id}>
      <div><b>{t.channel==="dm"?"私信":"加微信"}　{t.owner?"已关联 "+t.owner:"待核身份"}</b><p>{date(t.when)}</p></div>
      {x.ready&&t.owner!==x.label&&<form onSubmit={e=>{
        e.preventDefault();
        const data=new FormData(e.currentTarget);
        send("reception/"+String(data.get("case"))+"/links",{contact:t.id,
          expected_revision:t.revision,reason:data.get("reason")});
      }}>
        <label>第 {i+1} 次接触对象<select required defaultValue="" name="case">
          <option value="" disabled>请人工选择</option>
          {choices.filter(w=>!t.owner||w===x).map(w=><option key={w.case} value={w.case}>{w.label} · {w.alias}</option>)}
        </select></label>
        <label>第 {i+1} 次核对依据<input required maxLength={180} name="reason"/></label>
        <button>{t.owner?"更正归属":"关联接触"} {i+1}</button>
      </form>}
    </div>)}
    <h3>人工跟进</h3>
    {x.notes.map((n,i)=><div key={i} className="wf-brief"><b>{n.author}　登记于 {date(n.at)}</b><p>{n.note}</p></div>)}
    {!x.linked?<p className="wf-warn">接触身份尚未核齐。请先核对可能的误关联。</p>:
      !x.revision?<Reason item={x} action="consult" label="登记人工咨询" title="首次人工沟通记录" send={send}/>:<>
        <p>当前跟进人　{x.handler}　·　交接版 {x.revision}</p>
        {x.own&&<Reason item={x} action="note" label="追加跟进" send={send} title="跟进内容"/>}
        {x.removed&&!x.offer?<p className="wf-warn">原经办人已离组，等待主管重新分派。</p>:
          x.offer?x.own?<p>等待接手确认，仍可继续跟进。</p>:
            <Reason item={x} action="accept" label="确认接手" send={send} extra={{offer:x.offer}}/>:
          x.own&&<Reason item={x} action="offer" label="发起交接" send={send}/>}
      </>}
    <h3>报名和来源</h3>
    {!x.enrolled&&<Reason item={x} action="enroll" label="确认报名" send={send} revision={0}/>}
    <p>接触依据　{x.sources.join("、")||"无可核作品"}　·　当前归属　{x.source??(x.attribute?labels[x.attribute]:"待核定")}{x.attribute==="channel"&&" · "+x.channel}</p>
    {x.linked&&!x.attribute&&<Reason item={x} action="attribute" label="核定现有来源" send={send} revision={0}/>}
    {x.proposal?<div className="wf-brief"><p>拟改为 {x.proposal.source}　{x.proposal.reason}</p>
      {x.proposal.mine?<p>等待另一位获准人员复核。</p>:
        <Reason item={x} action="approve" label="复核并调整来源" send={send} revision={x.attr_revision} extra={{proposal:x.proposal.id}}/>}
      </div>:x.attribute&&variants.length>0&&<>
        <label>补证作品<select value={source} onChange={e=>select(e.target.value)}><option value="">核实后再选</option>
          {variants.map(s=><option key={s}>{s}</option>)}</select></label>
        {!x.source&&!x.channel&&<label>补证范围<select value={basis} onChange={e=>setBasis(e.target.value)}>
          <option value="">选择已核实的范围</option><option value="sequence">只有接触先后，继续待判</option>
          <option value="channel">仅核实到渠道</option><option value="work">唯一获客作品</option>
        </select></label>}
        {source&&basis&&<Reason item={x} action={x.source?"sources/propose":"sources/resolve"} label={x.source?"提交变更复核":basis==="sequence"?"记录先后顺序":basis==="channel"?"只归到渠道":"按唯一证据归属"}
          revision={x.attr_revision} extra={{source,basis}} send={send}/>}
      </>}
    <Proofs item={x} cash={false} send={send}/>
  </>;
}

export function Reception(){
  const {data,busy,pending,refresh,notice,send}=useService<Desk>("reception",labels);
  const [name,select]=useState("");
  const [filter,filterBy]=useState(false);
  const cash=data?.role==="cashier";
  const lead=data?.role==="coordinator";
  const title=cash?"核款与退款":lead?"离组交接":"招生接待";
  const items=data?.items.filter(x=>!filter||lead||(cash?x.receipts.some(t=>!t.paid)||x.disputes.some(d=>!d.complete):!x.revision||x.own||x.offer))??[];
  const x=items.find(v=>v.label===name)??items[0];
  useEffect(()=>{document.title=title+" · 858"},[title]);
  return <div className="wf rp">
    <header><div className="wf-wrap"><b>858 <span>信号与系统</span></b><small>本机演练 · MKT-01 合成数据</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div><h1>{title}</h1>
        <p>{data?.operator}　/　858 秋季班 · 北京时间</p></div>
        <button disabled={busy} onClick={refresh}>{pending?"查原操作":"刷新进度"}</button></div>
      <div role="status">{notice}</div>
      {data&&<fieldset disabled={busy||pending}><div className="wf-layout">
        <nav aria-label="接待名单"><h3>{lead?"待分派":"本期名单"} · {items.length}</h3>
          {!lead&&<button onClick={()=>filterBy(!filter)}>{filter?"全部记录":cash?"待核与争议":"待接待与跟进"}</button>}
          {items.map(v=><button key={v.case} aria-pressed={x===v} onClick={()=>select(v.label)}>
            <span><b>{v.label}　{v.alias}</b>{cash?v.receipts.length+" 笔凭据":v.handler??"待接待"}</span>
            <span>{lead?"离组":cash?money(v.net):v.enrolled?"已报名":"待核"}</span>
          </button>)}</nav>
        {x?<section key={JSON.stringify(x)} className="wf-panel">
          <div className="wf-heading"><h2>{x.label} · {x.alias}</h2>
            <span>{lead?"接待主管":cash?"按原号核款":"人工接待"}</span></div>
          {lead?<><p>原跟进人已离组，仅剩待接手事项。</p>
            {x.offer?<p>已分派，等待接手人确认。</p>:<Reason item={x} action="reassign" label="重新分派" send={send}/>}</>:
            cash?<Proofs item={x} cash send={send}/>:<Sales item={x} items={data.items} send={send}/>}
        </section>:<section className="wf-panel"><h2>当前没有待办</h2><p>可刷新查看最新记录。</p></section>}
      </div></fieldset>}
    </main>
  </div>;
}
