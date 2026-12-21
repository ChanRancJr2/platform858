import {useEffect,useRef,useState} from "react";

// The stream carries hints only. Only an authenticated GET can validate the current view.
export const unavailable="无法确认当前权限，已收起内容。请重新读取。";
export function useProgress(task:string|undefined,cursor:string|undefined,reload:()=>void,lose:()=>void){
  const [status,show]=useState("");
  const actions=useRef({reload,lose});
  useEffect(()=>{actions.current={reload,lose}});
  useEffect(()=>{
    show("");
    if(!task||!cursor)return;
    const base="/api/v1/tasks/"+task+"/";
    const abort=new AbortController();
    let stream:EventSource|undefined;
    let timer=0,closed=false,polling=false,checking=false,again=false,round=0;
    function stop(){
      closed=true;
      stream?.close();
      clearTimeout(timer);
      abort.abort();
    }
    function lost(){
      if(closed)return;
      stop();
      actions.current.lose();
    }
    async function check(){
      if(closed)return;
      if(checking){again=true;return}
      checking=true;
      try{
        const res=await fetch(base+"progress",{cache:"no-store",redirect:"error",
          signal:AbortSignal.any([abort.signal,AbortSignal.timeout(5000)])});
        if(!res.ok)throw new Error();
        const next=await res.json();
        if(closed)return;
        if(next.task_id!==task||!Number.isInteger(next.revision)||!/^[0-9a-f]{64}$/.test(next.cursor))throw new Error();
        if(next.cursor!==cursor){
          stop();
          actions.current.reload();
          return;
        }
        if(!polling)show("进度已连接");
      }catch{lost()}
      finally{
        checking=false;
        if(!closed){
          if(again){again=false;void check()}
          else if(polling){
            clearTimeout(timer);
            timer=window.setTimeout(++round>=3?connect:check,2000);
          }
        }
      }
    }
    function fallback(){
      if(closed||polling)return;
      stream?.close();
      polling=true;
      show("连接中断，正在定时核对进度");
      void check();
    }
    function heartbeat(){
      clearTimeout(timer);
      timer=window.setTimeout(fallback,16000);
    }
    function connect(){
      if(closed)return;
      round=0;
      polling=false;
      if(!window.EventSource){fallback();return}
      const next=new EventSource(base+"events");
      stream=next;
      heartbeat();
      for(const name of ["task.ready","task.changed"])next.addEventListener(name,()=>{
        if(!closed&&next===stream&&!polling){heartbeat();void check()}
      });
      next.addEventListener("task.alive",heartbeat);
      next.addEventListener("access.lost",lost);
      next.addEventListener("task.unavailable",lost);
      next.onerror=()=>{if(next===stream)fallback()};
    }
    connect();
    window.addEventListener("pagehide",lost);
    return ()=>{stop();window.removeEventListener("pagehide",lost)};
  },[task,cursor]);
  return task&&cursor?status:"";
}
