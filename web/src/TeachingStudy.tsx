import {useEffect,useState} from "react";
import {date,hasText,labels,problemText,values,type Learner,type Lesson,type Message,type Problem,type Staff,type Student} from "./teachingTypes";
import type {Send} from "./useService";

function Question({data:d,send}:{data:Learner;send:Send}){
  return <form onSubmit={e=>{
    const f=values(e);
    const pair=(k:string)=>!f.get(k)?null:f.get(k)==="yes";
    const n=(k:string)=>!hasText(f,k)?null:Number(f.get(k));
    const problem={topic:f.get("topic"),a:n("a"),b:n("b"),t:n("t"),origin:pair("origin"),unit:pair("unit"),continuous:pair("continuous"),claim:n("claim")};
    send("sessions/"+d.thread+"/questions",{problem,control:d.control,membership:d.membership,exam_revision:d.exam_revision,phase:d.phase});
  }}>
    <div className="tc-title"><h2>连续矩形卷积</h2><small>受控答疑 · 合成题</small></div>
    <p>按题面选择条件。留空会先补问，条件或数值有冲突时转交教师。</p>
    <div className="tc-two"><label>要解决的问题<select name="topic"><option value="overlap">计算重叠长度</option>
      <option value="shift">翻转与平移</option><option value="other">其他题型 · 转教师</option></select></label>
      <label>已有结论（选填）<input name="claim" placeholder="填入待核对数值" type="number" min="-1000" max="1000"/></label></div>
    <div className="tc-three">{["a","b","t"].map((k,i)=><label key={k}>{["宽度 a","宽度 b","求值时刻 t"][i]}
      <input type="number" min={i===2?-200:1} max={i===2?300:100} name={k} defaultValue={i===2?3:2}/>
    </label>)}</div>
    <div className="tc-three">{["origin","unit","continuous"].map((k,i)=><label key={k}>{["均从零开始","高度均为 1","连续时间"][i]}
      <select name={k} defaultValue=""><option value="">待确认</option><option value="yes">是</option><option value="no">否</option></select>
    </label>)}</div>
    <button className="wf-primary">提交问题</button>
  </form>;
}

function Overlap({q}:{q:Problem}){
  if(q.a==null||q.b==null||q.t==null||q.topic!=="overlap")return null;
  const a=q.a,b=q.b,t=q.t,lo=Math.min(0,t-b),hi=Math.max(t,a),left=Math.max(0,t-b),right=Math.min(a,t);
  const x=(v:number)=>65+450*(v-lo)/(hi-lo);
  return <figure className="tc-graph">
    <svg role="img" viewBox="0 0 580 155" aria-label={"两段支撑区间，交叠长度 "+Math.max(0,right-left)}>
      {[0,1,2].map((i)=><line key={i} x1="65" x2="515" y1={30+i*48} y2={30+i*48} stroke="#bed1db" strokeDasharray="4 3"/>)}
      <text x="10" y="36">原段</text><text x="10" y="84">平移</text><text x="10" y="132">重叠</text>
      {[[0,a],[t-b,t],[left,right]].map(([l,r],i)=>r>l&&<g key={i}>
        <rect x={x(l)} y={18+i*48} height="24" width={x(r)-x(l)} rx="4" fill={["#30658c","#087769","#da882d"][i]}/>
        <text x={x(l)-6} y={36+i*48} textAnchor="end">{l}</text><text x={x(r)+6} y={36+i*48}>{r}</text>
      </g>)}
    </svg><figcaption>t = {t} 时的支撑区间 · 重叠长度 {Math.max(0,right-left)}</figcaption>
  </figure>;
}

function Messages({data:d,send}:{data:Learner;send:Send}){
  return <div className="tc-group">
    {!!d.history?.length&&<h2>我的提问</h2>}
    {d.history?.map((m:Message)=><article key={m.id} className="tc-record">
      <div className="tc-title"><h3>{problemText(m.problem)}</h3><small>{labels[m.outcome]}</small></div>
      <time>{date(m.at)}</time>
      {m.correction&&<p className="tc-hint">已更正 · {m.correction.reason}</p>}
      {m.parts.map((p,i)=><p key={i}>{p}</p>)}
      {m.parts.length===2&&m.outcome==="verified"&&<Overlap q={m.problem}/>}
      {m.more&&<button className="wf-primary" onClick={()=>send("answers/"+m.id+"/next",{membership:d.membership,cursor:m.cursor})}>
        {m.cursor?"核验并查看推导":"核验并查看答复"}</button>}
      {m.correction&&!m.correction.received&&<button onClick={()=>send("answers/"+m.id+"/receipts",{membership:d.membership})}>确认收到更正</button>}
      {m.correction?.received&&<p>已确认收到本次更正。</p>}
    </article>)}
  </div>;
}

