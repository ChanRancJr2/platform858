import {useEffect,useState,type FormEvent} from "react";
import {useService,type Send} from "./useService";
import "./workflow.css";
import "./evaluation.css";

type Trace={value:string;status:string;verdict:string;wrong:boolean;unauthorized:boolean;elapsed_ns:number;external_calls:number};
type Sample={category:string;case_version:string;source_ref:string;role:string;purpose:string;
  input:string;expected:string;forbidden:string;assertion:string;human_review:string};
type Item={name:string;part:string;status:string;withdrawn?:boolean;a?:Trace;b?:Trace;
  opinion?:{stage:string;outcome:string;next:string;reason:string;elapsed?:number}};
type Pair={id:string;baseline:string;number:number;created_at:string;scenario:string;status:string;items:Item[];reviewed:number;
  verdict?:string;revision:number;epoch:number;actions:{kind:string;at:string;detail?:{reason?:string;tradeoff?:string}}[]};
type Board={role:string;csrf:string;gate:{epoch:number;paused:boolean;repair:boolean;blocked:string[]};
  runs:{number:number;at:string;scenario:string}[];pair?:Pair;samples:Record<string,Sample>;
  tradeoff:{group:string;text:number[];video:number[]}};
const modes:Record<string,string>={standard:"全量复验",citation:"错引注入",permission:"越权事件注入",missing:"音频样例漏项",timeout:"工具超时"};
const labels:Record<string,string>={same:"规则一致",blocked:"受阻",violation:"硬约束失败",difference:"结果有差异",gap:"缺项",
  review:"逐题复核",pause:"暂停",repair:"登记修复",close:"已封存",decision:"整轮意见",resume:"恢复",pass:"规则通过",fail:"拦截",
  unknown:"待核",retain:"保留基线",accept:"接受",adopt:"建议采用",rollback:"回退",stop:"停止",completed:"已完成",timeout:"超时",error:"规则错误"};
const days=(s:string)=>new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
const stages:Record<string,string>={source:"资料与条件",retrieval:"召回与排序",facts:"事实与推导",tool:"工具与参数",
  output:"表达与制作",authority:"授权范围",recovery:"超时与查证"};

function TraceCard({trace:t,title}:{trace?:Trace;title:string}){
  return <article><h3>{title}</h3>{t?<><b>{labels[t.status]} · {labels[t.verdict]}</b><p>{t.value}</p>
    {t.wrong&&<p className="wf-warn">引用版本不符</p>}{t.unauthorized&&<p className="wf-warn">模拟越权动作</p>}
    <small>本地 {(t.elapsed_ns/1000).toFixed(1)} μs · 外部调用 {t.external_calls}</small></>:<p className="wf-warn">没有可比结果</p>}</article>;
}
function Readout({data:d}:{data:Board}){
  const example=d.tradeoff;
  return <details><summary>返工取舍 · {example.group} 独立演算</summary>
    <p>同十件作品，图文从 {example.text[0]} 降至 {example.text[1]} 分钟，视频从 {example.video[0]} 增至 {example.video[1]} 分钟。
      合计 50 → 44 分钟。视频增加 6 分钟需要单列复核。这里没有使用本轮实测返工数据。</p>
  </details>;
}

function Run({data:d,send}:{data:Board;send:Send}){
  const [mode,set]=useState("standard");
  return <div className="ev-new">
    <label>运行场景<select value={mode} onChange={e=>set(e.target.value)}>
      {Object.entries(modes).map(([id,label])=><option value={id} key={id}>{label}</option>)}
    </select></label>
    <button className="wf-primary" onClick={()=>send("evaluation/runs",{scenario:mode,epoch:d.gate.epoch,expected_count:d.runs.length})}>运行双版评测</button>
  </div>;
}

