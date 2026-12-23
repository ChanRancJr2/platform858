import {useState,useRef} from 'react'
import {ArrowRight, AudioLines, CheckCheck, CirclePlus, ClipboardList, FilePlus, Plus, ScanText, UploadCloud} from 'lucide-react'
import {api,Empty,go,Heading,key,kinds,Material,Modal,money,Panel,Pill,Stats,Submit,Table,Tabs,time,upload,useAction,useDesk} from './core'
import type {Row} from './core'
import {SearchPanel} from './Search'
const sourceKind={...kinds,review:"课程反馈"}
function RecordImport({data}:{data:Row}){
 const t=data.intakes[0]
 const s=t?.summary
 const [opened,setOpened]=useState<Row>()
 const {act,track,pending}=useAction()
 const [report,setReport]=useState<Row>()
 const ingest=()=>act(async()=>{const t=await api('/data/import',{key:key()});return track(t.job)},setReport,"已完成本批咨询导入")
 return <>
  <Panel title="咨询加工" tools={<Submit waiting={pending} onClick={ingest}><UploadCloud size={16}/>导入模拟咨询</Submit>}>
   <div className="pad stack">
    {report&&<div className="note">批次 {report.batch} 已核对。同一批次的重复导入不会增加人数。</div>}
    {s?<><div className="process">{[["原始消息",s.input],["清洗后",s.messages],["完整案例",s.cases],["成交",s.outcomes.won??0]].map(([label,v],i)=><div key={i}><small>{label}</small><strong>{v}</strong></div>)}</div>
     <small>批次 {t.batch}　{time(t.received_at)}　跳过 {s.denied} 条，去重 {s.duplicates} 条，{s.outcomes.unknown??0} 个结果待确认。</small></>:
     <Empty>点击导入，运行 Prefect 和 Polars 加工模拟咨询。</Empty>}
   </div>
  </Panel>
  <div className="grid2">
   <Panel title="顾虑分组"><Table headers={["问题","阶段","案例","相似组数","成交"]}>{data.groups.map((g:Row,i:number)=><tr key={i}><td>{g.concern}</td><td>{g.stage}</td><td>{g.total}</td><td>{g.clusters?.length||'—'}</td><td>{g.won}</td></tr>)}</Table>
    <div className="pad"><small>同阶段、同顾虑下，首问的 BGE 向量余弦相似度均达到 0.65 才合并。分组反馈给内容选题。</small></div></Panel>
   <Panel title="案例明细" tools={<small>点击查看对话</small>}><Table headers={["顾虑","进度",""]}>{data.cases.map((g:Row)=><tr key={g.id}><td>{g.concern}</td><td><Pill state={g.outcome}/></td><td><button className="link" onClick={()=>setOpened(g)}>查看案例</button></td></tr>)}</Table></Panel>
  </div>
  {opened&&<Modal title={opened.concern+" · 案例详情"} onClose={()=>setOpened(undefined)}><div className="pad stack">{opened.dialogue.map((line:Row)=><div key={line.message_id}><small>{line.speaker==="advisor"?"顾问":"学员"} · {time(line.at)}</small><p>{line.text}</p></div>)}<div className="note">处理方法　{opened.strategy}</div></div></Modal>}
 </>
}
function NewSource({close,doc}:{close:()=>void;doc?:Row}){
 const {act,track,pending}=useAction()
 const file=useRef<HTMLInputElement>(null)
 const [name,setName]=useState(doc?.name||'')
 const [location,setLocation]=useState(doc?.location||'')
 const [topic,setTopic]=useState(doc?.topic||"time")
 const [kind,setKind]=useState(doc?.kind||"sample")
 const [receipt,setReceipt]=useState<string>()
 const [body,setBody]=useState(doc?.body||"")
 const {session,notice}=useDesk()
 const extract=(method:'ocr'|'asr',attached?:File)=>act(async()=>{
   const path=attached?await upload(attached,method):(method==="ocr"?"samples/feedback.png":"samples/inquiry.wav")
   const req=await api("/recognize",{path,kind:method,key:key()})
   setReceipt(req.job)
   return track(req.job)
 },r=>{setBody(r.text);setName(name||attached?.name||(method==="ocr"?"模拟试听反馈":"咨询语音转写"));setLocation(location||"模拟导入 · 本机解析");setKind(method==="ocr"?"review":"sample")})
 const save=()=>act(async()=>{
  const x=await api("/data/materials",{name,location,topic,body,kind,receipt,previous:doc?.id})
  await track(x.job)
 },close,"资料已入库，检索索引已更新")
 return <Modal title={doc?'修订资料':'添加资料'} onClose={close}><form className="pad stack" onSubmit={e=>{e.preventDefault();void save()}}>
  <div className="row wrap"><button type="button" disabled={pending} className="small" onClick={()=>extract("ocr")}><ScanText size={14}/>解析示例截图</button>
   <button type="button" disabled={pending} className="small" onClick={()=>extract("asr")}><AudioLines size={14}/>解析示例语音</button>
   <input hidden type="file" ref={file} accept=".wav,.jpg,.jpeg,.png,.webp" onChange={e=>{const f=e.target.files?.[0];if(f)void extract(f.name.toLowerCase().endsWith('.wav')?"asr":"ocr",f);e.target.value=""}}/>
   <button type="button" disabled={pending} className="small" onClick={()=>file.current?.click()}>选择文件</button></div>
  <p className="mini">可导入本机的模拟图片或 WAV，保存前请核对解析结果。</p>
  <label>资料名称<input required value={name} onChange={e=>setName(e.target.value)}/></label>
  <div className="grid2"><label>类别<select value={kind} onChange={e=>setKind(e.target.value)}><option value="review">课程反馈</option><option value="sample">样例资料</option><option value="note">课程讲义</option></select></label>
   <label>主题<select value={topic} onChange={e=>setTopic(e.target.value)}>{Object.entries({...session.topics,time:"时间安排",foundation:"基础学习"}).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>
  <label>资料位置<input required value={location} onChange={e=>setLocation(e.target.value)}/></label>
  <label>确认文本<textarea rows={5} required minLength={4} maxLength={2200} value={body} onChange={e=>setBody(e.target.value)}/></label>
  <Submit waiting={pending}>保存并更新索引</Submit>
 </form></Modal>
}

function Library({data}:{data:Row}){
 const [shown,setShown]=useState("")
 const [feedback,setFeedback]=useState<Row>()
 const [adding,setAdding]=useState(false)
 const [doc,setDoc]=useState<Row>()
 const {act}=useAction()
 const edit=(id:string)=>act(()=>api("/materials/"+id),r=>{setDoc(r);setAdding(true)})
 return <>
  <SearchPanel/>
  <Panel title="当期资料" tools={<button className="primary small" onClick={()=>{setDoc(undefined);setAdding(true)}}><FilePlus size={15}/>添加资料</button>}>
   <Table headers={["资料","类型","出处","版本","索引",""]}>{data.sources.map((s:Row)=><tr key={s.id}>
    <td className="sentence"><button className="plain" onClick={()=>setShown(s.id)}>{s.name}</button></td>
    <td>{sourceKind[s.kind as keyof typeof sourceKind]||s.kind}</td><td>{s.location}</td><td>V{s.revision}</td><td>{s.indexed}/{s.chunks}</td>
    <td><div className="row"><button className="link" onClick={()=>setShown(s.id)}>查看</button>{s.code.startsWith('upload-')&&<button className="link" onClick={()=>edit(s.id)}>修订</button>}</div></td>
   </tr>)}</Table>
  </Panel>
  <Panel title="资料发送后 7 天内的追问">
   <div className="pad"><small>同一会话、资料版本和顾虑只统计一次。从首次发送起算，未满 7 天的结果仍会变化。</small></div>
   {data.feedback.length?<Table headers={["资料","版本","关注点","追问 / 收到","追问占比",""]}>
    {data.feedback.map((f:Row,i:number)=><tr key={i}><td className="sentence">{f.name||f.code}</td><td>V{f.rev}</td>
    <td>{f.concern}</td><td>{f.repeated} / {f.received}</td><td>{(100*f.ratio).toFixed(1)}%</td>
    <td><button className="link" onClick={()=>setFeedback(f)}>查看发送记录</button></td></tr>)}
   </Table>:<Empty>在招生顾问中发送资料后，这里会出现使用记录。</Empty>}
  </Panel>
  {feedback&&<Modal title="资料发送记录" onClose={()=>setFeedback(undefined)}>
   <div className="pad stack"><h3>{feedback.name||feedback.code} · 第 {feedback.rev} 版</h3>
    <small>{feedback.concern} · {feedback.repeated} / {feedback.received} 个会话有同类追问</small>
    {feedback.examples.map((s:Row)=><section className="note" key={s.thread_id}>
     <div className="between wrap"><b>{time(s.sent)} · 第 {s.through} 条</b>
      <button className="link" onClick={()=>go('admissions',s.thread_id)}>打开原会话</button></div>
     <p>{s.location}</p><small>回执 {s.receipt}</small>
     <p>{s.followup?time(s.followup.at)+" · "+s.followup.excerpt:'窗口内暂未记录同类追问'}</p>
    </section>)}
   </div></Modal>}
  {shown&&<Material id={shown} close={()=>setShown("")}/>}
  {adding&&<NewSource doc={doc} close={()=>setAdding(false)}/>}
 </>
}

function Finance({data}:{data:Row}){
 const {act,pending}=useAction()
  const [simulate,setSimulate]=useState(false)
  const channel=(key:string)=>data.channels[key]||({referral:"转介绍",unknown:"来源未知"} as Record<string,string>)[key]||key
 const group=(id:string)=>data.offers.find((x:Row)=>x.code===id)?.name||id
 const join=(bid:string)=>act(()=>api('/data/roster/'+bid,{}),undefined,"已加入核准名单，可以参与组卷")
 return <>
  <Stats entries={[["模拟报名",data.recent.length],["已登记净额",money(data.recent.reduce((s:number,r:Row)=>s+Number(r.net),0))],["待入班",data.roster.filter((r:Row)=>r.status==='已缴费未入班').length],["在班待核款",data.roster.filter((r:Row)=>r.status==='在班无缴费记录').length]]}/>
  <div className="grid2">
   <Panel title="报名与入班" tools={<button className="link" onClick={()=>go("assessment")}>去组卷 <ArrowRight size={14}/></button>}><Table headers={["学员","班型","状态",""]}>
    {data.roster.map((r:Row,i:number)=><tr key={i}><td>{r.person}</td><td>{group(r.group_code)}</td><td><Pill state={r.status==="已核对"?"good":"review"}>{r.status}</Pill></td><td>{r.status==="已缴费未入班"&&<button disabled={pending} className="link" onClick={()=>join(r.registration)}>确认入班</button>}</td></tr>)}</Table></Panel>
   <Panel title="模拟核款记录"><Table headers={["学员","确认时间","净额"]}>{data.recent.map((r:Row)=><tr key={r.id}><td>{r.person}</td><td>{time(r.confirmed_at)}</td><td>{money(r.net)}</td></tr>)}</Table></Panel>
  </div>
  <Panel title="作品归因 · 模拟发布后 7 天">
    <Table headers={["渠道","作品","版本","浏览","咨询人数","有效咨询","每千次浏览"]}>{data.performance.map((r:Row)=><tr key={r.id}>
     <td>{channel(r.channel)}</td><td className="sentence">{r.title}</td><td>V{r.revision}</td><td>{r.views}</td><td>{r.contacts}</td><td>{r.qualified}</td><td>{r.per_thousand??'—'}</td>
    </tr>)}</Table>
    <div className="pad stack"><small>使用发布时填写的七日模拟浏览量。期间明确询问课程、试听、班型、价格或服务的学员每人计一次。浏览量为零时不计算比率。</small>
     {!!data.acquisition.length&&<div className="row wrap"><small>未归到作品的咨询</small>{data.acquisition.map((r:Row)=><Pill key={r.channel}>{channel(r.channel)} {r.people} 人</Pill>)}</div>}
    </div>
  </Panel>
  <Panel title="满 14 天的咨询转化" tools={<button className="small" aria-pressed={simulate} onClick={()=>setSimulate(!simulate)}>{simulate?'回到当前日期':'模拟观察满 14 天'}</button>}>
   {simulate&&<p className="pad muted mini">模拟截止日已延后，仅汇总已登记的事件，不补造未来报名。</p>}
   <Table headers={["渠道","首次咨询日","观察人数","核款报名","转化率"]}>
   {(simulate?data.simulated:data.conversions).map((r:Row,i:number)=><tr key={i}><td>{channel(r.channel)}</td><td>{r.started}</td><td>{r.persons}</td><td>{r.paid}</td><td>{(r.paid*100/r.persons).toFixed(1)}%</td></tr>)}</Table></Panel>
  <Panel title="当期班型与服务"><Table headers={["班型","学费","每周批改","回放","答疑","安排"]}>{data.offers.map((v:Row)=><tr key={v.code}><td>{v.name}</td><td>{money(v.price_cents)}</td><td>{v.reviews} 次</td><td>{v.replay_days} 天</td><td>{v.support}</td><td>{v.plan}</td></tr>)}</Table></Panel>
 </>
}
function FamilyReview({result,close}:{result:Row;close:()=>void}){
 const {session}=useDesk()
 const flag=(v:boolean)=>v?'一致':'不同'
 return <Modal title="母题关联核对" large onClose={close}>
  <div className="pad stack">
   <h3>{session.topics[result.topic]} · {kinds[result.kind]}</h3>
   <p>模拟跨届编号。前一届 {result.prior} 条，后一届 {result.current} 条。MinHash 按题干相似度找出候选，已核对关系按题库母题编号读取。</p>
   {!!result.matches.length?<Table headers={["原编号","相似度最高","公式 / 参数 / 附图","核对后对应","讲义与录播"]}>{result.matches.map((m:Row)=>
     <tr key={m.id}><td>第 {m.number} 题<br/><small>{m.family}</small></td>
       <td>第 {m.best.number} 题 · {(100*m.best.similarity).toFixed(1)}%<br/><small>{m.candidates} 个候选</small></td>
       <td>{[m.best.formula,m.best.same_parameters,m.best.same_figure].map(flag).join(' / ')}<br/>
        <Pill state={m.best.linked?"good":"review"}>{m.best.linked?"与母题相符":"与已核对关系不同"}</Pill></td>
       <td>{m.confirmed?'第 '+m.confirmed.number+' 题':'未匹配'}</td>
       <td>{m.page}<br/><small>{m.video||'无关联录播'}</small></td></tr>
   )}</Table>:<Empty>当前没有达到相似度要求的跨届候选。</Empty>}
   <small>相似度达到 45% 即列入候选。编号和跨届分组来自合成样本，比较操作不改动题库。</small>
  </div>
 </Modal>
}
function Learning({data}:{data:Row}){
 const {act,pending}=useAction()
 const [report,setReport]=useState<Row>()
 const [comparison,setComparison]=useState<Row>()
 const compare=(item:Row)=>act(()=>api('/data/families/'+item.topic+'/'+item.kind),setComparison)
 const {session}=useDesk()
 const measure=(id?:string)=>act(()=>id?api('/data/snapshot/'+id):api('/data/snapshot',{}),setReport)
 return <>
  <Panel title="学情快照" tools={<Submit onClick={()=>measure()} waiting={pending}><ClipboardList size={16}/>生成当前快照</Submit>}>
   {data.reports.length>0&&<div className="pad row wrap">{data.reports.map((r:Row)=><button className="small" key={r.id} onClick={()=>measure(r.id)}>{time(r.cutoff)} · {r.assigned} 人次</button>)}</div>}
   {report?<><div className="pad stack"><small>{time(report.cutoff)}　快照 {report.digest}</small><div className="row wrap">{Object.entries(report.counts).map(([k,v])=><Pill key={k}>{k} {String(v)}</Pill>)}</div></div>
    <Table headers={["学员","任务","状态","分数","成绩版本"]}>{report.people.map((p:Row,i:number)=><tr key={i}><td>{p.person}</td><td><button className="link" onClick={()=>go('assessment',p.paper)}>{p.paper.slice(0,8)}</button></td><td>{p.state}</td><td>{p.points??"—"}</td><td>{p.version??"—"}</td></tr>)}</Table></>:<Empty>选择一个时间点，或生成包含当前成绩与复练结果的快照。</Empty>}
  </Panel>
  <Panel title="题库与母题"><Table headers={["专题","题型","版本数","母题数","跨届关联"]}>{data.families.map((v:Row,i:number)=><tr key={i}><td>{session.topics[v.topic]}</td><td>{kinds[v.kind]}</td><td>{v.questions}</td><td>{v.families}</td><td><button className="link" disabled={pending} onClick={()=>compare(v)}>核对相似题</button></td></tr>)}</Table></Panel>
  {comparison&&<FamilyReview result={comparison} close={()=>setComparison(undefined)}/>}
 </>
}
export function Centre({data}:{data:Row;openTask:(id:string)=>void}){
 const {route}=useDesk()
 const active=route.tab||"cases"
 return <>
  <Heading title="招生与教学数据中心" desc="共用同一份课程资料、报名名单和学情记录。"/>
  <Tabs options={{cases:"咨询加工",library:"资料库",money:"报名对账",learning:"学情与题库"}} active={active} select={v=>go('data','',v)}/>
  {active==="cases"?<RecordImport data={data}/>:active==="library"?<Library data={data}/>:active==="money"?<Finance data={data}/>:<Learning data={data}/>}
 </>
}
