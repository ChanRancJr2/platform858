import {useState} from "react"
import {ArrowUpRight, ChevronRight, Cpu, RefreshCw} from 'lucide-react'
import {api,Busy,Empty,Failure,go,Heading,key,kinds,labels,Modal,Panel,Pill,short,Stats,Submit,Table,Tabs,time,useAction,useDesk,useResource} from './core'
import type {Module,Row} from './core'
import {SearchPanel} from './Search'

function CallDetail({uid,close}:{uid:string;close:()=>void}){
 const {data,error}=useResource("/platform/calls/"+uid)
 return <Modal title={'模型调用 · '+short(uid)} onClose={close}>
  {error?<Failure message={error}/>:!data?<Busy/>:<div className="pad stack">
   <div className="between wrap"><b>{data.model}</b><Pill state={data.state}/></div>
   <dl>{Object.entries({任务:data.operation,版本:data.prompt_version,耗时:data.duration_ms+" ms",输入:data.tokens_in??"—",输出:data.tokens_out??"—",流式事件:data.events??"—",估算费用:expense(data.cost_micro_yuan)}).map(([n,k])=><div key={n}><dt>{n}</dt><dd>{String(k)}</dd></div>)}</dl>
   {data.tools?.length>0&&<section><h3>工具调用</h3><pre>{JSON.stringify(data.tools,null,2)}</pre></section>}
   {data.layers&&<section><h3>本机推理</h3><p>{data.device?.toUpperCase()} · {data.layers} 层 · {data.heads} 个查询头 · {data.kv_heads} 组键值头</p>
     <small>前 6 个词元　{data.token_example?.join("  ")}</small></section>}
   {data.class_scores&&<section><h3>候选分布</h3><p>{Object.entries(data.class_scores).map(([k,v])=>k+' '+(Number(v)*100).toFixed(1)+'%').join('　')}</p><small>仅在本轮候选内归一化，不能当作评分准确率。</small></section>}
   {data.answer&&<section><h3>模型原始输出</h3><p className="article">{data.answer}</p></section>}
   <small>原始输出仅供核验。实际采用的内容见对应业务记录。</small>
  </div>}
 </Modal>
}
function expense(n:number|null){return n==null?"—":"¥"+(n/1e6).toFixed(6)}
function Usage({data}:{data:Row}){
 const [selected,setSelected]=useState("")
 const count=(k:string)=>data.usage.reduce((s:number,r:Row)=>s+Number(r[k]||0),0)
 return <>
  <Stats entries={[["模型调用",count("calls")],["完成",count("completed")],["Token 合计",(count("input")+count("output")).toLocaleString()],["预估费用",expense(count("cost"))]]}/>
  <Panel title="分应用用量" tools={<small>按本机回执估算</small>}>
   <Table headers={["工作区","模型","完成 / 总数","输入","输出","平均耗时","估算费用"]}>
    {data.usage.map((r:Row,i:number)=><tr key={i}><td>{labels[r.module as Module]}</td><td>{r.model}</td><td>{r.completed} / {r.calls}</td><td>{r.input}</td><td>{r.output}</td><td>{r.avg_ms} ms</td><td>{expense(r.cost)}</td></tr>)}
   </Table>
  </Panel>
  <Panel title="最近调用" tools={<small>打开记录查看原始输出</small>}>
   <Table headers={["调用号","任务","版本","状态","耗时","时间"]}>{data.calls.map((c:Row)=><tr key={c.id}>
    <td><button className="link" onClick={()=>setSelected(c.id)}>{short(c.id)} <ArrowUpRight size={13}/></button></td><td>{c.operation}</td><td>{c.prompt_version}</td><td><Pill state={c.state}/></td><td>{c.duration_ms??"—"} ms</td><td>{time(c.started_at)}</td>
   </tr>)}</Table>
  </Panel>
  {selected&&<CallDetail uid={selected} close={()=>setSelected("")}/>}
 </>
}
const toolLabels:Record<string,string>={lookup_price:'查当前班型',read_errors:'汇总确认错因',search_handouts:'检索课程资料'}
function ToolDetail({uid,close}:{uid:string;close:()=>void}){
 const {data:r,error}=useResource('/platform/tools/'+uid)
 return <Modal title="工具回执详情" onClose={close}>
  {error?<Failure message={error}/>:!r?<Busy/>:<div className="pad stack">
   <div className="between wrap"><b>{toolLabels[r.name]} · {r.name}</b><Pill state={r.status}/></div>
   <small>调用号 · {uid}</small>
   <small>任务链路 · {r.trace||'—'}</small>
   <div className="row wrap">{Object.entries(r.arguments).map(([k,v])=><Pill key={k}>{k}　{String(v)}</Pill>)}</div>
   {r.answer?<><h3>返回 {r.count} 条 · {r.duration_ms} ms</h3>
    {r.answer.rows.map((x:Row,i:number)=><div key={i} className="caption">
     {r.name==='lookup_price'?<><b>{x.name}　¥{x.price}</b><p>{x.cohort} 届 · 回放 {x.replay_days} 天 · 每周批改 {x.reviews} 次 · {x.support}</p></>:
       r.name==='read_errors'?<p>{x.mistake}　{x.total} 次</p>:<><b>{x.title}　V{x.revision}</b><p>{x.passage}</p><small>{x.location}</small></>}
    </div>)}
    <small>结果摘要 · {r.result_digest?.slice(0,16)}</small></>:<p>本次查询没有可展示的结果。可稍后用原调用号再查。</p>}
  </div>}
 </Modal>
}
function Tools({data}:{data:Row}){
 const [id,setId]=useState('')
 const [input,setInput]=useState('')
 const counts=data.tool_counts
 return <Panel title="MCP 工具回执" tools={<small>仅查看历史记录，不会再次执行工具</small>}>
   <div className="pad topline row wrap"><b>工具成功率 {counts.total?(100*counts.completed/counts.total).toFixed(1)+'%':'—'}</b>
    <small>成功 {counts.completed} / {counts.total} 次 · 失败 {counts.failed} 次 · 待确认 {counts.pending} 次。按调用号去重，下表展示最近 60 次。</small></div>
   <form className="pad row wrap" onSubmit={e=>{e.preventDefault();setId(input.trim())}}>
    <input aria-label="完整工具调用号" placeholder="粘贴 32 位工具调用号" value={input} required pattern="[a-fA-F0-9]{32}" maxLength={32} onChange={e=>setInput(e.target.value)}/>
    <button className="small">查回执</button>
   </form>
   <Table headers={['调用号','发起工作区','工具','状态','返回条数','耗时','时间']}>
   {data.tools.map((t:Row)=><tr key={t.id}>
    <td><button className="link" onClick={()=>setId(t.id)}>{short(t.id)} <ArrowUpRight size={13}/></button></td>
    <td>{labels[t.module as Module]}</td><td>{toolLabels[t.tool]}</td><td><Pill state={t.state}/></td>
    <td>{t.count??'—'}</td><td>{t.duration_ms??'—'} ms</td><td>{time(t.at)}</td>
   </tr>)}</Table>
   {id&&<ToolDetail uid={id} close={()=>setId('')}/>}
 </Panel>
}
function Evaluation({data}:{data:Row}){
 const t=data.training
 const [metric,setMetric]=useState<Row>()
 return <>
  <Panel title="小样本评测" tools={<small>{data.tests.length} 项已记录</small>}>
   <div className="pad"><small>本页使用合成业务数据。人工动作和学习表现为模拟值。可查看每项口径并导出原始记录。</small></div>
   {data.tests.length?<Table headers={["编号","指标","对照结果","样本",""]}>{data.tests.map((r:Row)=><tr key={r.code}><td>{r.code}</td><td>{r.results.title}</td><td className="sentence">{r.results.summary}</td><td>{r.results.n}</td><td><button className="link" onClick={()=>setMetric(r)}>口径</button></td></tr>)}</Table>:<Empty>尚未载入评测记录。</Empty>}
  </Panel>
  {t&&<Panel title="错因分类 · 本机 LoRA" tools={<Pill state="good">{t.device.toUpperCase()}</Pill>}>
   <div className="pad stack">
    <div className="row wrap"><b>{t.model}</b><small>训练 {t.count.train} · 验证 {t.count.valid} · 测试 {t.count.test}</small></div>
    {[["prompt","直接提示"],["rag","检索增强"],["lora","LoRA"]].map(([k,v])=><div key={k} className="bar-chart"><span>{v}</span><meter max="1" min="0" value={t[k].macro_f1}/><b>{t[k].macro_f1.toFixed(4)}</b></div>)}
    <small>宏平均 F1，基于按母题划分的合成小样本。结果只反映本次测试。</small>
   </div>
   <Table headers={["测试编号","参考标签","直接提示","检索增强","LoRA"]}>{t.tested.map((id:string,i:number)=><tr key={id}><td>{id}</td><td>{t.labels[t.gold[i]]}</td>{['prompt','rag','lora'].map(k=><td key={k}><Pill state={t[k].predictions[i]===t.gold[i]?'ok':'review'}>{t.labels[t[k].predictions[i]]}</Pill></td>)}</tr>)}</Table>
  </Panel>}
  {metric&&<Modal title={metric.code+"　"+metric.results.title} onClose={()=>setMetric(undefined)}><div className="pad stack">
    <p className="note">{metric.results.summary}</p>
    <p>{metric.results.method}</p>
    <ul className="metric-notes">{metric.results.notes?.map((line:string)=><li key={line}>{line}</li>)}</ul>
    <small>{metric.results.source} · {time(metric.recorded_at)}</small>
    <div className="between wrap"><small>{metric.results.rows} 条记录 · {metric.results.sha256?.slice(0,12)}</small>
     <a className="link" href={'/api/platform/evidence/'+metric.code} download>导出逐条记录</a></div>
    {metric.results.retest&&<div className="between wrap"><small>复测 · {metric.results.retest_sha256.slice(0,12)}</small>
     <a className="link" href={'/api/platform/evidence/'+metric.code+'?repeat=true'} download>导出复测记录</a></div>}
  </div></Modal>}
 </>
}

