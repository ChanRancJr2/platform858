import {useEffect, useRef, useState, type FormEvent} from "react";
import {unavailable,useProgress} from "./useProgress";
import "./workflow.css";
import {Receipts,type Observation} from "./Rights";
import {Checks, FactSheet, Fields, SourceDesk, SourceMode, modes,
  type Card, type Quality, type Source, type Suggestion} from "./Sourcing";

const phases: Record<string,string> = {
  redirected:"已换渠道",manual:"候选中断，可人工续写",needs_input:"待补件",accepted:"核准已记录",cleared:"整版准用",suggested:"候选已准备",
  new:"待简报",brief:"待制作",draft:"草稿",review:"待审",signed:"已签认",returned:"已退修",
  unknown:"待查证",confirmed:"已确认交付",blocked:"素材受限",mismatch:"回执不匹配",
  enrolled:"已报名",attributed:"已归因",consulted:"已登记咨询",registered:"已登记凭据",
  accept:"已核款",reuse:"原凭据已核款",conflict:"凭据冲突待复核",
};
const roles: Record<string,string> = {teacher:"教研教师",manager:"资料管理员",editor:"内容编辑",reviewer:"运营审批",admissions:"招生顾问",cashier:"核款专员",coordinator:"接待主管",analyst:"数据专员",director:"经营负责人",maintainer:"AI 维护员",learner:"学员",coach:"私教教师",instructor:"任课教师",moderator:"复核教师",registrar:"学籍管理"};
const channels:Record<string,string> = {XHS:"小红书",DY:"抖音",WX:"微信公众号",ZH:"知乎",BL:"哔哩哔哩"};
const channelName=(w:Item)=>channels[w.label.split("-")[0]];
const isVideo=(w:Item)=>/^(DY|BL)-/.test(w.label);
type Chart={a:number;b:number;points:[number,number][]};
const fields = {title:"标题",copy:"正文",action:"行动引导"};
type Copy = Record<keyof typeof fields | "release",string> & {subtitle?:string};
type Item = {
  label:string; work:string; revision:number; state:string; channel:string; draft:string|null;
  content?:Copy; initial?:Copy; own:boolean; complete:boolean;
  submission:string; approval:string; edition:string; delivery:string; simulated:string;
  suggestions_paused?:boolean; progress?:string;
  brief?:{audience:string; question:string; goal:string; stage:string; mode?:string; action?:string; missing?:string[]; manual?:string};
  brief_id?:string; source?:Source; assessment?:Quality; suggestion?:Suggestion;
  destination?:string;channels?:string[];observations?:Observation[];
  note?:string; history:{revision:number; state:string; note?:string; recorded_at:string;operator:string}[];
  releases:Record<string,{label:string; complete:boolean; playable:boolean;aspect:string;charts:Chart[];subtitle?:string}>;
};
type Intake = {
  case:string; published:boolean; consultation:string; enrolled:boolean; attributed:boolean;
  vouchers:{number:string; cents:number; paid:boolean; report:string; when:string}[]; people:number; net:number;
};
type Desk = {role:string; csrf:string; items:Item[]; intake?:Intake; sources?:Card[]; studio?:boolean;rights?:boolean;teaching?:boolean;evaluation?:boolean;topic?:string;results?:boolean;reception?:boolean};
type Send = (path:string,body:object)=>void;
const pendingKey = "858.workflow.pending";
const api = "/api/v1/";
const currency = (cents:number)=>"¥"+(cents/100).toFixed(2);
function input(form:HTMLFormElement){
  const data:Record<string,string>={};
  new FormData(form).forEach((v,k)=>{data[k]=String(v)});
  return data;
}

function Brief({item,send}:{item:Item;send:Send}){
  function save(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const {include,...data}=input(e.currentTarget);
    const chosen=item.source?{source:item.source.version,
      attachments:data.mode==="attachments"?(include?[item.source.version]:[]):undefined}:{};
    send("briefs",{slot:item.label,expected_revision:0,...data,...chosen});
  }
  return <form onSubmit={save}>
    <h3>营销简报</h3>
    <div className="wf-pair">
      <label>目标受众<input name="audience" maxLength={180} required defaultValue="858 信号与系统考生"/></label>
      <label>备考阶段<input name="stage" maxLength={180} required defaultValue="强化复习"/></label>
    </div>
    <label>学习困惑<input name="question" maxLength={180} required defaultValue="矩形脉冲卷积什么时候出现平顶？"/></label>
    <label>行动目标<input name="goal" maxLength={180} required defaultValue="私信咨询卷积画图方法"/></label>
    {item.source&&<SourceMode item={item.source}/>}
    <button className="wf-primary">建立简报</button>
  </form>;
}

