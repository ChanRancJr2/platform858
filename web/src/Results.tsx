import {useEffect,useState,type FormEvent} from "react";
import {useService,type Send} from "./useService";
import "./workflow.css";
import "./results.css";

type Amount={people:number;paid:number;refunded:number;net:number};
type Summary={total:Amount;channels:Record<string,Amount>;works:Record<string,Amount>;contacts:number;reached:number;
  converted:number;consulted:number;delivered:number};
type WindowRow={counts?:number[];states:string[];cost_known:boolean};
type Frame={step:string;at:string;subjects:{label:string;start?:string;through?:string}[];
  cumulative:({count?:number;hours:number}|null)[];windows:Record<string,WindowRow>};
type Review={revision:number;can_advance:boolean;frames:Frame[];last_valid?:string;idea_revision:number;
  idea?:{hypothesis:string;audience:string;variable:string};submitted:boolean;choice?:string};
type Board={group:string;metric:string;role:string;csrf:string;current:boolean;export:boolean;gaps:string[];
  first:string;after:string;cutoff:string;download?:string;review:Review;
  rows:{revision:number;summary:Summary;record_end:string;built_at:string}[]};
const roles:Record<string,string>={analyst:"数据专员",director:"经营负责人",editor:"内容编辑"};
const labels:Record<string,string>={frozen:"对账版已封存",unchanged:"核对一致，沿用原版",prepared:"已登记导出用途，可下载",
  advanced:"已换入下一组合成回执",hypothesis:"假设已保存",proposed:"选题已提交",chosen:"下一轮方向已交编辑"};
const gaps:Record<string,string>={delivery:"交付回执",ledger:"收退凭据",attribution:"来源判定",identity:"身份核对",conflict:"争议复核"};
const names:Record<string,string>={XHS:"小红书",WX:"公众号",ZH:"知乎",BL:"哔哩哔哩",DY:"抖音",pending:"多来源待判",unknown:"未知"};
const stages:Record<string,string>={unconfirmed:"回执待核",initial:"首日初看",missing:"三日数据待补",stale:"汇总已过期",extension:"独立补数演练"};
const states:Record<string,string>={unconfirmed:"发布待核",ready:"已齐",stale:"已过期",incomplete:"待补数",waiting:"未到期"};
const money=(n:number)=>(n/100).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
const time=(s:string)=>new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
const short=(s:string)=>new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});

function Breakdown({item:s,works=false}:{item:Summary;works?:boolean}){
  const amount=(key:string,name:string,row:Amount)=><tr key={key}>
    <th scope="row">{name}</th><td>{row.people}</td><td>{money(row.paid)}</td>
    <td>{money(row.refunded)}</td><td>{money(row.net)}</td></tr>;
  return <div className="res-scroll" tabIndex={0} role="region" aria-label={works?"作品收退":"渠道收退"}>
    <table><caption>{works?"作品":"渠道"}收退 · 元</caption>
      <thead><tr><th>{works?"作品":"获客归属"}</th><th>缴费人数</th><th>实收</th><th>退款</th><th>净收款</th></tr></thead>
      <tbody>{works?Object.keys(s.works).sort().map(k=>amount(k,k,s.works[k])):
        Object.keys(names).map(k=>amount(k,names[k],s.channels[k]))}</tbody>
      {!works&&<tfoot>{amount("total","机构合计",s.total)}</tfoot>}
    </table></div>;
}

