import {useEffect, useRef, useState} from "react";
import "./campaign.css";

const labels = {returned:"退修", pending:"待审", signed:"已签待交付", lookup:"查原回执",
  confirmed:"已确认", withdrawal:"撤回处理中", withdrawn:"已撤回", blocked:"许可暂停"};
const channels: Record<string,string> = {XHS:"小红书", WX:"微信公众号", ZH:"知乎", DY:"抖音", BL:"哔哩哔哩"};
type Item = {channel:string; item:number; revision:number; status:keyof typeof labels};
type Batch = {signed:number; published:number; items:Item[]};

export function Campaign() {
  const [batch,setBatch] = useState<Batch>();
  const [note,setNote] = useState("正在核对交付记录");
  const [todo,setTodo] = useState(false);
  const serial = useRef(0);
  async function refresh() {
    const ticket=++serial.current;
    setBatch(undefined);
    setNote("正在核对交付记录");
    try {
      const response=await fetch("/api/v1/campaign/deliveries", {
        cache:"no-store", redirect:"error", signal:AbortSignal.timeout(5000),
      });
      const data=await response.json();
      if (ticket!==serial.current) return;
      if ([401,404].includes(response.status)) setNote("当前账号无法查看这个批次");
      else if (response.ok && Array.isArray(data.items)) setBatch(data);
      else setNote("交付记录暂时不可用");
    } catch {
      if (ticket===serial.current) setNote("核对超时或连接中断");
    }
  }
  useEffect(()=>{
    void refresh();
    const reset=()=>{
      if (document.hidden) {serial.current++;setBatch(undefined);setNote("等待重新核对");}
      else void refresh();
    };
    document.addEventListener("visibilitychange", reset);
    return ()=>{serial.current++;document.removeEventListener("visibilitychange",reset);};
  },[]);
  const items=batch?.items.filter(i=>!todo || i.status!=="confirmed") ?? [];
  return <main className="wrap campaign">
    <div className="bar"><h1>渠道交付</h1><button onClick={refresh}>刷新进度</button></div>
    <p>五渠道联调　/　模拟批次　·　仅查看，不向平台发送</p>
    {!batch ? <section role="status">{note}</section> : <>
      <div className="metrics">
        <section>已签认<strong>{batch.signed} / {batch.items.length}</strong></section>
        <section>已确认模拟发布<strong>{batch.published} / {batch.items.length}</strong></section>
      </div>
      <div className="bar"><h2>作品清单</h2>
        <button aria-pressed={todo} onClick={()=>setTodo(!todo)}>{todo?"显示全部":"只看待处理"}</button>
      </div>
      {items.length===0 && <p>当前筛选没有作品</p>}
      <ul>{items.map(i=>{
        const key=i.channel+"-"+(i.item===1?"A":i.item===2?"B":i.item);
        return <li key={key}><b>{key}</b><span>{channels[i.channel]??i.channel}</span>
          <span>第 {i.revision} 版</span><em data-status={i.status}>{labels[i.status]}</em></li>;
      })}</ul>
      {items.some(i=>i.status==="lookup") && <p>回执待核时，请查原交付记录，避免再次发送。</p>}
    </>}
  </main>;
}