function Missing({item,send}:{item:Item;send:Send}){
  function save(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const {manual,include}=input(e.currentTarget);
    send("works/"+item.work+"/supplements",{manual,attachments:include?[item.source!.version]:[],
      channel:item.channel,brief:item.brief_id,expected_revision:item.revision});
  }
  return <form onSubmit={save}>
    <p className="wf-warn">待补件　{item.brief?.missing?.join("、")}。范围保持为本次附件。</p>
    <label>人工提纲<textarea required rows={3} maxLength={180} name="manual" defaultValue={item.brief?.manual}/></label>
    <label className="src-checkbox"><input type="checkbox" name="include"/>补入{item.source?.title}</label>
    <button className="wf-primary">保存提纲与附件</button>
  </form>;
}

type Edits = Record<string,string>;
type OnEdit = (edits:Edits)=>void;
type LocalDraft = {work:string; stamp:string; version?:string; permit?:number; changes:Edits};
const stamp=(w:Item)=>[w.work,w.revision,w.state,w.draft].join("/");
function Unsubmitted({changes}:{changes:Edits}){
  const labels:Edits={...fields,subtitle:"字幕稿",release:"取材选项"};
  return <section aria-label="未保存的修改">
    <p className="wf-warn" role="alert">已有新版，未保存的修改已转为只读。请先复制，再点刷新进度。</p>
    {Object.entries(changes).map(([k,value])=><div key={k}>
      <label htmlFor={"unsaved-"+k}>未保存的{labels[k]}</label>
      <textarea id={"unsaved-"+k} readOnly rows={k==="copy"||k==="subtitle"?7:2} value={value}/>
    </div>)}
  </section>;
}

function Editor({item,send,edited}:{item:Item;send:Send;edited:OnEdit}){
  const base=item.content??item.initial!;
  const path="works/"+item.work+"/";
  const current={expected_revision:item.revision,channel:item.channel,draft:item.draft};
  const [dirty,setDirty]=useState(false);
  const subtitleChanged=base.subtitle!==item.releases[base.release].subtitle&&!!base.subtitle;
  function patch(form:HTMLFormElement){
    const values=input(form);
    return Object.fromEntries(Object.entries(values).filter(([k,v])=>!item.content||base[k as keyof Copy]!==v));
  }
  return <><form onChange={e=>{
        const changes=patch(e.currentTarget);
        setDirty(Object.keys(changes).length>0);
        edited(changes);
      }}
      onSubmit={e=>{e.preventDefault();send(path+"drafts",{...current,patch:patch(e.currentTarget)})}}>
    <h3>{item.state==="returned"?"修订稿件":"编辑稿件"}</h3>
    <label>授权取材<select name="release" defaultValue={base.release}>
      {Object.entries(item.releases).map(([id,v])=><option key={id} value={id}>{v.label}</option>)}
    </select></label>
    {Object.entries(fields).map(([key,title])=><label key={key}>{title}
      {key==="copy"?<textarea rows={isVideo(item)?2:9} maxLength={5000} name={key} required defaultValue={base.copy}/>:
        <input name={key} maxLength={5000} required defaultValue={base[key as keyof Copy]}/>}
    </label>)}
    {base.subtitle&&<label>字幕稿 · WebVTT<textarea rows={7} name="subtitle" required maxLength={5000}
      defaultValue={base.subtitle}/></label>}
    {subtitleChanged&&<p className="wf-warn">字幕已变更，当前预览仍为原成片。需重新合成并核验，或恢复当前片的字幕后再送审。</p>}
    {item.state==="signed"&&<p className="wf-warn">改稿将使原签认失效，需要重新送审。</p>}
    <div className="wf-actions">
      <button className="wf-primary" disabled={!!item.content&&!dirty}>{item.content?"保存新版":"保存草稿"}</button>
      {item.state==="draft"&&<button type="button" disabled={dirty||subtitleChanged||item.assessment?.issues.some(i=>i.code==="evaluation")}
        onClick={()=>send(path+"submissions",current)}>提交审核</button>}
    </div>
  </form>
  {item.source&&item.draft&&["draft","returned"].includes(item.state)&&
    (item.suggestions_paused?<p className="wf-warn">候选建议已暂停，仍可手工编辑。</p>:<Fields path={path} base={current} offer={item.suggestion} send={send} disabled={dirty}/>) }
  </>;
}