function Income({data:d,send}:{data:Board;send:Send}){
  const [rev,select]=useState(0);
  const current=d.rows.length;
  const row=d.rows[(rev||current)-1];
  const s=row?.summary;
  const analyst=d.role==="analyst";
  const latest=!!row&&row.revision===current&&d.current;
  return <section className="wf-panel">
    <div className="wf-heading"><h2>招生对账</h2><span>{d.group} · 口径 0.2</span></div>
    <p>接触期 {time(d.first)} 至 {time(d.after)} 前　·　观察至 {time(d.cutoff)} 前</p>
    {d.gaps.length>0&&<p className="wf-warn">待补齐　{d.gaps.map(k=>gaps[k]).join("、")}。由对应岗位核实后再对账。</p>}
    {!row?<p className="wf-brief">还没有封存的招生汇总。</p>:<>
      <div className="res-version"><label>对账版本<select value={rev} onChange={e=>select(Number(e.target.value))}>
        <option value={0}>最新 · 第 {current} 版</option>
        {d.rows.slice(0,-1).map(r=><option value={r.revision} key={r.revision}>第 {r.revision} 版 · {time(r.built_at)}</option>)}
      </select></label><p>记录截止 {time(row.record_end)}<br/>制表时间 {time(row.built_at)}</p></div>
      {!latest&&<p className="wf-warn">{row.revision===current?"来源有变化，请等候重新对账。":"正在查看历史版本。"}</p>}
      <div className="res-metrics">
        <div className="res-total">净收款<b>¥{money(s.total.net)}</b><span>已核实 {s.delivered} 件交付</span></div>
        <div>缴费报名<b>{s.total.people} 人</b><span>已确认且未全退</span></div>
        <div>人工咨询<b>{s.consulted} 人</b><span>接触 {s.contacts} 次 · {s.reached} 人</span></div>
        <div>咨询转报名<b>{s.consulted?(s.converted*100/s.consulted).toFixed(1)+"%":"暂无"}</b>
          <span>{s.converted} / {s.consulted} 人</span></div>
      </div>
      <Breakdown item={s}/>
      <p>全退保留两笔流水。待判和未知各计一次，后续补证只调整归属。</p>
      <details><summary>核对作品明细 · 已含在渠道内</summary>
        <p>只核实到渠道的款项不拆给作品。两张表不能相加。</p>
        <Breakdown item={s} works/></details>
    </>}
    <div className="wf-actions">
      {analyst&&<button className="wf-primary" disabled={d.gaps.length>0||!!rev||latest}
        onClick={()=>send("results/snapshots",{expected_revision:current})}>{current?"重新对账":"核对并封存"}</button>}
      {latest&&d.export&&<button onClick={()=>send("results/exports",{expected_revision:current,
        purpose:"reconcile",scope:"channel_summary"})}>登记汇总导出</button>}
      {latest&&d.download&&d.export&&<a href={"/api/v1/results/exports/"+d.download} download>下载渠道汇总 CSV</a>}
    </div>
  </section>;
}

function Comparison({frame:f}:{frame:Frame}){
  return <>
    <p>观察时刻 {time(f.at)}　·　费用未知，暂不计算获客成本。</p>
    {f.step==="extension"&&<p className="wf-warn">以下为独立补数演练。DY-B 三日新样本仅用于验证流程，不回填首日样例。</p>}
    <div className="res-windows">{f.subjects.map((s,i)=>{
      const r=f.cumulative[i];
      return <div key={s.label}><h3>{s.label}</h3>
        <p>{s.start?"发布于 "+short(s.start):"发布时间待核"}<br/>{s.through?"数据至 "+short(s.through):"等待匹配回执"}</p>
        <b>{r?.count!=null?"累计 "+r.hours+" 小时 · "+r.count+" 人":"累计待核"}</b></div>;
    })}</div>
    {["24","72"].map(h=>{
      const r=f.windows[h];
      return <div className="res-line" key={h}>
        <span>首 {h} 小时{h==="24"?" · 初看":" · 复核"}</span>
        {r.counts?<b>DY-A {r.counts[0]} 人　/　DY-B {r.counts[1]} 人</b>:
          <span>DY-A {states[r.states[0]]}　/　DY-B {states[r.states[1]]}</span>}
        {f.subjects.every(s=>!!s.start)&&<small>{f.subjects.map(s=>s.label+"　"+short(s.start!)+" 至 "+
          short(new Date(Date.parse(s.start!)+Number(h)*3600000).toISOString())+" 前").join("　 · 　")}</small>}
      </div>;
    })}
  </>;
}

