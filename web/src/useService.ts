import {useEffect, useRef, useState} from "react";

export type Send=(path:string,body:object)=>void;
const api="/api/v1/";
type Result={operation_id:string;resource_id:string;state:string;action:string;revision:number};

type Options={
  live?:boolean;
  onDenied?:()=>void;
  recoveryPath?:(path:string)=>string;
  recover?:(path:string)=>Promise<string>;
};
export function useService<T extends {csrf:string}>(endpoint:string,labels:Record<string,string>,options:Options={}){
  const pendingKey="858.pending."+endpoint;
  const [data,setData]=useState<T>();
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(true);
  const [pending,setPending]=useState(!!sessionStorage.getItem(pendingKey));
  const lock=useRef(false);
  const generation=useRef(0);
  const describe=(r:Result)=>(labels[r.state]??"操作已记录")+"　·　第 "+r.revision+" 版";
  function clear(){
    sessionStorage.removeItem(pendingKey);
    if(options.recover)sessionStorage.removeItem(pendingKey+".check");
    setPending(false);
  }
  async function load(rev:number,message=""){
    const key=sessionStorage.getItem(pendingKey);
    const check=options.recover?sessionStorage.getItem(pendingKey+".check"):null;
    if(key&&check&&options.recover){
      message=await options.recover(check);
      if(rev===generation.current)clear();
    }else if(key){
      const found=await fetch(api+"operations/current",{cache:"no-store",redirect:"error",
        headers:{"Idempotency-Key":key},signal:AbortSignal.timeout(6000)});
      if(found.ok){
        const r=await found.json();
        if(r.operation_id&&rev===generation.current){
          message="已查回原记录　"+describe(r);
          clear();
        }
      }else{
        message="原操作尚未查清，请检查账号与权限。不会自动重发。";
      }
    }
    const res=await fetch(api+endpoint,{cache:"no-store",redirect:"error",signal:AbortSignal.timeout(6000)});
    const next=res.ok?await res.json():undefined;
    if(rev!==generation.current)return;
    if([401,403,404].includes(res.status))options.onDenied?.();
    setData(next);
    setNotice(res.ok?message:[401,404].includes(res.status)?"当前登录或岗位不可用。":"服务暂不可用，请重新读取。");
  }
  async function run(task:(rev:number)=>Promise<void>){
    if(lock.current)return;
    const rev=++generation.current;
    lock.current=true;
    setBusy(true);
    try{await task(rev)}
    catch{
      if(rev===generation.current){
        setData(undefined);
        setNotice(sessionStorage.getItem(pendingKey)?"响应中断，请查原操作。":"读取中断，请刷新。");
      }
    }finally{if(rev===generation.current){setBusy(false);lock.current=false}}
  }
  function refresh(){void run(rev=>load(rev))}
  const send:Send=(path,body)=>void run(async rev=>{
    if(!data||sessionStorage.getItem(pendingKey))return;
    const key=crypto.randomUUID();
    const recovery=options.recoveryPath?.(path);
    if(recovery)sessionStorage.setItem(pendingKey+".check",recovery);
    sessionStorage.setItem(pendingKey,key);
    setPending(true);
    const response=await fetch(api+path,{method:"POST",cache:"no-store",redirect:"error",
      headers:{"Content-Type":"application/json","X-CSRF-Token":data.csrf,"Idempotency-Key":key},
      body:JSON.stringify(body),signal:AbortSignal.timeout(12000)});
    if(response.status>=500)throw new Error();
    const result=await response.json();
    if(response.ok&&!result.operation_id)throw new Error();
    if(generation.current!==rev)return;
    clear();
    await load(rev,response.ok?describe(result):response.status===409?"当前版本或办理条件已变，请核对。":
      response.status===422?"字段或操作号有误，请核对输入。":"操作受限，请复核现权。");
  });
  useEffect(()=>{
    refresh();
    function restore(e:PageTransitionEvent){
      if(e.persisted){
        setData(undefined);
        lock.current=false;
        refresh();
      }
    }
    window.addEventListener("pageshow",restore);
    return ()=>{generation.current++;lock.current=false;window.removeEventListener("pageshow",restore)};
  },[endpoint]);
  useEffect(()=>{
    if(!options.live)return;
    let watching=false;
    async function check(){
      if(watching||lock.current||document.hidden||sessionStorage.getItem(pendingKey))return;
      const rev=generation.current;
      watching=true;
      try{
        const result=await fetch(api+endpoint,{cache:"no-store",redirect:"error",signal:AbortSignal.timeout(5000)});
        const next=result.ok?await result.json():undefined;
        if(rev===generation.current){
          if([401,403,404].includes(result.status))options.onDenied?.();
          setData(next);
          if(!next)setNotice("当前登录或岗位不可用。");
        }
      }catch{
        if(rev===generation.current){
          setData(undefined);
          setNotice("暂时无法复核权限，已收起内容。请刷新。");
        }
      }finally{watching=false}
    }
    function hide(){
      generation.current++;
      lock.current=false;
      setData(undefined);
      setNotice("");
    }
    function change(){
      if(document.hidden)hide();
      else refresh();
    }
    const timer=window.setInterval(()=>void check(),3500);
    document.addEventListener("visibilitychange",change);
    window.addEventListener("pagehide",hide);
    return ()=>{
      clearInterval(timer);
      document.removeEventListener("visibilitychange",change);
      window.removeEventListener("pagehide",hide);
    };
  },[endpoint,options.live]);
  function conceal(message:string){
    if(lock.current)return;
    generation.current++;
    setData(undefined);
    setNotice(message);
  }
  return {data,busy,pending,refresh,send,notice,conceal};
}