function Review({item,send}:{item:Item;send:Send}){
  const path="works/"+item.work+"/";
  const version={channel:item.channel,expected_revision:item.revision,submission:item.submission,edition:item.edition};
  function decide(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const button=(e.nativeEvent as SubmitEvent).submitter;
    if(button instanceof HTMLButtonElement)send(path+"reviews",{...version,...input(e.currentTarget),accepted:button.value==="yes"});
  }
  if(item.own)return <p className="wf-warn">你参与了制作，请交由另一人审核。</p>;
  if(item.state==="review")return <form onSubmit={decide}>
    <h3>审定意见</h3>
    {!item.complete&&<p className="wf-warn">当前片段缺少等宽条件，仅可退修。</p>}
    <div className="wf-pair">
      <label>位置<input required maxLength={180} name="position" placeholder="页码或时间码"/></label>
      <label>依据<input required maxLength={180} name="reason" placeholder="说明核对结果或修改要求"/></label>
    </div>
    <div className="wf-actions">
      <button value="no">退回修改</button>
      <button className="wf-primary" value="yes" disabled={!item.complete||!!item.assessment?.issues.length}>签认此版</button>
    </div>
  </form>;
  if(item.state==="signed")return <button className="wf-primary" disabled={item.assessment?.issues.some(i=>i.code==="evaluation")} onClick={()=>send(path+"deliveries",
    {...version,approval:item.approval})}>发起模拟交付</button>;
  if(item.state==="unknown")return <div><p className="wf-warn">交付已受理。查证原回执前，请勿重发。</p>
    <button className="wf-primary" disabled={!item.simulated} onClick={()=>send("deliveries/"+item.delivery+"/checks",
      {...version,work:item.work,evidence:item.simulated})}>查证原回执</button></div>;
  return null;
}

function Diagram({value:{a,b,points}}:{value:Chart}){
  const sx=300/(a+b),sy=100/Math.min(a,b);
  const title="宽 "+a+" 和 "+b+" 的单位高度矩形卷积";
  return <figure><svg viewBox="0 0 360 164" role="img" aria-label={title}>
    <path d="M28 8V124H347" fill="none" stroke="#96acbc" strokeWidth="1.5"/>
    <polyline points={points.map(([t,y])=>[28+sx*t,124-sy*y].join(",")).join(" ")}
      fill="none" stroke="#07776a" strokeWidth="3"/>
    <g textAnchor="middle" fill="#26455c" fontSize="14">
      {points.map(([t])=><text x={28+t*sx} y="146" key={t}>{t}</text>)}
      <text x="12" y="29">{Math.min(a,b)}</text><text x="346" y="139">t</text>
    </g>
  </svg><figcaption>{title} · 均从零开始</figcaption></figure>;
}