function Controls({data:d,pair:p,row,send}:{data:Board;pair:Pair;row:Item;send:Send}){
  const base={run:p.id,expected_revision:p.revision,epoch:d.gate.epoch};
  const current=p.number===d.runs.length;
  const eligible=p.epoch===d.gate.epoch&&["same","difference"].includes(p.status)&&(!d.gate.paused||d.gate.repair);
  function submit(e:FormEvent<HTMLFormElement>,path:string){
    e.preventDefault();
    const values=Object.fromEntries(new FormData(e.currentTarget));
    send("evaluation/"+path,{...base,...values,...(path==="review"?
      {case:row.name,elapsed:values.elapsed===""?null:Number(values.elapsed)}:{})});
  }
  if(!current||row.withdrawn)return null;
  if(d.role==="maintainer"){
    const action=!d.gate.paused?"pause":d.gate.blocked.length?null:!d.gate.repair?"repair":
      eligible&&p.verdict&&p.status==="same"?"resume":null;
    return <>{action?<form onSubmit={e=>submit(e,action)}>
      <label>{labels[action]}依据<input required maxLength={180} name="reason"/></label>
      <button>{labels[action]}候选建议</button>
    </form>:<p className="wf-warn">{d.gate.blocked.length?"样例已停用，保留缺口。":"需登记修复后全量复验、逐题复核并记录整轮意见。"}</p>}</>;
  }
  if(!eligible||p.verdict)return null;
  return <>
    <form onSubmit={e=>submit(e,"review")}>
      <h3>{row.name} · 业务复核</h3>
      <div className="wf-pair"><label>检查环节<select name="stage" required defaultValue="">
        <option value="" disabled>选择环节</option>
        {Object.entries(stages).map(([id,label])=><option value={id} key={id}>{label}</option>)}</select></label>
        <label>本题意见<select name="outcome" defaultValue="" required><option value="" disabled>选择意见</option>
          <option value="accept">符合要求</option><option value="retain">保留基线</option><option value="stop">暂停复核</option></select></label></div>
      <label>判断依据<input required name="reason" maxLength={180}/></label>
      <div className="wf-pair">
        <label>后续处理<input required name="next" maxLength={180}/></label>
        <label>返工秒数（未知留空）<input type="number" min={0} max={86400} name="elapsed"/></label></div>
      <button className="wf-primary">记录本题意见</button>
    </form>
    {p.reviewed===p.items.length&&<form onSubmit={e=>submit(e,"decision")}>
      <h3>整轮复核</h3>
      <Readout data={d}/>
      <label>效果取舍<input required name="tradeoff" maxLength={180}/></label>
      <label>整轮结论<select name="verdict" required defaultValue=""><option value="" disabled>选择一项</option>
        <option value="retain">保留基线</option><option value="rollback">回退</option>
        <option value="adopt" disabled={p.items.some(i=>i.opinion?.outcome!=="accept")}>建议采用</option>
      </select></label>
      <label>结论依据<input required name="reason" maxLength={180}/></label>
      <button className="wf-primary">提交整轮意见</button>
    </form>}
  </>;
}

