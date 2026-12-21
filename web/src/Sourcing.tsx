import {useEffect, useState, type FormEvent} from "react";
import "./sourcing.css";

type Send = (path:string,body:object)=>void;
type Fact={topic:string; statement:string; condition:string; counterexample:string; formula:string};
type Anchor={id:string; page?:number; region?:string; part?:"formula"|"figure"; box?:[number,number,number,number]; original?:[number,number]; track?:number};
type Vote={seq:number; accepted?:boolean; own?:boolean; reason?:string; at?:string};
export type Source={version:string; title:string; locations?:Anchor[]; fact?:Fact; topic_allowed:boolean; revision?:number};
export type Card=Source & {facts:Vote; file:Vote; active:boolean; basis?:string; flags:string[]; digest:string; file_digest:string};
type Issue={field:string;code:string;advice:string;location:string};
export type Quality={angle:string; opening:string; issues:Issue[]; locations:string[]};
export type Suggestion={id:string;fields:Record<string,string>;editable:boolean;method:string};
const labels:Record<string,string>={title:"标题",copy:"正文",subtitle:"字幕",action:"行动引导"};
const status=(vote:Vote)=>vote.accepted?"已核准":vote.seq?"已退回":"待核准";
const clock=(ms:number)=>new Date(ms).toISOString().slice(11,19);

function PageRegions({source,anchors}:{source:Source;anchors:Anchor[]}){
  const [focus,choose]=useState("formula");
  const formula=anchors.find(a=>a.part==="formula");
  const figure=anchors.find(a=>a.part==="figure");
  if(!formula?.box||!figure?.box||formula.page!==figure.page||!source.fact)return null;
  const name="合成讲义第 "+formula.page+" 页公式与卷积图";
  return <div className="src-regions">
    <div className="wf-actions">
      <button type="button" aria-pressed={focus==="formula"} onClick={()=>choose("formula")}>定位公式</button>
      <button type="button" aria-pressed={focus==="figure"} onClick={()=>choose("figure")}>定位卷积图</button>
    </div>
    <svg role="img" aria-label={name} viewBox="0 0 600 420">
      <text x="32" y="45" fontSize="23" fontWeight="700">{source.fact.topic}</text>
      <text x="32" y="76" fontSize="17">合成讲义 · 第 {formula.page} 页　来源版 {source.version.slice(0,8)}</text>
      {[formula,figure].map(a=>{
        const [x,y,width,height]=a.box!;
        return <rect key={a.id} data-region={a.part} data-active={focus===a.part} x={x} y={y} width={width} height={height} rx="8"/>;
      })}
      <text x="54" y="140" fontFamily="monospace" fontSize="21">{source.fact.formula}</text>
      <text x="54" y="220" fontSize="19">宽 1 与 3 · 反例</text>
      <path d="M86 240V336H530" stroke="#677988" fill="none" strokeWidth="2"/>
      <path d="M190 260V336 M398 260V336" stroke="#8298a4" strokeDasharray="5 5" fill="none"/>
      <path d="M86 336L190 260H398L502 336" stroke="#147566" strokeWidth="4" fill="none"/>
      <g fontSize="18" textAnchor="middle">
        <text x="294" y="250">平顶</text><text x="62" y="266">1</text>
        {[0,1,3,4].map(t=><text key={t} x={86+104*t} y="362">{t}</text>)}<text x="530" y="362">t</text>
      </g>
    </svg>
  </div>;
}

export function FactSheet({item,locations}:{item:Source;locations?:string[]}){
  const fact=item.fact;
  if(!fact)return null;
  const anchors=item.locations?.filter(x=>!locations||locations.includes(x.id))??[];
  const references=new Set(anchors.map(x=>
    x.page?"第 "+x.page+" 页 · "+(x.part==="formula"?"公式":x.part==="figure"?"卷积图":"讲义")+" "+x.region?.slice(0,8):
    x.original?"轨 "+x.track+"　"+x.original.map(clock).join(" – "):"未标记"));
  return <div className="src-fact">
    <p><strong>{fact.topic}</strong>　{fact.statement}</p>
    <dl>
      <dt>条件</dt><dd>{fact.condition}</dd>
      <dt>反例</dt><dd>{fact.counterexample}</dd>
      <dt>复算</dt><dd><code>{fact.formula}</code></dd>
      <dt>原位</dt><dd>{Array.from(references).sort().map(x=><span key={x}>{x}</span>)}</dd>
    </dl>
    <PageRegions key={item.version} source={item} anchors={anchors}/>
  </div>;
}