function Work({item:w,role,send,edited}:{item:Item;role:string;send:Send;edited:OnEdit}){
  const edit=role==="editor";
  const writing=edit&&["brief","draft","returned","signed"].includes(w.state);
  const release=w.content&&w.releases[w.content.release];
  return <>
    <div className="wf-heading"><h2>{w.label} · {channelName(w)}{isVideo(w)?"视频":"图文"}</h2>
      <span>{w.revision?"V"+w.revision+" · ":""}{phases[w.state]}</span></div>
    {w.state==="blocked"?<p>当前素材许可已变更，请重新核准取材范围。</p>:
    w.state==="new"?edit?<Brief item={w} send={send}/>:<p>等待编辑建立简报。</p>:<>
      {w.brief&&<div className="wf-brief"><b>{w.brief.question}</b>
        <p>{w.brief.audience} · {w.brief.stage}　→　{w.brief.goal}</p>
        {w.brief.mode&&<p>{modes[w.brief.mode]}　·　{w.brief.action}</p>}
        {w.brief.manual&&<p>人工提纲　{w.brief.manual}</p>}</div>}
      {w.state==="needs_input"&&edit&&<Missing item={w} send={send}/>}
      {w.source?.fact&&<details><summary>查阅核准事实 · {w.source.title}</summary>
        <FactSheet item={w.source} locations={w.assessment?.locations}/></details>}
      {w.assessment&&<Checks quality={w.assessment}/>}
      {w.note&&<p className={w.state==="returned"?"wf-warn":"wf-note"}>审定记录　{w.note}</p>}
      {release&&w.content&&<div className="wf-preview">
        {release.playable&&<video className={release.aspect==="16:9"?"wf-wide":""} key={w.draft} aria-label="当前稿视频" controls playsInline preload="metadata"
          src={api+"works/"+w.work+"/preview/"+w.draft}/>}
        <div><b>当前稿来源</b><p>{release.label}</p>
        {isVideo(w)&&!release.playable&&<p>合成元数据演练，未装载视频文件。</p>}
        {!writing&&w.content.subtitle&&<details><summary>查对字幕与时间轴</summary><p className="wf-copy">{w.content.subtitle}</p></details>}
        {!writing&&<><h3>{w.content.title}</h3>{release.charts.length>0&&w.content.copy.split(/\n\n/).length===release.charts.length?
            w.content.copy.split(/\n\n/).map((part,i)=><div className="wf-page" key={i}>
              <p className="wf-copy">{part}</p><Diagram value={release.charts[i]}/></div>):
            <p className="wf-copy">{w.content.copy}</p>}<p>{w.content.action}</p></>}
        </div>
      </div>}
      {w.destination&&<p className="wf-warn">原签认已停用。请在 {w.destination} 按目标渠道制作并重新送审。</p>}
      {writing&&<Editor item={w} send={send} edited={edited}/>}
      {!!w.channels?.length&&edit&&<details><summary>变更交付渠道</summary>
        <form onSubmit={e=>{e.preventDefault();send("works/"+w.work+"/redirects",
          {...input(e.currentTarget),expected_revision:w.revision,channel:w.channel,
            approval:w.approval,edition:w.edition,submission:w.submission})}}>
          <p className="wf-warn">当前版本将停止交付。沿用已核简报，目标渠道须重新制稿并由另一人签认。</p>
          <label>空闲渠道作品<select name="target" required defaultValue="">
            <option disabled value="">选择同一许可范围内的作品</option>
            {w.channels.map(k=><option key={k} value={k}>{channels[k.split("-")[0]]} · {k}</option>)}
          </select></label>
          <label>变更原因<input name="reason" required maxLength={180}/></label>
          <button>停用原签认并转入新渠道</button></form></details>}
      {!!w.observations?.length&&<Receipts rows={w.observations}/>}

      {!edit&&<Review item={w} send={send}/>}
      <details><summary>流转记录 · {w.history.length}</summary>
        {[...w.history].reverse().map((h,i)=><p key={i}><time>{new Date(h.recorded_at).toLocaleTimeString("zh-CN",{hour12:false})}</time>
         　V{h.revision}　{phases[h.state]}　{h.note}　经办 {h.operator}</p>)}</details>
    </>}
  </>;
}

function Enrollment({row,send,role}:{row:Intake;send:Send;role:string}){
  const info={case:row.case,consultation:row.consultation};
  return <section className="wf-panel">
    <div className="wf-heading"><h2>M01 · 课程报名</h2><span>{row.enrolled?"已报名":"未报名"}</span></div>
    <div className="wf-brief"><b>{row.attributed?"归因作品 · XHS-A":"归因待核"}</b>
      <p>已核净额 {currency(row.net)}　·　缴费人数 {row.people}</p></div>
    {role==="admissions"?<>
      <h3>咨询跟进</h3>
      <p>{!row.published?"等待 XHS-A 查证交付。":row.consultation?"私信和微信已关联同一条咨询。":"已收到私信和微信两条模拟接触，核对后合并到 M01。"}</p>
      <div className="wf-actions">
        {!row.consultation?<button className="wf-primary" disabled={!row.published}
          onClick={()=>send("consultations",{case:row.case})}>登记人工咨询</button>:<>
          {!row.enrolled&&<button className="wf-primary" onClick={()=>send("enrollments",info)}>确认报名</button>}
          {!row.attributed&&<button onClick={()=>send("attributions",info)}>确认归因至 XHS-A</button>}
        </>}
      </div>
    </>:<>
      <h3>分期凭据</h3><p>仅核实后计入净额。重复凭据沿用原账。</p>
      {row.vouchers.map(v=><div className="wf-voucher" key={v.number}>
        <div><b>{v.number}　{currency(v.cents)}</b><p>{new Date(v.when).toLocaleDateString("zh-CN")} · {v.paid?"已核款":v.report?"待核款":"待登记"}</p></div>
        <button className={v.paid?"":"wf-primary"} onClick={()=>send(v.report?"payments/"+v.report+"/checks":"payments",
          {case:row.case,number:v.number,cents:v.cents})}>{v.paid?"复核原凭据":v.report?"核实收款":"登记凭据"}</button>
      </div>)}
    </>}
  </section>;
}

