import {useState} from "react";
import {date,errors,hasText,keyOf,labels,samePoint,values,type Claim,type Grade,type Learner,type Paper,
  type Staff,type Student} from "./teachingTypes";
import {Assignments} from "./TeachingPractice";
import type {Send} from "./useService";

function Grades({grades,pending}:{grades:Grade[];pending?:Claim}){
  return <div className="tc-group">
    {pending&&<p className="wf-warn">评分点 {keyOf(pending)} 正在复核 · {pending.reason}</p>}
    {grades.slice().reverse().map((v,i)=><details key={v.id} open={i===0}>
      <summary>第 {v.revision} 版签分 · {v.total} 分　{date(v.at)}</summary>
      {v.points.map(p=><p key={keyOf(p)}>评分点 {keyOf(p)}　{p.units} / {p.max}　{p.error?errors[p.error]:"正确"} · {p.reason}</p>)}
    </details>)}
  </div>;
}

export type AnswerDraft={answers:Record<string,string>;update:(name:string,value:string)=>void};
function Submit({data,paper:p,send,draft}:{data:Learner;paper:Paper;send:Send;draft:AnswerDraft}){
  return <form autoComplete="off" onSubmit={e=>{
    const f=values(e);
    send("exam-attempts/"+p.id+"/submissions",{membership:data.membership,version:p.version,
      answers:p.points!.map(v=>({slot:v.slot,point:v.point,value:hasText(f,keyOf(v))}))});
  }}>
    {p.questions?.map(q=><article key={q.slot} className="tc-record">
      <h3>第 {q.slot} 题</h3><p>{q.prompt}</p>
      <div className="tc-two">{p.points?.filter(v=>v.slot===q.slot).map(v=><label key={keyOf(v)}>
        {v.label} · {v.max} 分<input name={keyOf(v)} maxLength={180} required
          value={draft.answers[keyOf(v)]??""} onChange={e=>draft.update(keyOf(v),e.currentTarget.value)}/>
      </label>)}</div>
    </article>)}
    <p>未交答案仅暂存于当前页面。重新加载或关闭页面会丢失草稿。每人只收一份答卷，响应中断时先查回执。</p>
    <button className="wf-primary">确认交卷</button>
  </form>;
}

export function MyExam({data,send,draft}:{data:Learner;send:Send;draft:AnswerDraft}){
  const p=data.paper;
  if(!p)return <section className="wf-panel"><h2>考试与成绩</h2><p>当前没有已安排的考试。</p></section>;
  const grade=p.grades?.at(-1);
  return <section className="wf-panel">
    <div className="tc-title"><h2>随堂测验</h2><small>{labels[data.phase]}</small></div>
    <p>开考 {date(p.start)}　收卷 {date(p.due)}　计划解除 {date(p.release)}</p>
    {!data.study&&<p className="wf-warn">考试限制生效。答疑、讲义与复练已关闭，交卷后仍需等待解除。</p>}
    {p.receipt?<div className="tc-inset"><h3>答卷已收妥</h3><p>{date(p.receipt.at)}</p><p>回执号 {p.receipt.receipt}</p></div>:
      p.questions?<Submit data={data} paper={p} send={send} draft={draft}/>:<p>{data.phase==="upcoming"?"开考后展示题目。":"未查到交卷记录，已停止收卷。"}</p>}
    {p.grades?.length?<Grades grades={p.grades} pending={p.pending}/>:null}
    {p.receipt&&data.study&&!grade&&<p>等待教师签分。</p>}
    {grade&&!p.pending&&<form onSubmit={e=>{
      const f=values(e);
      const point=grade.points.find(v=>keyOf(v)===f.get("point"))!;
      send("grades/"+grade.id+"/appeals",{receipt:p.receipt!.id,slot:point.slot,point:point.point,
        membership:data.membership,reason:hasText(f,"reason")});
    }}>
      <div className="tc-two"><label>申请复核的评分点<select name="point">
        {grade.points.map(v=><option key={keyOf(v)} value={keyOf(v)}>{keyOf(v)} · {v.units} / {v.max} 分</option>)}
      </select></label><label>申诉理由<input required name="reason" maxLength={180}/></label></div>
      <button>提交申诉</button>
    </form>}
  </section>;
}

