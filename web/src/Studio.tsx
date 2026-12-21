import {useEffect,useState,type FormEvent} from "react";
import {useService,type Send} from "./useService";
import {unavailable,useProgress} from "./useProgress";
import "./workflow.css";
import "./studio.css";

type Shot={time:number;title:string;detail:string;available:boolean};
type Chapter={topic:string;widths:[number,number];start:number;end:number;cuts:number[];highlight:string};
type Track={progress:string;name:string;seconds:number;state:string;id:string;tries:number;revision:number;attempt?:string;
  frames:Shot[];gap:number[][];chapters:Chapter[];lines:[number,number,string][]};
type Recipe={id:string;version:number;format:string;aspect:string;profile:string;revision:number;state:string;viewport:number[];regions:number[][]};
type External={stale:boolean;product:string;work:string;label:string;version:number;channel:string;draft:string;file:boolean;allowed:boolean;
  manifest:string;revision:number;expected:string;title:string;aspect:string;duration:number;anchors:number};
type Pair={left:string;right:string;start:number;other:number;match:string;a:string;b:string};
type Sequence={id:string;duration:number;cuts:{name:string;start:number;end:number;timeline:[number,number];playable:boolean}[]};
type Snapshot={csrf:string;sequences:Sequence[];tracks:Track[];recipes:Recipe[];external?:External;minutes:number;extra:number;mixed:boolean;ready:string[];pairs:Pair[]};
const phases:Record<string,string>={assembled:"已生成内部预览",reused:"已复用原预览",failed:"转写失败",unknown:"原结果待查",running:"转写处理中",succeeded:"转写已回交",
  approved:"首件已通过",declined:"首件退修",cropped:"关键区域截断，已暂停",held:"待修正",pending:"待核首件",
  packaged:"已登记外编清单",duplicate:"已识别重复文件",returned_file:"回传已核验"};
const clock=(ms:number)=>new Date(ms).toISOString().slice(11,23);
const time=(s:number)=>clock(s*1000).slice(0,8);
const items=["课程时间轴","模板首件","外编回传"];

function Monitor({track:t,send}:{track:Track;send:Send}){
  const [second,choose]=useState(t.frames[0]?.time);
  const current=t.frames.find(f=>f.time===second)??t.frames[0];
  const path="studio/tasks/"+t.id+"/";
  const expected={expected_revision:t.revision};
  return <section className="wf-panel">
    <div className="wf-heading"><h2>{t.name}　原课 {t.seconds/60} 分钟</h2><span>{phases[t.state]} · 第 {t.tries} 次</span></div>
    {t.state==="failed"&&<div className="wf-actions">
      <button className="wf-primary" disabled={t.tries!==1} onClick={()=>send(path+"retry",expected)}>仅重试本课转写</button>
      <p>原任务明确失败。其他课的已完成步骤保持不变。</p></div>}
    {t.attempt&&<div className="wf-actions">
      <button className="wf-primary" onClick={()=>send(path+"checks",{...expected,attempt:t.attempt})}>查证原尝试</button>
      <p>终态确认前不再启动新尝试。</p></div>}
    <div className="st-view">
      <div>{current?.available?<img src={"/api/v1/"+path+"frames/"+second} alt={current.title} width="960" height="540"/>:
        <div className="st-missing">合成元数据演练 · 未载入原课画面</div>}
        <p><strong>{time(second)}　{current?.title}</strong></p><p>{current?.detail}</p>
      </div>
      <div className="st-scenes" aria-label="镜头定位">
        {t.frames.map(f=><button key={f.time} aria-pressed={f===current} onClick={()=>choose(f.time)}>
          <time>{time(f.time)}</time><span>{f.title}</span></button>)}
      </div>
    </div>
    {!!t.gap.length&&<p className="wf-warn">从 00:41:55 直接截取会漏掉等宽条件。补回 {t.gap[0].map(time).join(" – ")}，再与 00:42:20 的改宽反例对照。</p>}
    <div className="st-chapters">{t.chapters.map(c=><button key={c.start} onClick={()=>choose(c.start)}>
      <time>{time(c.start)} – {time(c.end)}</time><b>{c.highlight}</b>
      {c.topic} · 宽 {c.widths.join(" 和 ")} · {c.cuts.length} 个镜头</button>)}</div>
    <h3>原课口播 · 合成讲稿对照</h3>
    {t.lines.map(([a,b,line])=><p key={a}><time>{clock(a)} – {clock(b)}</time>　{line}</p>)}
    {!t.lines.length&&<p>尚未回交，保留已标注的镜头供排查。</p>}
  </section>;
}