export function Workflow(){
  const [desk,setDesk]=useState<Desk>();
  const [selected,select]=useState("");
  const [busy,setBusy]=useState(true);
  const [notice,setNotice]=useState("");
  const [pending,setPending]=useState(!!sessionStorage.getItem(pendingKey));
  const locked=useRef(false);
  const local=useRef<LocalDraft|undefined>(undefined);
  const [conflict,setConflict]=useState<Edits>();
  function forget(){
    local.current=undefined;
    setConflict(undefined);
  }
  async function load(message="",keepChanges=false){
    const key=sessionStorage.getItem(pendingKey);
    if(key){
      const original=await fetch(api+"operations/current",{headers:{"Idempotency-Key":key},cache:"no-store",signal:AbortSignal.timeout(6000)});
      if(original.ok){
        const result=await original.json();
        if(result.operation_id){
          message="已找回原操作 · "+phases[result.state];
          sessionStorage.removeItem(pendingKey);
          setPending(false);
        }
      }else{
        message="原结果尚未查明。请核实账号和记录后再查，系统不会自动重发。";
      }
    }
    const res=await fetch(api+"works",{cache:"no-store",signal:AbortSignal.timeout(6000)});
    if(!res.ok){
      forget();
      setDesk(undefined);
      setNotice([401,404].includes(res.status)?"当前账号无法查看工作台":"服务暂不可用，请稍后刷新。");
      return;
    }
    const next:Desk=await res.json();
    const edit=local.current;
    const latest=next.items.find(w=>w.work===edit?.work);
    // A conflict copy can live only in this session, for the same authorized source.
    if(!edit||next.csrf!==desk?.csrf||next.role!=="editor"||!latest?.progress||
        !latest.source||latest.source.version!==edit.version||
        latest.source.revision!==edit.permit){
      forget();
    }else if(stamp(latest)!==edit.stamp){
      if(keepChanges)setConflict(edit.changes);
      else forget();
    }
    setDesk(next);
    setNotice(message);
  }
  async function run(task:()=>Promise<void>){
    if(locked.current)return;
    locked.current=true;
    setBusy(true);
    try{await task()}catch{
      forget();
      setDesk(undefined);
      setNotice(sessionStorage.getItem(pendingKey)?"响应中断，请查原操作。":"连接中断，请重新读取。");
    }finally{setBusy(false);locked.current=false}
  }
  const send:Send=(path,body)=>void run(async()=>{
    if(!desk||conflict||sessionStorage.getItem(pendingKey))return;
    const key=crypto.randomUUID();
    sessionStorage.setItem(pendingKey,key);
    setPending(true);
    const response=await fetch(api+path,{method:"POST",redirect:"error",body:JSON.stringify(body),
      headers:{"Content-Type":"application/json","X-CSRF-Token":desk.csrf,"Idempotency-Key":key},
      signal:AbortSignal.timeout(9000)});
    if(response.status>=500)throw new Error();
    const result=await response.json();
    if(response.ok&&!result.operation_id)throw new Error();
    sessionStorage.removeItem(pendingKey);
    setPending(false);
    await load(response.ok?"操作已记录 · "+phases[result.state]:
      response.status===409?"状态已变化或条件未满足，请核对当前版。":
      response.status===422?"字段或操作号有误，请核对输入。":"操作被拒绝，请核对当前权限。",response.status===409);
  });
  useEffect(()=>{document.title="营销工作台 · 858";void run(()=>load())},[]);
  const [todo,setTodo]=useState(false);
  const visible=desk?.items.filter(w=>!todo||w.state!=="confirmed")??[];
  const signed=desk?.items.filter(w=>["signed","unknown","confirmed"].includes(w.state)).length;
  const published=desk?.items.filter(w=>w.state==="confirmed").length;
  const requested=new URLSearchParams(location.search).get("work");
  const current=requested&&!selected?visible.find(w=>w.work===requested):
    visible.find(w=>w.label===selected)??visible[0];
  const watch=!busy&&!pending&&desk?.role==="editor"&&current&&(conflict||["draft","returned","signed"].includes(current.state));
  const status=useProgress(watch?current?.work:undefined,current?.progress,()=>void run(()=>load("",true)),()=>{
    if(locked.current)return;
    forget();
    setDesk(undefined);
    setNotice(unavailable);
  });
  return <div className="wf">
    <header><div className="wf-wrap"><b>858 <span>信号与系统</span></b><small>隔离演练 · 合成数据</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div><h1>{desk?.teaching&&!desk.sources?"课程工作台":"营销工作台"}</h1><p>{desk?roles[desk.role]+(desk.teaching?"　/　课程教学":"　/　首次营销联调"):"课程内容运营"}</p></div>
        <div className="wf-links">{desk?.teaching&&<a href="/teaching-lab">教学工作区</a>}{desk?.results&&<a href="/results-lab">经营复盘</a>}{desk?.rights&&<a href="/rights-lab">撤权追查</a>}{desk?.studio&&<a href="/studio-lab">多模态制作</a>}{desk&&!desk.teaching&&!desk.evaluation&&!desk.reception&&!desk.intake&&!desk.sources&&<a href="/workbench-lab">统一工作台</a>}
        <button disabled={busy} onClick={()=>void run(()=>load())}>{busy?"处理中…":pending?"查原操作":"刷新进度"}</button></div>
      </div>
      <div role="status">{notice}</div>
      {desk?.topic&&<p className="wf-note">下一轮方向　{desk.topic}　·　仅作简报参考，本期作品保留原版。</p>}
      {desk&&<fieldset disabled={busy||pending}>
        {desk.teaching&&!desk.sources?<section className="wf-panel"><h2>信号与系统 · 连续矩形卷积</h2>
          <p>请进入教学工作区查看当前班级任务。</p></section>:desk.reception||desk.evaluation?<section className="wf-panel"><h2>本期业务</h2>
          <div className="wf-links">{desk.evaluation&&<a href="/evaluation-lab">评测记录</a>}
            {desk.reception&&<a href={["analyst","director"].includes(desk.role)?"/results-lab":"/reception-lab"}>进入工作区</a>}</div>
        </section>:desk.sources?<SourceDesk items={desk.sources} role={desk.role} send={send}/>:
          desk.intake?<Enrollment row={desk.intake} role={desk.role} send={send}/>:<div className="wf-layout">
          <nav aria-label="计划作品"><h3>计划作品</h3>
            {status&&<small>{status}</small>}
            <div className="wf-counts"><span>已签认 {signed} / {desk.items.length}</span>
              <span>已确认交付 {published} / {desk.items.length}</span>
              <button disabled={!!conflict} onClick={()=>setTodo(!todo)}>{todo?"显示全部":"只看未交付"}</button></div>
            {visible.map(w=><button key={w.work} disabled={!!conflict} aria-pressed={w===current} onClick={()=>{
              if(w!==current){forget();select(w.label)}
            }}>
              <span><b>{w.label}</b>{channelName(w)} · {isVideo(w)?"视频":"图文"}</span>
              <span>{phases[w.state]}</span></button>)}
          </nav>
          <section className="wf-panel">{conflict?<Unsubmitted changes={conflict}/>:current?<Work key={stamp(current)}
            item={current} role={desk.role} send={send} edited={changes=>{
              local.current=Object.keys(changes).length?{work:current.work,stamp:stamp(current),
                version:current.source?.version,permit:current.source?.revision,changes}:undefined;
            }}/>:<p>{todo?"暂无未交付作品。":requested?"该作品未分配或已失权。":"暂无分配作品。"}</p>}</section>
        </div>}
      </fieldset>}
    </main>
  </div>;
}