function Reader({data:d}:{data:Learner}){
  const [choice,set]=useState<{p:Lesson;mode:string}>();
  const [content,show]=useState("");
  const p=d.pages?.find(x=>x.version===choice?.p.version&&x.permit===choice.p.permit);
  useEffect(()=>{
    show("");
    if(!p||!choice)return;
    const controller=new AbortController();
    const url="/api/v1/classes/"+d.class_id+"/materials/"+p.version+"/"+choice.mode+"?membership="+d.membership+"&permit="+p.permit;
    void fetch(url,{signal:controller.signal,cache:"no-store",redirect:"error"}).then(async r=>{
      const value=r.ok?(await r.json()).body:"该资料已不可用，请刷新。";
      if(!controller.signal.aborted)show(value);
    }).catch(()=>{if(!controller.signal.aborted)show("无法核验，请重新读取。")});
    return ()=>controller.abort();
  },[choice,p?.version,d.membership,d.class_id]);
  return <section className="wf-panel">
    <h2>我的资料</h2><p>仅展示本班当前可用版本。</p>
    {d.pages?.map(q=><div className="tc-source" key={q.version}>
      <button className="tc-link" aria-pressed={p===q} onClick={()=>{show("");set({p:q,mode:"preview"})}}>{q.label}</button>
      <button aria-label={q.label+"附件"} onClick={()=>{show("");set({p:q,mode:"attachment"})}}>附件</button>
    </div>)}
    {p&&<div className="tc-inset"><b>{p.label}</b><p>{content||"正在核验…"}</p>
      {p.playable&&choice?.mode==="preview"&&<video key={p.version} controls preload="metadata" aria-label="合成课程复习片"
        src={"/api/v1/classes/"+d.class_id+"/materials/"+p.version+"/stream?membership="+d.membership+"&permit="+p.permit}/>}
      <button onClick={()=>set(undefined)}>收起</button></div>}
  </section>;
}

export function Study({data:d,send}:{data:Learner;send:Send}){
  return <div className="tc-layout">
    <section className="wf-panel">
      {d.taken?<><h2>教师已接管</h2><p>本次答疑由私教教师处理，交还后可以提出新问题。</p></>:<Question data={d} send={send}/>}
      {d.notice&&<p className="wf-warn">有历史答复已更正，请查看新版依据并确认收悉。</p>}
      <Messages data={d} send={send}/>
    </section>
    <aside><Reader data={d}/>
      <section className="wf-panel"><h2>教师回复</h2>
        {!d.notes?.length?<p>还没有教师留言。</p>:d.notes.map(n=><article key={n.at} className="tc-record">
          <time>{date(n.at)}</time><p>{n.text}</p>
        </article>)}
      </section>
    </aside>
  </div>;
}