function Playlist({plan,tracks}:{plan:Sequence;tracks:Track[]}){
  const [index,choose]=useState(0);
  const [cursor,move]=useState(0);
  const [playing,setPlaying]=useState(false);
  const [error,report]=useState("");
  const part=plan.cuts[index];
  const frame=tracks.find(t=>t.name===part.name)?.frames.filter(f=>f.time<=part.start+cursor).at(-1);
  return <section className="wf-panel st-compare">
    <div className="wf-heading"><h2>内部预览 · {plan.duration} 秒</h2><span>按原课分段回放</span></div>
    <div className="wf-actions">{plan.cuts.map((cut,i)=><button key={cut.name} aria-pressed={i===index}
      onClick={()=>{choose(i);move(0);setPlaying(false);report("")}}>{cut.name}　{time(cut.start)} – {time(cut.end)}</button>)}</div>
    {part.playable?<><video controls playsInline preload="metadata" aria-label="内部预览片"
      src={"/api/v1/studio/sequences/"+plan.id+"/"+index} onLoadedMetadata={e=>{
        const player=e.currentTarget;
        if(playing){
          setPlaying(false);
          player.play().catch(()=>report("下一段已就绪，请点击播放继续。"));
        }
      }}
      onPlay={()=>report("")} onTimeUpdate={e=>move(e.currentTarget.currentTime)}
      onError={()=>report("无法回放，请刷新并核对来源许可。")}
      onEnded={()=>{if(index+1<plan.cuts.length){choose(index+1);move(0);setPlaying(true)}}}/>
      <p><time>预览 {clock((part.timeline[0]+cursor)*1000)}</time>　原课 {part.name}　{clock((part.start+cursor)*1000)}</p>
      {frame&&<p>当前画面　{frame.detail}</p>}
      {error&&<p className="wf-warn">{error}</p>}</>:<p>合成元数据演练，未载入视频。</p>}
    <p>限有加工委托的编辑核查，不计作交付成片。</p>
  </section>;
}

function Timeline({data:d,send,watch,reload,lose}:{
  data:Snapshot;send:Send;watch:boolean;reload:()=>void;lose:()=>void
}){
  const [source,choose]=useState(new URLSearchParams(location.search).get("task")??"");
  const t=d.tracks.find(r=>r.id===source)??d.tracks[0];
  const status=useProgress(watch?t?.id:undefined,t?.progress,reload,lose);
  function assemble(tracks:Track[]){
    send("studio/sequences",{sources:tracks.map(v=>({task:v.id,expected_revision:v.revision}))});
  }
  return <div className="wf-layout">
    <nav aria-label="录播来源">
      <h2>原课来源</h2>
      {d.tracks.map(track=><button key={track.id} aria-pressed={track===t} onClick={()=>choose(track.id)}>
        <span><b>{track.name}</b>{track.seconds/60} 分钟</span>{phases[track.state]}</button>)}
      <div className="st-totals"><p>总输入 {d.minutes} 分钟</p><p>额外重试 {d.extra} 分钟</p>
        <p>{d.ready.join("、")||"暂无来源"} {d.ready.length?"可单独使用":""}</p>
        <p className={d.mixed?"wf-note":"wf-warn"}>{d.mixed?"混合稿可以取材":"混合稿等待来源"}</p>
        <small>模拟任务量。实际云端用量另记。</small>
        {status&&<p><small>{status}</small></p>}
        {t&&<button disabled={t.state!=="succeeded"} onClick={()=>assemble([t])}>预览当前课</button>}
        <button className="wf-primary" disabled={!d.mixed} onClick={()=>assemble(d.tracks)}>生成混合预览</button>
      </div>
    </nav>
    <div>{t?<Monitor track={t} send={send} key={t.id}/>:<p>未分派可用课程。</p>}
      {d.sequences[0]&&<Playlist key={d.sequences[0].id} tracks={d.tracks} plan={d.sequences[0]}/>}
      {d.pairs.length>0&&<section className="wf-panel st-compare"><h2>跨课比较</h2>
        <p>按教研标注的知识点与参数比对。不同宽度的反例保留。</p>
        {d.pairs.map(p=><div key={p.start+"-"+p.other}><b>{p.match==="similar"?"结构相近":"保留变式"}</b>
          <span>{p.left}　{time(p.start)}　{p.a}</span><span>{p.right}　{time(p.other)}　{p.b}</span></div>)}
      </section>}
    </div>
  </div>;
}

