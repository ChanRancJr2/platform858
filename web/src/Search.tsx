import { useState } from "react"
import { ArrowRight, BookOpen, DatabaseZap, Search, Sparkles } from "lucide-react"
import {api, Empty, key, Panel, Pill, Submit, Tabs, useAction} from "./core"
import type {Row} from "./core"

export function SearchPanel({technical=false}:{technical?:boolean}){
 const [value,setValue]=useState("在职考生一周怎么安排学习时间？")
 const [question,setQuestion]=useState("")
 const [generate,setGenerate]=useState(technical)
 const [result,setResult]=useState<Row>()
 const [step,setStep]=useState("hits")
 const {act,pending,track}=useAction()
 const start=()=>act(async()=>{
   const r=await api('/search',{query:value,module:technical?"platform":"data",explain:generate,key:key()})
   return track(r.job)
 },r=>{setQuestion(value);setResult(r);setStep("hits")})
 return <Panel title={technical?"检索与问答":"按问题找资料"} tools={<Pill>{technical?"本地推理":"当前资料库"}</Pill>}>
  <div className="pad stack">
   <form className="row search-form" onSubmit={e=>{e.preventDefault();void start()}}>
    <input required aria-label="检索问题" placeholder="输入一个咨询或复习问题" maxLength={240} value={value} onChange={e=>setValue(e.target.value)}/>
    <Submit waiting={pending} disabled={!value.trim()}><Search size={16}/>检索</Submit>
   </form>
   {technical&&<label className="check"><input type="checkbox" checked={generate} onChange={e=>setGenerate(e.target.checked)}/>让本机 Qwen 根据检索结果回答</label>}
   {result&&<>
    <div className="between wrap"><b>{question}</b><small>{result.count??0} 个片段 · {result.ms??0} ms · {result.cache?'向量缓存命中':'新查询'}</small></div>
    {result.answer&&<div className="note stack"><div><Sparkles size={16}/> <b>回答草稿</b></div><p className="article">{result.answer}</p>
      <small>{result.model} · {result.method||'原始结果'} · {result.citation} · {result.usage.prompt_tokens+result.usage.completion_tokens} Tokens</small></div>}
    {technical&&<><div className="muted mini">检索词　{result.rewritten||value}</div>
      <div className="row wrap flow">{result.trace.map((s:string,i:number)=><span key={s}>{i>0&&<ArrowRight size={12}/>} {s}</span>)}</div>
      <Tabs options={{hits:"重排结果",hybrid:"融合结果",bm25:"关键词",vector:"向量",graph:"关联路径"}} active={step} select={setStep}/></>}
    {(result[step]??[]).length===0?<Empty>当前检索范围内没有匹配资料。</Empty>:result[step].map((hit:Row,i:number)=>
     <div className="search-hit" key={i}><span className="rank">{i+1}</span>
      <div className="stack"><div className="between wrap"><b>{hit.title??hit.code}</b><small>{hit.location}{hit.revision?' · 第 '+hit.revision+' 版':''}</small></div>
       {hit.text?<><p>{hit.passage}</p><details><summary>展开原文</summary><div className="article">{hit.text}</div></details></>:
       <code>{hit.path.map((v:string)=>v.includes(':')?v:v.slice(0,8)).join(" → ")}</code>}
       {technical&&hit.score!=null&&<small>得分 {Number(hit.score).toFixed(5)}　{hit.code}</small>}
      </div></div>)}
   </>}
  </div>
 </Panel>
}
