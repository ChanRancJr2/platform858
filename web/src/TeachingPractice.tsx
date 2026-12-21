import {useState} from "react";
import {errors,labels,date,values,hasText,type Learner,type Student,type Practice,type Task,type Suggestion} from "./teachingTypes";
import type {Send} from "./useService";

function Summary({practice}:{practice:Practice}){
  const x=practice.score;
  return <div className="tc-score">
    <div><span>独立正确率 · 近 30 天</span><b>{x.rate===null?"暂无可计算题目":x.correct+" / "+x.eligible}</b></div>
    <div><p>布置 {x.assigned}　已交 {x.submitted}　缺交 {x.missing}</p><p>已看提示 {x.seen}　曝光未知 {x.unknown}</p>
      <p>按首答计算，已看提示和提示记录不全的题不计入分子、分母。</p></div>
  </div>;
}

function Evidence({task:t}:{task:Task}){
  return <><div className="tc-title"><h3>第 {t.slot} 题 · {errors[t.error]}</h3><small>{t.hint==="unknown"?"提示曝光未知":labels[t.hint]}</small></div>
    <p>{t.text}</p>
    {t.hints.map((h,i)=><p key={i} className="tc-hint">提示 {i+1}　{h}</p>)}
    {t.answers.map((a,i)=><p key={i}>{i?"订正 "+i:"首答"}　{a}</p>)}
    {t.decisions.length>0&&<p>教师签认　{t.decisions.map(x=>x?"正确":"有误").join(" → ")}</p>}
  </>;
}

function Work({t,data,send}:{t:Task;data:Learner;send:Send}){
  const path="practices/"+t.id+"/";
  const base={membership:data.membership,control:data.control,expected_revision:t.revision};
  return <article className="tc-record"><Evidence task={t}/>
    {!t.valid?<p className="wf-warn">本题已暂停，原作答保留。</p>:data.taken?<p>教师接管中，暂不开放提示与新作答。</p>:
      t.can_ack?<button onClick={()=>send(path+"exposures",base)}>我已看到提示 {t.hints.length}</button>:
      t.hint==="unknown"?<p>曝光证据待核，请联系教师。</p>:<>
      <form className="tc-inline" key={t.answers.length} onSubmit={e=>{
        const f=values(e);
        send(path+"answers",{...base,kind:t.first?"correction":"first",value:hasText(f,"answer")});
      }}>
        <label>{t.first?"填写订正":"独立作答"}<input name="answer" maxLength={180} required autoComplete="off"/></label>
        <button className="wf-primary">{t.first?"保存订正":"提交首答"}</button>
      </form>
      {t.hints.length<t.tiers&&<button className="tc-link" onClick={()=>send(path+"hints",{...base,tier:t.hints.length+1})}>
        查看提示 {t.hints.length+1} · 本题将不计入独立正确率</button>}
    </>}
  </article>;
}
export function Exercises({data,send}:{data:Learner;send:Send}){
  if(!data.practice)return null;
  return <section className="wf-panel"><h2>复练本</h2><Summary practice={data.practice}/>
    {!data.practice.items.length&&<p>还没有教师确认发放的复练题。</p>}
    {data.practice.items.map(t=><Work key={t.id} t={t} data={data} send={send}/>)}
  </section>;
}

function Choice({student:s,item:p,send}:{student:Student;item:Suggestion;send:Send}){
  const [selected,setSelected]=useState(p.choices.slice(0,3).map(q=>q.id));
  const latest=s.grades!.at(-1)!;
  return <form className="tc-record" onSubmit={e=>{
    const approve=(e.nativeEvent as SubmitEvent).submitter?.getAttribute("value")==="send";
    const form=values(e);
    if(!hasText(form,"reason"))return;
    send("remedial-assignments",{student:s.student,receipt:s.receipt!.id,sign:latest.id,slot:p.slot,point:p.point,
      error:p.error,reason:hasText(form,"reason"),approved:approve,questions:approve?selected:[]});
  }}>
    <h3>第 {p.slot} 题 · {errors[p.error]}复练建议</h3>
    <p>依据第 {latest.revision} 版签分。可更换题目，本次只处理 {s.name}。</p>
    {p.choices.map(q=><label key={q.id} className="tc-check"><input type="checkbox" checked={selected.includes(q.id)}
      onChange={e=>setSelected(e.target.checked?[...selected,q.id]:selected.filter(x=>x!==q.id))}/>{q.text}</label>)}
    <label>选题依据<input required name="reason" maxLength={180}/></label>
    <div className="wf-actions"><button value="send" className="wf-primary" disabled={!selected.length}>确认发放 {selected.length} 题</button>
      <button value="decline">拒绝这组建议</button></div>
  </form>;
}

export function Assignments({student:s,send}:{student:Student;send:Send}){
  if(!s.practice)return null;
  return <div className="tc-group">
    <h2>逐人复练</h2>
    <Summary practice={s.practice}/>
    {s.pending&&<p className="wf-warn">申诉未结，暂停本次发放。</p>}
    {s.suggestions?.map(p=><Choice key={s.grades!.at(-1)!.id+"-"+p.slot+"-"+p.point} student={s} item={p} send={send}/>)}
    {s.practice.items.map(t=><article className="tc-record" key={t.id}>
      <Evidence task={t}/><p>{t.received?"本组已有学员操作":"送达待核，勿重发"}　{t.valid?"有效":"本题暂停"}</p>
      {t.first!==null&&<form key={t.decisions.length} onSubmit={e=>{
        const f=values(e);
        send("practices/"+t.id+"/decisions",{student:s.student,first:t.first,expected_revision:t.decisions.length,
          correct:f.get("verdict")==="yes",reason:hasText(f,"reason")});
      }}>
        <p className="tc-hint">已审依据　{t.basis}</p>
        <div className="tc-two"><label>首答判定<select required name="verdict" defaultValue="">
          <option value="" disabled>请选择</option><option value="yes">正确</option><option value="no">有误</option>
        </select></label><label>判定依据<input required name="reason" maxLength={180}/></label></div>
        <button>{t.decisions.length?"追加改判":"签认首答"}</button>
      </form>}
    </article>)}
    <p>统计截止 {date(s.practice.score.as_of)}</p>
  </div>;
}