function Template({recipe:r,send}:{recipe:Recipe;send:Send}){
  const [l,t,x,y]=r.viewport;
  const fits=r.regions.every(([a,b,c,d])=>a>=l&&b>=t&&c<=x&&d<=y);
  function review(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const button=(e.nativeEvent as SubmitEvent).submitter;
    if(button instanceof HTMLButtonElement)send("studio/recipes/"+r.id+"/trials",{expected_revision:r.revision,
      approved:button.value==="yes",profile:r.profile,reason:new FormData(e.currentTarget).get("reason")});
  }
  return <section className="wf-panel">
    <div className="wf-heading"><h2>{r.format==="text"?"图文":"视频"}　{r.aspect} · V{r.version}</h2><span>{phases[r.state]}</span></div>
    <div className="st-plan">
      <div className={"st-sheet "+(r.aspect==="16:9"?"wide":r.format==="text"?"poster":"vertical")}>
        <b>观察平顶的两个端点</b>
        <svg viewBox={[l,t,x-l,y-t].join(" ")} role="img" aria-label="画幅内的坐标轴检查">
          <text x="42" y="222">宽 1 和 3</text><text x="42" y="292">从零开始</text>
          <path d="M426 180V398H934" fill="none" stroke="#46596b" strokeWidth="4"/>
          <path d="M426 397L550 220H798L922 397" fill="none" stroke="#087365" strokeWidth="10"/>
          <text x="530" y="452">1</text><text x="785" y="452">3</text><text x="906" y="452">4</text>
        </svg>
        <small>暂停 · 先画图再连线</small>
      </div>
      <div><h3>首件核验</h3>
        <p>原画布 960 × 540。当前取景 {x-l} × {y-t}。</p>
        <p className={fits?"wf-note":"wf-warn"}>{fits?"横轴和标注位于取景框内。":"横轴右端越界，需换用完整取景版本。"}</p>
        {r.state!=="approved"&&<form onSubmit={review}><label>首件意见<textarea name="reason" required maxLength={180} rows={3}/></label>
          <div className="wf-actions"><button className="wf-primary" type="submit" value="yes">核验并登记</button>
          <button value="no">退回修改</button></div></form>}
      </div>
    </div>
  </section>;
}

function Templates({recipes,send}:{recipes:Recipe[];send:Send}){
  const [selected,choose]=useState("");
  const r=recipes.find(v=>v.id===selected)??recipes[0];
  return <div className="wf-layout">
    <nav aria-label="模板与画幅"><h2>模板与画幅</h2>{recipes.map(it=>
      <button key={it.id} aria-pressed={r===it} onClick={()=>choose(it.id)}><span>
        <b>{it.format==="text"?"图文":"视频"} {it.aspect}</b>版本 {it.version}</span>{phases[it.state]}</button>)}</nav>
    {r?<Template key={r.id+"-"+r.revision} recipe={r} send={send}/>:<p>暂无获准模板。</p>}
  </div>;
}

