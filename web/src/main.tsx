import { Workbench } from "./Workbench";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
import { SessionLab } from "./SessionLab";
import { Teaching } from "./Teaching";
import { Evaluation } from "./Evaluation";
import { Results } from "./Results";
import { Reception } from "./Reception";
import { Rights } from "./Rights";
import { Studio } from "./Studio";
import { Workflow } from "./Workflow";
import { Campaign } from "./Campaign";
import { LearningReport } from "./LearningReport";

const endpoints = { live: "进程存活", ready: "业务就绪" };
type Probe = keyof typeof endpoints;
type Result = { code?: number; state: "正常" | "未就绪" | "无法确认"; ms: number };
type Snapshot = { live: Result; ready: Result; time: string };

async function check(name: Probe): Promise<Result> {
  const start = performance.now();
  let code: number | undefined;
  let state: Result["state"] = "无法确认";
  try {
    const res = await fetch("/api/v1/health/" + name, {
      cache: "no-store", signal: AbortSignal.timeout(4000), redirect: "error",
    });
    code = res.status;
    const body = await res.json();
    if (code === 200 && body.status === (name === "live" ? "alive" : "ready")) {
      state = "正常";
    } else if (name === "ready" && code === 503 && body.error?.code === "UNAVAILABLE") {
      state = "未就绪";
    }
  } catch {
    // 不展示网络异常原文，响应格式不匹配也不能宣布就绪。
  }
  return { code, state, ms: Math.round(performance.now() - start) };
}

function App() {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  async function refresh() {
    setSnapshot(undefined);
    const [live, ready] = await Promise.all([check("live"), check("ready")]);
    setSnapshot({ live, ready, time: new Date().toLocaleTimeString("zh-CN", { hour12: false }) });
  }
  useEffect(() => { void refresh(); }, []);

  const [title, note] = !snapshot ? ["正在检查服务", "等待两个接口返回结果。"]
    : snapshot.live.state !== "正常" || snapshot.ready.state === "无法确认"
      ? ["无法确认服务状态", "请检查本地 API 连接后重试。"]
    : snapshot.ready.state === "未就绪"
      ? ["业务尚未就绪", "API 进程响应正常，业务依赖尚未接入。"]
      : ["服务已就绪", "进程与业务依赖检查均已通过。"];

  return <>
    <header><div className="wrap bar">
      <strong><svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
        <rect width="34" height="34" rx="10" fill="#08665e"/>
        <path d="M6 18h4l3-9 6 16 3-10 2 3h4" stroke="white" fill="none" strokeWidth="2.4" strokeLinejoin="round"/>
      </svg>858 <span>信号与系统</span></strong>
      <small>本地开发环境</small>
    </div></header>
    <main className="wrap">
      <div className="bar">
        <h1>服务状态</h1>
        <button disabled={!snapshot} onClick={refresh}>
          <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
            <path d="M17 8A7.2 7.2 0 1 0 17 13M17 2v6h-6"/>
          </svg>{snapshot ? "重新检查" : "检查中…"}
        </button>
      </div>
      <section className="banner" role="status">
        <svg className="wave" viewBox="0 0 400 180" fill="none" aria-hidden="true">
          {Array.from({length: 21}, (_, i) => <path key={i} stroke="#85ebcf"
            strokeOpacity={0.22 + i / 45}
            d={`M0 ${65+i*3} C110 ${140-i*3} 112 ${-140+i*11} 210 ${72+i*3} S330 ${110-i*9} 420 ${105-i*2}`}/>)}
        </svg>
        <h2>{title}</h2><p>{note}</p>
      </section>
      <div className="bar"><h3>接口检查</h3><time>{snapshot && "最近检查 " + snapshot.time}</time></div>
      <div className="probes">
        {(["live", "ready"] as const).map(name => {
          const result = snapshot?.[name];
          return <div className="probe" key={name}>
            <div><b>{endpoints[name]}</b><code>GET /api/v1/health/{name}</code></div>
            <span>{result?.code ? "HTTP " + result.code : "—"}</span>
            <span>{result ? result.ms + " ms" : "—"}</span>
            <em data-state={result?.state}>{result?.state ?? "检查中"}</em>
          </div>;
        })}
      </div>
    </main>
  </>;
}

createRoot(document.getElementById("root")!).render(
  location.pathname === "/teaching-lab" ? <Teaching/> :
  location.pathname === "/evaluation-lab" ? <Evaluation/> :
  location.pathname === "/results-lab" ? <Results/> :
  location.pathname === "/reception-lab" ? <Reception/> :
  location.pathname === "/rights-lab" ? <Rights/> :
  location.pathname === "/studio-lab" ? <Studio/> :
  location.pathname === "/workbench-lab" ? <Workbench/> :
  location.pathname === "/workflow-lab" ? <Workflow/> :
  location.pathname === "/campaign-lab" ? <Campaign/> :
  location.pathname === "/learning-lab" ? <LearningReport/> :
  location.pathname === "/session-lab" ? <SessionLab/> : <App/>
);
