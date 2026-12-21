import { useEffect, useRef, useState } from "react";
import "./workflow.css";

type Entry = {
  target:string; source:"media"|"content"; label:string; role:string; state:string;
  revision:number; action:string|null; exception:boolean; note?:string;
};
type Snapshot = {
  role:string; count:number; exceptions:number; complete:boolean; gaps:string[]; items:Entry[];
  messages:{label:string;target:string}[];
  overview:{total:number;signed:number;published:number}|null;
};
const titles:Record<string,string> = {editor:"内容编辑",video_editor:"视频编辑",reviewer:"运营审批"};
const actions:Record<string,string> = {supplement:"补齐附件",retry:"查看原任务",lookup:"查原结果",prepare:"制作稿件",
  edit:"继续编辑",correct:"修订稿件",review:"审定稿件",deliver:"申请交付",check:"核对回执"};
const states:Record<string,string> = {failed:"转写明确失败",unknown:"结果待查证",running:"转写处理中",
  succeeded:"转写已完成",queued:"等待转写",review:"已送审",returned:"退修",draft:"草稿",signed:"已签认",brief:"待制作"};
const workLink=(id:string)=>"/workflow-lab?work="+encodeURIComponent(id);

export function Workbench(){
  const [data,setData]=useState<Snapshot>();
  const [original,setOriginal]=useState<Entry>();
  const [busy,setBusy]=useState(true);
  const [message,setMessage]=useState("");
  const [filter,setFilter]=useState(false);
  const generation=useRef(0);
  async function refresh(){
    const rev=++generation.current;
    setBusy(true);
    setData(undefined);
    setOriginal(undefined);
    setMessage("");
    try{
      const target=new URLSearchParams(location.search).get("task");
      const result=await fetch("/api/v1/workbench"+(target?"/media/"+encodeURIComponent(target):""),{
        cache:"no-store",redirect:"error",signal:AbortSignal.timeout(6500)});
      const body=result.ok?await result.json():null;
      if(generation.current!==rev)return;
      if(result.status===401||result.status===404){
        setMessage("当前账号无权查看，请核对登录与分派。");
      }else if(!body){
        setMessage("来源暂不可用，请重新查询。");
      }else if(target){
        setOriginal(body);
      }else{
        setData(body);
        if(!body.exceptions)setFilter(false);
      }
    }catch{
      if(generation.current===rev)setMessage("读取中断，请重新查询。");
    }finally{
      if(generation.current===rev)setBusy(false);
    }
  }
  useEffect(()=>{
    document.title="统一工作台 · 858";
    void refresh();
    const restore=(e:PageTransitionEvent)=>{if(e.persisted)void refresh()};
    window.addEventListener("pageshow",restore);
    return ()=>{generation.current++;window.removeEventListener("pageshow",restore)};
  },[]);
  const visible=data?.items.filter(item=>!filter||item.exception)??[];
  const gaps=data?.gaps.map(source=>source==="content"?"内容运营":"素材任务").join("、");
  return <div className="wf home">
    <header><div className="wf-wrap"><b>858 <span>信号与系统</span></b><small>隔离演练 · 合成数据</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head">
        <div><h1>{original?"素材任务":"统一工作台"}</h1>
        {data&&<p>{[...new Set([data.role,...data.items.map(x=>x.role)])].map(k=>titles[k]).join(" / ")}</p>}</div>
        <button disabled={busy} onClick={()=>void refresh()}>{busy?"查询中…":gaps||message?"重新查询":"刷新待办"}</button>
      </div>
      <div role="status">{message||(gaps&&data?"已获取 "+data.count+" 项，"+gaps+"暂不可用":"")}</div>
      {original&&<section className="wf-panel">
        <div className="wf-heading"><h2>{original.label} · 讲师转写</h2><span>版本 {original.revision}</span></div>
        <h3>{states[original.state]}</h3>
        <p>素材制作　/　视频编辑</p>
        <p>{original.state==="failed"?"请先核实原任务的失败证据和续做权限。":
          original.state==="unknown"?"结果尚未明确，只可查原结果。":"已读取来源的最新状态。"}</p>
        <p>查询不会发起转写或扣费。</p>
        <a href="/workbench-lab">返回统一工作台</a>
      </section>}
      {data&&<div className="home-grid">
        <section className="wf-panel">
          <div className="wf-heading"><h2>{data.complete?"我的待办":"已获取"} · {data.count}</h2>
            {data.exceptions>0&&<button aria-pressed={filter} onClick={()=>setFilter(!filter)}>
              {filter?"全部待办":"只看异常 · "+data.exceptions}</button>}</div>
          {visible.map(entry=><article key={[entry.source,entry.target,entry.action,entry.revision].join("/")}>
            <div><b>{entry.label}　{states[entry.state]}</b>
              <p>{entry.source==="media"?"素材制作":"内容运营"}　/　{titles[entry.role]}　·　V{entry.revision}</p>
              {entry.note&&<p>{entry.note}</p>}
            </div>
            <a href={entry.source==="media"?"/workbench-lab?task="+encodeURIComponent(entry.target):workLink(entry.target)}>
              {actions[entry.action!]}</a>
          </article>)}
          {data.complete&&data.count===0&&<p>暂无待办</p>}
        </section>
        {data.overview&&data.overview.total>0&&<aside className="wf-panel">
          <h2>本批作品</h2>
          <div className="wf-brief"><b>已签认 {data.overview.signed} / {data.overview.total}</b>
            <p>已确认交付 {data.overview.published} / {data.overview.total}</p></div>
          <a href="/workflow-lab">作品管理</a>
          {data.messages.length>0&&<><h3>消息 · {data.messages.length}</h3>
            {data.messages.map(m=><p key={m.target}><a href={workLink(m.target)}>{m.label} 由审批人核对回执</a></p>)}</>}
        </aside>}
      </div>}
    </main>
  </div>;
}