function local(minutes:number){
  const now=new Date();
  return new Date(now.valueOf()+(minutes-now.getTimezoneOffset())*60000).toISOString().slice(0,16);
}
function Schedule({data:d,send}:{data:Staff;send:Send}){
  const [students,choose]=useState<string[]>([]);
  const [questions,select]=useState<string[]>([]);
  const [dates]=useState(()=>[local(0),local(40),local(50)]);
  const [error,alert]=useState("");
  return <form onSubmit={e=>{
    const f=values(e);
    const [start,due,release]=["start","due","release"].map(n=>new Date(hasText(f,n)));
    if(!(start<due&&due<=release&&due>new Date())){
      alert("请检查开考、收卷和解除时点，收卷时间须晚于当前时间。");
      return;
    }
    send("exams",{students,start:start.toISOString(),due:due.toISOString(),release:release.toISOString(),
      questions:questions.map(code=>({code,scale:d.bank!.find(q=>q.code===code)!.criteria.map((_,i)=>Number(f.get(code+i)))}))});
  }}>
    <div className="tc-title"><h2>安排随堂测验</h2><small>已审核题库</small></div>
    <p>只对勾选的在班学员生效。时间按本机时区输入，服务端校验开考与解除。</p>
    <h3>考试名单</h3>
    <div className="tc-list">{d.learners?.map(s=><label className="tc-check" key={s.student}>
      <input type="checkbox" disabled={!s.active} checked={students.includes(s.student)}
        onChange={e=>choose(e.target.checked?[...students,s.student]:students.filter(p=>p!==s.student))}/>
      {s.name}{!s.active&&"（离班）"}
    </label>)}</div>
    <div className="tc-three">{["start","due","release"].map((name,i)=><label key={name}>
      {["开考时间","收卷时间","解除时间"][i]}<input type="datetime-local" required name={name} defaultValue={dates[i]}/>
    </label>)}</div>
    <h3>题目与评分量表</h3>
    {d.bank?.map(q=><div className="tc-item" key={q.code}>
      <label className="tc-check"><input type="checkbox" checked={questions.includes(q.code)}
        onChange={e=>select(e.target.checked?[...questions,q.code]:questions.filter(p=>p!==q.code))}/>{q.prompt}</label>
      {questions.includes(q.code)&&<div className="tc-two">{q.criteria.map((label,i)=><label key={label}>{label} · 满分
        <input type="number" name={q.code+i} required min="1" max="100" defaultValue={q.criteria.length>1?(i?2:3):5}/>
      </label>)}</div>}
    </div>)}
    {error&&<p className="wf-warn">{error}</p>}
    <button className="wf-primary" disabled={!students.length||!questions.length}>确认组卷 · {questions.length} 题 {students.length} 人</button>
  </form>;
}

function Signing({data:d,student:s,send,moderator}:{data:Staff;student:Student;send:Send;moderator:boolean}){
  const last=s.grades?.at(-1);
  const points=d.points!.filter(p=>!moderator||!!s.pending&&samePoint(s.pending,p));
  const [problem,setProblem]=useState("");
  return <form onSubmit={e=>{
    const f=values(e);
    const marks=points.map(p=>({slot:p.slot,point:p.point,units:Number(f.get(keyOf(p)+"units")),
      error:f.get(keyOf(p)+"error")||null,reason:hasText(f,keyOf(p)+"reason")}));
    if(marks.some((m,i)=>(m.units===points[i].max)!==(m.error===null))){
      setProblem("满分项目请选择正确，扣分项目须标明错因。");return;
    }
    const body={receipt:s.receipt!.id,version:d.version,expected_revision:last?.revision??0,marks,reason:hasText(f,"reason")};
    if(moderator)send("grades/"+last!.id+"/revisions",{...body,appeal:s.pending!.id});
    else send("submissions/"+s.receipt!.id+"/grades",body);
  }}>
    <h3>{moderator?"仅改判争议评分点":"逐项签分"}</h3>
    {points.map(p=><div className="tc-item" key={keyOf(p)}>
      <b>{keyOf(p)}　{p.label} · 满分 {p.max}</b>
      <p>{d.questions!.find(q=>q.slot===p.slot)?.prompt}</p>
      <p>原答　{s.answers!.find(a=>samePoint(a,p))?.value}</p>
      <div className="tc-three">
        <label>得分 {keyOf(p)}<input type="number" required name={keyOf(p)+"units"} min="0" max={p.max}/></label>
        <label>错因 {keyOf(p)}<select name={keyOf(p)+"error"}><option value="">正确</option>
          {Object.entries(errors).map(([key,text])=><option key={key} value={key}>{text}</option>)}
        </select></label>
        <label>分项依据 {keyOf(p)}<input required maxLength={180} name={keyOf(p)+"reason"}/></label>
      </div>
    </div>)}
    <label>签认意见<input required maxLength={180} name="reason"/></label>
    {problem&&<p className="wf-warn">{problem}</p>}
    <button className="wf-primary">{moderator?"签认改判":"确认签分"}</button>
  </form>;
}

