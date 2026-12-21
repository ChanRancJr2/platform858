import {useEffect,useState} from "react";
import {useService,type Send} from "./useService";
import {labels,roles,values,hasText,type Board,type Staff,type Learner} from "./teachingTypes";
import {ManageExam,MyExam,type AnswerDraft} from "./TeachingExam";
import {Exercises} from "./TeachingPractice";
import {Study,Coach,Sources} from "./TeachingStudy";
import "./workflow.css";
import "./teaching.css";

const receipt=/^exam-attempts\/[a-f0-9-]{36}\/receipt$/;
const opt={
  live:true,
  recoveryPath:(path:string)=>/^exam-attempts\/[a-f0-9-]{36}\/submissions$/.test(path)?path.replace(/submissions$/,"receipt"):"",
  async recover(path:string){
    if(!receipt.test(path))throw new Error();
    const res=await fetch("/api/v1/"+path,{cache:"no-store",redirect:"error",signal:AbortSignal.timeout(6000)});
    if(!res.ok)throw new Error();
    const data=await res.json();
    if(data.receipt?.id&&data.receipt.receipt)return "已查回原交卷回执，无需再次提交。";
    if(data.receipt!==null||typeof data.accepting!=="boolean")throw new Error();
    return data.accepting?"未查到答卷，仍在收卷时间内。请核对后再提交。":"未查到答卷，已停止收卷。";
  }
};
function Tabs({titles,index,set}:{titles:string[];index:number;set:(v:number)=>void}){
  return <div className="tc-tabs tc-menu">{titles.map((t,i)=><button key={i} aria-pressed={index===i} onClick={()=>set(i)}>{t}</button>)}</div>;
}
function StudentDesk({data:d,send,refresh,draft}:{data:Learner;send:Send;refresh:()=>void;draft:AnswerDraft}){
  const [index,set]=useState(0);
  const at=d.phase==="upcoming"?d.paper?.start:d.phase==="exam"?d.paper?.due:d.phase==="holding"?d.paper?.release:null;
  useEffect(()=>{
    if(!at)return;
    const wait=Date.parse(at)-Date.now();
    if(wait>2147483000||wait<0)return;
    const timer=window.setTimeout(refresh,wait+30);
    return ()=>clearTimeout(timer);
  },[at]);
  if(!d.member)return <section className="wf-panel">
    <h2>当前已离班</h2><p>{d.notice?"有历史答复已更正。请在恢复资格后查看。":"原班学习内容已关闭。"}</p>
  </section>;
  if(!d.study)return <MyExam data={d} send={send} draft={draft}/>;
  return <><Tabs titles={["讲义与答疑","考试与成绩","复练本"]} index={index} set={set}/>
    {index===0?<Study data={d} send={send}/>:index===1?<MyExam data={d} send={send} draft={draft}/>:<Exercises data={d} send={send}/>}
  </>;
}
function StaffDesk({role,data,send}:{role:string;data:Staff;send:Send}){
  const [index,set]=useState(0);
  if(role==="registrar")return <section className="wf-panel">
    <h2>班级成员</h2><p>离班即关闭原班正文。重入后重新核对当前资料版本及本人历史。</p>
    {data.learners?.map(s=><form className="tc-record" key={s.id+s.revision} onSubmit={e=>{
      const f=values(e);
      send("teaching/enrollments",{student:s.id,expected_revision:s.revision,active:!s.active,reason:hasText(f,"reason")});
    }}>
      <div className="tc-title"><h3>{s.name}</h3><small>{s.active?"在班":"离班"} · 第 {s.revision} 版</small></div>
      <div className="tc-inline"><label>变更原因<input name="reason" required maxLength={180}/></label>
        <button>{s.active?"确认离班":"重新入班"}</button></div>
    </form>)}
  </section>;
  if(role==="manager")return <Sources data={data} role={role} send={send}/>;
  if(role==="moderator")return <ManageExam data={data} moderator send={send}/>;
  return <>
    <Tabs titles={[role==="coach"?"学生会话":"考试管理","讲义与勘误"]} index={index} set={set}/>
    {index===1?<Sources data={data} role={role} send={send}/>:role==="coach"?<Coach data={data} send={send}/>:
      <ManageExam data={data} moderator={false} send={send}/>}
  </>;
}
export function Teaching(){
  const [saved,save]=useState<{scope:string;answers:Record<string,string>}>();
  const {data:d,notice,busy,send,pending,refresh}=useService<Board>("teaching",labels,{...opt,onDenied:()=>save(undefined)});
  const active=d?.role==="learner"&&d.data.member?d.data:null;
  const paper=active?.paper;
  // Retain only in this component, hidden until the same session and live assignment are revalidated.
  const scope=d&&active?.phase==="exam"&&paper?.questions&&!paper.receipt?
    JSON.stringify([d.csrf,active.class_id,active.thread,active.membership,active.exam_revision,paper.id,paper.version]):"";
  useEffect(()=>{
    if(d&&saved&&saved.scope!==scope)save(undefined);
  },[d,scope,saved]);
  const draft:AnswerDraft={
    answers:saved?.scope===scope?saved.answers:{},
    update(name,value){
      if(scope)save(prev=>({scope,answers:{...(prev?.scope===scope?prev.answers:{}),[name]:value}}));
    }
  };
  return <div className="wf tc">
    <header><div className="wf-wrap"><b>858 <span>教学工作区</span></b><small>隔离演练 · 合成数据</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div>
        <h1>{d?roles[d.role]:"教学工作区"}</h1>
        {active&&<p>{active.name}　·　{labels[active.phase]}　·　{active.taken?"教师接管":"信号与系统"}</p>}
      </div>
      <div className="wf-links"><a href="/workflow-lab">工作台</a>
        <button disabled={busy} onClick={refresh}>{pending?"查原操作":"刷新进度"}</button>
      </div></div>
      <div role="status">{notice}</div>
      <fieldset disabled={busy||pending}>
        {d?.role==="learner"?<StudentDesk data={d.data} send={send} refresh={refresh} draft={draft} key={d.data.membership}/>:
          d?<StaffDesk role={d.role} data={d.data} send={send}/>:null}
      </fieldset>
    </main>
  </div>;
}