export function Platform({data,openTask}:{data:Row;openTask:(id:string)=>void}){
 const {route}=useDesk()
 const tab=route.tab||"search"
 const {pending,act,track}=useAction()
 const index=()=>act(async()=>track((await api('/platform/index',{key:key()})).job),undefined,"检索索引已更新")
 return <>
  <Heading title="大模型服务平台" desc="检索和问答在本机运行。云端小样本的调用结果可在用量页查看。">
   <button onClick={index} disabled={pending}><RefreshCw className={pending?"spin":""} size={15}/>更新索引</button>
  </Heading>
  <Tabs active={tab} select={v=>go('platform','',v)} options={{search:"检索体验",usage:"调用与用量",tools:"工具回执",jobs:"任务进度",tests:"评测结果"}}/>
  {tab==='search'?<>
   <SearchPanel technical/>
   <Panel title="本机检索服务"><div className="pad services">{[["关键词","Elasticsearch · BM25"],["向量检索","BGE · pgvector"],["融合重排","RRF · BGE Reranker"],["已索引片段",data.sources.vectors+" / "+data.sources.total]].map(([n,v])=><div key={n}><small>{n}</small><b>{v}</b></div>)}</div></Panel>
  </>:tab==='usage'?<Usage data={data}/>:tab==="tools"?<Tools data={data}/>:tab==="tests"?<Evaluation data={data}/>:<>
   <Panel title="工作区任务"><Table headers={["任务","通道","工作区","当前步骤","状态","时间",""]}>
    {data.jobs.map((j:Row)=><tr key={j.id}><td>{kinds[j.kind]||j.kind}</td><td>{j.lane==='live'?'在线':'后台'}</td>
     <td>{labels[j.module as Module]}</td><td className="sentence">{j.step}</td><td><Pill state={j.state}/></td><td>{time(j.created_at)}</td><td><button className="link" onClick={()=>openTask(j.id)}>详情 <ChevronRight size={13}/></button></td></tr>)}
   </Table></Panel>
   <Panel title="操作记录"><Table headers={["工作区","动作","记录号","链路编号","时间"]}>{data.actions.map((r:Row,i:number)=><tr key={i}><td>{labels[r.module as Module]}</td><td>{r.action}</td><td>{short(r.entity)}</td><td>{short(r.trace)}</td><td>{time(r.at)}</td></tr>)}</Table></Panel>
  </>}
 </>
}