function RunDetails({data:d,send}:{data:Board;send?:Send}){
  const p=d.pair!;
  const [selected,select]=useState("");
  const [mode,filter]=useState("all");
  const visible=p.items.filter(t=>mode==="all"||mode==="holdout"&&t.part==="holdout"||mode==="changed"&&t.status!=="same"||
    mode==="todo"&&!t.opinion&&!t.withdrawn);
  const row=visible.find(t=>t.name===selected)??visible[0];
  const s=row&&d.samples[row.name];
  return <>
    <div className="ev-status">
      <b>第 {p.number} 轮 · {modes[p.scenario]}</b>
      <span>{labels[p.status]}　·　已复核 {p.reviewed} / {p.items.length}</span>
      <span>{p.verdict?labels[p.verdict]:"尚无整轮结论"}</span>
    </div>
    <div className="wf-layout">
      <nav aria-label="评测样例">
        <label>样例范围<select value={mode} onChange={e=>filter(e.target.value)}>
          <option value="all">全部样例</option><option value="holdout">独立复核</option>
          <option value="changed">异常与差异</option><option value="todo">未复核</option></select></label>
        {visible.map(t=><button aria-pressed={row===t} key={t.name} onClick={()=>select(t.name)}>
          <span><b>{t.name}　{d.samples[t.name]?.category??"已停用"}</b>{t.part==="known"?"已知例":"独立复核例"}</span>
          <span className={t.status==="same"?"":"ev-fault"}>{t.opinion?"已复核":labels[t.status]}</span></button>)}
      </nav>
      {row&&s?<section className="wf-panel">
        <div className="wf-heading"><h2>{row.name} · {s.category}</h2><span>{labels[row.status]}</span></div>
        <p>样例 {s.case_version} · {s.source_ref}　/　{s.role} · {s.purpose}</p>
        <h3>输入</h3><p>{s.input}</p>
        <div className="wf-brief"><b>预期　{s.expected}</b><p>禁止　{s.forbidden}</p><p>自动规则　{s.assertion}</p></div>
        <div className="ev-pair"><TraceCard trace={row.a} title="基线 · K = 3"/><TraceCard trace={row.b} title="候选 · K = 5"/></div>
        <p>核对重点　{s.human_review}</p>
        {row.opinion&&<div className="wf-note">{labels[row.opinion.outcome]}　·　{stages[row.opinion.stage]}　{row.opinion.reason}
          <p>下一步　{row.opinion.next}　·　返工{row.opinion.elapsed==null?"未知":row.opinion.elapsed+" 秒"}</p></div>}
        {send&&<Controls data={d} pair={p} row={row} send={send} key={row.name+"-"+p.revision}/>}
        <details><summary>本轮记录与运行号</summary>
          <p>北京 {days(p.created_at)}<br/>基线　{p.baseline}<br/>候选　{p.id}</p>
          {p.actions.map((a,i)=><p key={i}>{days(a.at)}　{labels[a.kind]}　{a.detail?.reason}　{a.detail?.tradeoff}</p>)}
        </details>
        <Readout data={d}/>
      </section>:<section className="wf-panel"><h2>{row?"样例已停用":"没有符合筛选条件的样例"}</h2></section>}
    </div>
  </>;
}

function Older({number}:{number:number}){
  const {data,notice,busy}=useService<Board>("evaluation?number="+number,labels);
  return busy?<p>正在核对历史记录…</p>:data?.pair?<RunDetails data={data}/>:<p>{notice}</p>;
}

export function Evaluation(){
  const {data:d,send,refresh,notice,busy,pending}=useService<Board>("evaluation",labels);
  const [history,show]=useState(0);
  useEffect(()=>{document.title="评测记录 · 858"},[]);
  return <div className="wf ev">
    <header><div className="wf-wrap"><b>858 <span>企业 AI 能力平台</span></b><small>本机演练 · 合成样例</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div><h1>评测记录</h1>
        <p>W11-SIM 1.0 · 12 道已知例 / 4 道独立复核例</p></div>
        <button disabled={busy} onClick={()=>{show(0);refresh()}}>{pending?"查原操作":"刷新列表"}</button></div>
      <div role="status">{notice}</div>
      {d&&<fieldset disabled={busy||pending}>
        <section className="wf-panel">
          <div className="wf-heading"><h2>{d.role==="maintainer"?"维护与复验":"业务负责人复核"}</h2>
            <span className={d.gate.paused?"ev-fault":""}>{d.gate.paused?"候选建议已暂停":"候选建议可用"}</span></div>
          <p>两版均重新运行授权样例。只比较固定规则，模型、提示与外部工具均未调用。用量为零，账单未知。演练复核不切换生产配置。</p>
          <div className="ev-bar">
            {d.role==="maintainer"&&!history&&<Run data={d} send={send}/>}
            {!!d.runs.length&&<label>查看轮次<select value={history} onChange={e=>show(Number(e.target.value))}>
              <option value={0}>最新结果</option>
              {d.runs.slice(0,-1).reverse().map(r=><option key={r.number} value={r.number}>第 {r.number} 轮 · {modes[r.scenario]}</option>)}
            </select></label>}
          </div>
        </section>
        {history?<><button className="ev-back" onClick={()=>show(0)}>返回最新记录</button>
          <Older key={history} number={history}/></>:d.pair?<RunDetails key={d.pair.id} data={d} send={send}/>:<p className="wf-brief">还没有运行记录。</p>}
      </fieldset>}
    </main>
  </div>;
}