function Review({data,student:s,send,moderator}:{data:Staff;student:Student;send:Send;moderator:boolean}){
  if(!s.receipt)return <div className="tc-group"><h3>{s.phase==="closed"||s.phase==="holding"?"缺交 · 先核送达":"尚未交卷"}</h3>
    <p>考试通知　{labels[s.notice]}</p>
    {["closed","holding"].includes(s.phase)&&s.notice!=="delivered"&&<form onSubmit={e=>{
      const f=values(e);
      send("teaching/notices/"+s.student,{expected_revision:s.notice_revision,status:f.get("status"),reason:hasText(f,"reason")});
    }}>
      <div className="tc-two"><label>核查结果<select name="status" defaultValue="unknown">
        <option value="unknown">未知</option><option value="delivered">已送达</option><option value="not_delivered">未送达</option>
      </select></label><label>送达证据<input name="reason" maxLength={180} required/></label></div>
      <button>登记核查</button></form>}
  </div>;
  if(s.blocked)return <p className="wf-warn">关联题解已停用。核准更正版后再复核分项。</p>;
  if(!s.answers)return <p>答卷已收妥，考试解除后开放签分。</p>;
  return <div className="tc-group">
    <p>{s.name} · 收卷时间 {date(s.receipt.at)}</p>
    {!!s.grades?.length&&<Grades grades={s.grades} pending={s.pending}/>}
    {s.candidate?<details open={!s.candidate.late}><summary>量表候选 · 离线模拟{s.candidate.late?" · 迟到已隔离":""}</summary>
      {s.candidate.points.map(p=><p key={keyOf(p)}>{keyOf(p)}　建议 {p.units} 分 · {p.error?errors[p.error]:"正确"} · {p.basis}</p>)}
    </details>:!moderator&&<button onClick={()=>send("submissions/"+s.receipt!.id+"/candidates",{version:data.version})}>
      生成量表候选</button>}
    {moderator||!s.grades?.length?<Signing data={data} student={s} send={send} moderator={moderator}/>:
      <Assignments student={s} send={send}/>}
  </div>;
}

export function ManageExam({data:d,send,moderator}:{data:Staff;send:Send;moderator:boolean}){
  const [selected,select]=useState("");
  const current=d.learners?.find(s=>s.student===selected)??d.learners?.[0];
  return <section className="wf-panel">
    {!d.exam&&!moderator?<Schedule data={d} send={send}/>:!current?<><h2>申诉复核</h2><p>当前没有待处理的申诉。</p></>:<>
      <div className="tc-title"><h2>{moderator?"复核原判":"测验进度"}</h2><small>{labels[current.phase]}</small></div>
      <p>开考 {date(d.start)}　收卷 {date(d.due)}　计划解除 {date(d.release)}</p>
      {!moderator&&["exam","holding"].includes(current.phase)&&<details>
        <summary>教师提前结束并解除限制</summary>
        <form className="tc-inline" onSubmit={e=>{
          const f=values(e);
          send("exams/"+d.exam+"/closures",{version:d.version,expected_revision:current.revision,reason:hasText(f,"reason")});
        }}><label>解除依据<input required maxLength={180} name="reason"/></label><button>结束并解除</button></form>
        <p>本次操作将对名单内所有学员停止收卷。</p>
      </details>}
      <div className="tc-tabs">{d.learners?.map(s=><button key={s.student} aria-pressed={current===s} onClick={()=>select(s.student)}>
        {s.name} · {s.pending?"待复核":s.grades?.length?s.grades.at(-1)!.total+" 分":s.receipt?"已交":"未交"}</button>)}</div>
      <Review data={d} student={current} send={send} moderator={moderator} key={current.student+"-"+current.pending?.id}/>
    </>}
  </section>;
}