function Conversation({s,send}:{s:Student;send:Send}){
  const current="sessions/"+s.thread+"/";
  const open=s.questions?.filter(q=>q.waiting)??[];
  return <div className="tc-group">
    <div className="tc-title"><h2>{s.name}</h2><small>{s.taken?"教师已接管":s.study?"允许自习":"答疑关闭"}</small></div>
    <p>控制版 {s.control} · 有 {open.length} 个问题待处理</p>
    <form className="tc-inline" key={s.control} onSubmit={e=>{
      const f=values(e);
      send(current+(s.taken?"handbacks":"takeovers"),{expected_revision:s.control,reason:hasText(f,"reason")});
    }}>
      <label>{s.taken?"交还依据":"接管依据"}<input required name="reason" maxLength={180}/></label>
      <button className="wf-primary" disabled={s.taken&&!s.study}>{s.taken?"明确交还":"接管答疑"}</button>
    </form>
    {s.taken&&s.study&&<form onSubmit={e=>{
      const f=values(e);
      send(current+"notes",{expected_revision:s.control,reason:hasText(f,"reason"),reply_to:f.get("target")||null});
      e.currentTarget.reset();
    }}>
      <label>答复对象<select name="target"><option value="">普通留言</option>{open.map(q=><option key={q.id} value={q.id}>
        {problemText(q.problem)} · {date(q.at)}</option>)}</select></label>
      <label>教师回复<input required name="reason" maxLength={180}/></label>
      <button>回复并保留接管</button>
    </form>}
    {s.questions?.map(q=><article key={q.id} className="tc-record">
      <div className="tc-title"><h3>{problemText(q.problem)}</h3><small>{q.waiting?"待回复":labels[q.outcome]}</small></div>
      <p>检索 {q.retrieved} 条 · 采用 {q.used} 条 · 已放行 {q.released} 段</p>
      {q.parts.map((p,i)=><p key={i}>{p}</p>)}
    </article>)}
    {s.practice?.items.filter(t=>t.hints.length>0).map(t=><article className="tc-record" key={t.id}>
      <h3>已给提示 · {t.text}</h3>{t.hints.map((h,i)=><p key={i}>{i+1}　{h}</p>)}
    </article>)}
  </div>;
}
export function Coach({data,send}:{data:Staff;send:Send}){
  const [chosen,choose]=useState("");
  const current=data.learners?.find(s=>s.student===chosen)??data.learners?.[0];
  return <section className="wf-panel"><h2>答疑会话</h2>
    <div className="tc-tabs">{data.learners?.map(s=><button key={s.student} aria-pressed={s===current} onClick={()=>choose(s.student)}>
      {s.name} · {s.questions?.filter(q=>q.waiting).length} 待回复</button>)}</div>
    {current&&<Conversation s={current} key={current.thread} send={send}/>}
  </section>;
}

export function Sources({data:d,role,send}:{data:Staff;role:string;send:Send}){
  const i=d.impact;
  const replacement=d.pages?.find(p=>p.code==="v33-128");
  return <section className="wf-panel"><h2>讲义与勘误</h2>
    {role==="manager"&&<p>讲义第 128 页与运营稿使用同一来源。停用后请到<a href="/rights-lab">撤权追查</a>查证已采用稿件。</p>}
    {d.pages?.map(p=><div className="tc-record" key={p.version}>
      <b>{p.label}</b>
      {role==="manager"&&["v32-128","recording"].includes(p.code)&&<form className="tc-inline" onSubmit={e=>{
        const f=values(e);send("teaching/stops",{code:p.code,expected_revision:p.permit,reason:hasText(f,"reason")});
      }}>
        <label>停用依据<input name="reason" maxLength={180} required/></label><button>停用此版本</button>
      </form>}
    </div>)}
    {i&&<div className="tc-inset"><h3>第 128 页已停用</h3><p>{date(i.at)}　{i.reason}</p>
      <p>待更正 {i.pending??i.worklist?.length}　已更正 {i.corrected}　已确认收悉 {i.notified}　未放行 {i.unreleased}　题解 {i.solutions.length}　运营版本 {i.publications}</p>
      {i.candidate&&<form onSubmit={e=>{const f=values(e);send("teaching/replacements",{version:i.candidate!.version,stop:i.stop,reason:hasText(f,"reason")})}}>
        <h3>{i.candidate.label} · 待核准</h3><p>{i.candidate.text}</p>
        <label>题解与讲义复核依据<input name="reason" required maxLength={180}/></label>
        <button>核准更正版及题解</button>
      </form>}
      {!i.approved&&role==="coach"&&<p>请等待任课教师核准新讲义和题解。</p>}
      {i.approved&&replacement&&i.worklist?.map(w=><form className="tc-record" key={w.id} onSubmit={e=>{
        const f=values(e);send("answers/"+w.id+"/corrections",{stop:i.stop,version:replacement.version,reason:hasText(f,"reason")});
      }}>
        <h3>{w.name} · {problemText(w.problem)}</h3><p>按 {replacement.label} 重新复算。考试中延期，离班仅显示提醒。</p>
        <label>更正原因<input name="reason" maxLength={180} required/></label><button>核准并更正答复</button>
      </form>)}
    </div>}
  </section>;
}