function ExternalEdit({job,send}:{job:External;send:Send}){
  const [file,setFile]=useState<string|null>(null);
  const [notice,report]=useState("");
  const path="studio/products/"+job.product+"/";
  async function select(input:HTMLInputElement){
    const f=input.files?.[0];
    setFile(null);
    report("");
    if(!f)return;
    if(f.size>1_048_576){report("文件超过本次合成试片上限。");return}
    try{
      const buffer=await f.arrayBuffer();
      const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",buffer)),b=>b.toString(16).padStart(2,"0")).join("");
      if(f!==input.files?.[0])return;
      if(hash!==job.expected){report("文件与已复核的合成片不符，未传输。");return}
      const bytes=new Uint8Array(buffer);
      const chunks=[];
      for(let i=0;i<bytes.length;i+=8192)chunks.push(String.fromCharCode(...bytes.slice(i,i+8192)));
      setFile(btoa(chunks.join("")));
      report("摘要匹配，可回传。");
    }catch{report("无法读取文件，请核实本地文件。")}
  }
  return <section className="wf-panel">
    <div className="wf-heading"><h2>{job.label} · 受限编辑</h2>
      <span>{["待建立清单","待回传","已核验回传"][job.revision]}</span></div>
    <p>{job.title}</p>
    <p>目标成片　{job.aspect}　·　{job.duration/1000} 秒　·　{job.anchors} 个原课片段</p>
    <p>核对讲解、分镜、字幕、封面、音轨、画面及引导语。只允许核准过的本机合成试片，禁止任意上传。</p>
    <p><a href={"/workflow-lab?work="+job.work}>查看当前稿 V{job.version}</a></p>
    {job.stale&&<p className="wf-warn">原稿已变，旧清单停止回传。核对新版后再登记。</p>}
    {!job.manifest?<><p className="wf-warn">需先保存退修片草稿，核准对应模板与外编许可。</p>
      <button className="wf-primary" disabled={!job.allowed} onClick={()=>send(path+"packages",
        {expected_revision:job.version,draft:job.draft,channel:job.channel})}>登记外编清单</button></>:<>
      {job.file?<label>核对本机成片<input type="file" accept="video/mp4" onChange={e=>void select(e.target)}/></label>:
        <p className="wf-warn">仅验证元数据，不接收文件。</p>}
      {notice&&<p>{notice}</p>}
      <div className="wf-actions"><button className="wf-primary" disabled={job.file&&!file}
        onClick={()=>send(path+"returns",{manifest:job.manifest,expected_revision:1,content:file})}>
        {job.revision===2?"核对重复回传":"确认回传"}</button></div>
    </>}
  </section>;
}

export function Studio(){
  const {data,busy,pending,refresh,send,notice,conceal}=useService<Snapshot>("studio",phases);
  const [tab,setTab]=useState(0);
  useEffect(()=>{document.title="多模态制作 · 858"},[]);
  return <div className="wf st">
    <header><div className="wf-wrap"><b>858 <span>信号与系统</span></b><small>本机演练 · 合成课件</small></div></header>
    <main className="wf-wrap" aria-busy={busy}>
      <div className="wf-head"><div><h1>多模态制作</h1><p>课程切片与模板核验</p></div>
        <div className="wf-links"><a href="/workflow-lab">作品管理</a><a href="/workbench-lab">统一工作台</a>
          <button disabled={busy} onClick={refresh}>{pending?"查原操作":"刷新进度"}</button></div></div>
      {data&&<div className="st-tabs">{items.map((name,i)=>
        <button key={name} aria-pressed={tab===i} onClick={()=>setTab(i)}>{name}</button>)}</div>}
      <div role="status">{notice}</div>
      {data&&<fieldset disabled={busy||pending}>
        {tab===0?<Timeline data={data} send={send} watch={!busy&&!pending} reload={refresh} lose={()=>conceal(unavailable)}/>:tab===1?<Templates recipes={data.recipes} send={send}/>:
          data.external?<ExternalEdit job={data.external} send={send}/>:<p>未取得当前文件的外编或公开许可。</p>}
      </fieldset>}
    </main>
  </div>;
}