function Topic({data,send}:{data:Board;send:Send}){
  const r=data.review;
  const f=r.frames.at(-1);
  const proposal={expected_revision:r.revision,idea_revision:r.idea_revision};
  const ready=!!f?.windows["72"].counts;
  function idea(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    send("results/review/idea",{...Object.fromEntries(new FormData(e.currentTarget)),...proposal});
  }
  return <section className="wf-panel">
    <div className="wf-heading"><h2>等时长复盘</h2><span>MKT-REV-01 · 独立演练组</span></div>
    {f?<><h3>{stages[f.step]}</h3><Comparison frame={f}/></>:<p className="wf-brief">等候数据专员接收模拟发布回执。</p>}
    <p>最后有效初看　{r.last_valid?time(r.last_valid):"暂无"}</p>
    <p>只比较同一发布时长内的去重人工咨询。首日包含在三日内。日期与受众可能不同，不能推断收入增量或因果关系。</p>
    {data.role==="analyst"&&r.can_advance&&<div className="wf-actions">
      <button className="wf-primary" onClick={()=>send("results/review/advance",{expected_revision:r.revision})}>
        {r.revision===4?"载入独立补数样例":"核对下一批回执"}</button></div>}
    {r.frames.length>1&&<details><summary>查看之前的观察结果</summary>
      {r.frames.slice(0,-1).reverse().map(t=><section key={t.step}><h3>{stages[t.step]}</h3><Comparison frame={t}/></section>)}
    </details>}
    <h3>下轮选题</h3>
    {r.idea&&<div className="wf-brief"><b>{r.idea.hypothesis}</b>
      <p>受众　{r.idea.audience}　·　变量　{r.idea.variable}</p></div>}
    {r.choice?<p className="wf-note">负责人已定方向　{r.choice}</p>:r.submitted?
      data.role==="director"?<form onSubmit={e=>{e.preventDefault();send("results/review/choose",
        {...proposal,direction:new FormData(e.currentTarget).get("direction")})}}>
        <label>下一轮方向<input required name="direction" maxLength={180}/></label>
        <button className="wf-primary">确认选题方向</button></form>:<p>等待负责人确认方向。</p>:
      data.role==="editor"&&f?.windows["24"].counts?<><form onSubmit={idea} key={r.idea_revision}>
        <div className="wf-pair">
          <label>目标受众<input required name="audience" maxLength={180} defaultValue={r.idea?.audience}/></label>
          <label>单一变量<input required name="variable" maxLength={180} defaultValue={r.idea?.variable}/></label>
        </div>
        <label>待验证假设<input required name="hypothesis" maxLength={180} defaultValue={r.idea?.hypothesis}/></label>
        <button>保存假设</button></form>
        {r.idea&&<div className="wf-actions"><button disabled={!ready} className="wf-primary"
           onClick={()=>send("results/review/submit",proposal)}>提交已保存的选题</button></div>}</>:
      <p>{data.role==="editor"?"等待有效首日汇总。":"由内容编辑记录假设。"}</p>}
    {!ready&&<p className="wf-warn">双方 72 小时数据齐备且仍有效后，方可提交选题。</p>}
  </section>;
}

export function Results(){
  const {data,busy,pending,refresh,notice,send}=useService<Board>("results",labels);
  const [tab,show]=useState("income");
  useEffect(()=>{document.title="经营复盘 · 858"},[]);
  return <div className="wf res">
    <header><div className="wf-wrap"><b>858 <span>信号与系统</span></b><small>本机演练 · 仅合成数据</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div><h1>经营复盘</h1><p>{data&&roles[data.role]}　/　858 秋季班 · 北京时间</p></div>
        <div className="wf-links">{data?.role==="editor"&&<a href="/workflow-lab">营销工作台</a>}
        <button disabled={busy} onClick={refresh}>{pending?"查原操作":"刷新数据"}</button></div></div>
      <div role="status">{notice}</div>
      {data&&<fieldset disabled={pending||busy}>
        <div className="res-tabs"><button aria-pressed={tab==="income"} onClick={()=>show("income")}>招生对账</button>
          <button aria-pressed={tab==="review"} onClick={()=>show("review")}>等时长复盘</button></div>
        {tab==="income"?<Income data={data} send={send}/>:<Topic data={data} send={send}/>}
      </fieldset>}
    </main>
  </div>;
}