function ReviewCard({item,teacher,send}:{item:Card;teacher:boolean;send:Send}){
  const lane=teacher?"facts":"file";
  const prior=item[lane], other=teacher?item.file:item.facts;
  const invalid=!teacher&&(!item.basis||item.flags.length>0);
  function vote(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const button=(e.nativeEvent as SubmitEvent).submitter;
    if(!(button instanceof HTMLButtonElement))return;
    send("sources/"+item.version+"/"+lane,{expected_revision:prior.seq,packet:item.digest,
      accepted:button.value==="yes",reason:new FormData(e.currentTarget).get("reason")});
  }
  return <section className="wf-panel">
    <div className="wf-heading"><h2>{item.title}</h2><span>{item.active?"公开准用":"未放行"}</span></div>
    <p>文件版 {item.version.slice(0,8)}　·　整份文件　·　招生宣传</p>
    <div className="src-votes">{(["facts","file"] as const).map(v=><div key={v}>
      <strong>{v==="facts"?"教研核准":"文件授权"}</strong>　{status(item[v])}
      {item[v].seq>0&&<p>第 {item[v].seq} 次　{item[v].reason}</p>}
    </div>)}</div>
    {item.flags.length>0&&<p className="wf-warn">{item.flags.join("、")}。请另交独立整理版。</p>}
    {!teacher&&<p className={invalid?"wf-warn":"wf-note"}>{item.basis||"仅有加工依据，缺少独立的整份宣传许可。"}</p>}
    <FactSheet item={item}/>
    <details><summary>核对文件与依据</summary><p>文件摘要　{item.file_digest}</p><p>审查清单　{item.digest}</p></details>
    {other.own&&other.accepted&&!prior.accepted?<p className="wf-warn">你已签过另一项，请交其他人核准。</p>:
      !prior.accepted&&<form onSubmit={vote}>
        <label>核对依据或退回原因<textarea name="reason" rows={2} required maxLength={180}/></label>
        <div className="wf-actions">
          <button type="submit" value="yes" disabled={invalid} className="wf-primary">{teacher?"核准知识与反例":"核准整版宣传"}</button>
          <button type="submit" value="no">退回整理</button>
        </div>
      </form>}
  </section>;
}

export function SourceDesk({items,role,send}:{items:Card[];role:string;send:Send}){
  const [version,choose]=useState("");
  const current=items.find(i=>i.version===version)??items[0];
  const teacher=role==="teacher";
  return <div className="wf-layout">
    <nav aria-label="分派材料"><h2>分派材料</h2>
      {items.map(it=><button key={it.version} aria-pressed={it===current} onClick={()=>choose(it.version)}>
        <span><b>{it.title}</b>{it.version.slice(0,8)}</span>{status(teacher?it.facts:it.file)}</button>)}
    </nav>
    {current?<ReviewCard key={[current.version,current.facts.seq,current.file.seq].join("/")}
      item={current} teacher={teacher} send={send}/>:<p>暂无可核准的整版材料。</p>}
  </div>;
}

export const modes:Record<string,string>={attachments:"仅本次附件",independent:"独立获准来源",topic:"教研核准主题"};
export function SourceMode({item}:{item:Source}){
  const [mode,setMode]=useState("independent");
  return <div className="wf-brief">
    <label>取材范围<select name="mode" value={mode} onChange={e=>setMode(e.target.value)}>
      {Object.entries(modes).map(([key,v])=><option key={key} value={key} disabled={key==="topic"&&!item.topic_allowed}>{v}</option>)}
    </select></label>
    {mode==="attachments"?<label className="src-checkbox"><input type="checkbox" name="include" defaultChecked/>附上{item.title}</label>:
      <p>{item.title}　·　文件版 {item.version.slice(0,8)}</p>}
    <label>期望行动<input required name="action" maxLength={180} defaultValue="私信提交画图卡点"/></label>
  </div>;
}

export function Checks({quality}:{quality:Quality}){
  return <div className="src-checks">
    <h3>表达核对　·　{quality.angle}</h3>
    <p>开头　{quality.opening}</p>
    {quality.issues.map(v=><p className="wf-warn" key={v.code+v.field}>
      <strong>{labels[v.field]}</strong>　{v.advice}<br/>{v.location}</p>)}
    {!quality.issues.length&&<p>未命中本题预设冲突，仍需人工核稿。</p>}
  </div>;
}

export function Fields({path,base,offer,send,disabled}:{path:string;base:object;offer?:Suggestion;send:Send;disabled:boolean}){
  const [detail,setDetail]=useState<Suggestion>();
  const [error,setError]=useState(false);
  const [checked,select]=useState<string[]>([]);
  useEffect(()=>{
    setDetail(undefined);
    setError(false);
    select([]);
    if(!offer)return;
    const controller=new AbortController();
    let active=true;
    async function load(){
      try{
        const res=await fetch("/api/v1/"+path+"suggestions/"+offer!.id,{cache:"no-store",
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(6000)])});
        if(!res.ok)throw new Error();
        const data=await res.json();
        if(active&&data.id===offer!.id)setDetail(data);
      }catch{if(active)setError(true)}
    }
    void load();
    return ()=>{active=false;controller.abort()};
  },[path,offer?.id,offer?.editable]);
  return <div className="src-offer">
    <h3>逐项选用　·　离线规则候选</h3>
    <p>只写入勾选的字段。字幕变化后需核对新合成文件。</p>
    {error&&<p className="wf-warn">候选暂不可读，请刷新核对原稿和许可。</p>}
    {offer&&!error&&!detail&&<p role="status">正在核对原稿…</p>}
    {detail&&detail.id===offer?.id&&<>
      {!detail.editable&&<p className="wf-warn">此候选对应旧稿，仅供查阅。</p>}
      {Object.entries(detail.fields).map(([field,value])=><div key={field}>
        <label className="src-checkbox"><input type="checkbox" disabled={disabled||!detail.editable}
          checked={checked.includes(field)} onChange={e=>select(e.target.checked?[...checked,field]:checked.filter(k=>k!==field))}/>
          采用{labels[field]}</label>
        <p className="wf-copy">{value}</p>
      </div>)}
    </>}
    <div className="wf-actions">
      <button type="button" disabled={disabled} onClick={()=>send(path+"suggestions",base)}>生成本版候选</button>
      {detail?.editable&&detail.id===offer?.id&&<button type="button" disabled={disabled||!checked.length}
        onClick={()=>send(path+"adoptions",{...base,suggestion:detail.id,fields:checked})}>仅采用所选字段</button>}
    </div>
  </div>;
}
