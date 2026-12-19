import { useEffect, useState } from "react";
import "./learning.css";

type Report = {
  revision: number; correct: number; eligible: number; rate: number | null;
  errors: Record<string, number>; as_of: string; rule: string; snapshot: string;
};
const labels: Record<string,string> = {
  plot: "波形绘制", overlap: "重叠区间", piece: "分段判断", shift: "平移方向", other: "其他",
};

export function LearningReport() {
  const [request, setRequest] = useState({ revision: 0 });
  const [result, setResult] = useState<Report>();
  const [notice, setNotice] = useState("正在核对访问权限…");
  const [latest, setLatest] = useState(0);

  function load(revision: number) {
    setResult(undefined);
    setNotice("正在核对访问权限…");
    setRequest({revision});
  }
  useEffect(() => {
    const ctrl = new AbortController();
    function clear() {
      setResult(undefined);
      setLatest(0);
      ctrl.abort();
    }
    function onShow(e: PageTransitionEvent) { if (e.persisted) load(0); }
    window.addEventListener("pagehide", clear);
    window.addEventListener("pageshow", onShow);
    async function query() {
      const suffix = request.revision ? "&revision=" + request.revision : "";
      try {
        const res = await fetch("/api/v1/learning/K024/skills/KP-032?window=30d" + suffix, {
          cache: "no-store", redirect: "error", signal: AbortSignal.any([ctrl.signal, AbortSignal.timeout(5000)]),
        });
        if (ctrl.signal.aborted) return;
        if (!res.ok) {
          setLatest(0);
          setNotice(res.status === 401 ? "请重新登录" : res.status === 404 ?
            "当前账号无法查看这份报告" : "报告暂时不可用");
          return;
        }
        const body = await res.json();
        if (ctrl.signal.aborted) return;
        if (body.status === "pending") {
          setLatest(0);
          setNotice("首份报告待发布");
          return;
        }
        if (!request.revision) setLatest(body.revision);
        setResult(body);
      } catch {
        if (!ctrl.signal.aborted) {
          setLatest(0);
          setNotice("读取失败，请重试");
        }
      }
    }
    void query();
    return () => {
      ctrl.abort();
      window.removeEventListener("pagehide", clear);
      window.removeEventListener("pageshow", onShow);
    };
  }, [request]);

  const errors = Object.entries(result?.errors || {}).sort((a,b) => b[1]-a[1]);
  const wrong = result ? result.eligible - result.correct : 0;
  return <>
    <header><div className="wrap bar">
      <strong><svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="9" fill="#08665e"/>
        <path d="M5 17h4l3-9 6 16 3-10 2 3h4" stroke="white" fill="none" strokeWidth="2"/>
      </svg>858 <span>信号与系统</span></strong>
      <small>学情报告 · 模拟数据</small>
    </div></header>
    <main className="wrap learning">
      <div className="bar">
        <h1>知识点报告</h1>
        <button onClick={() => load(0)}>刷新最新结果</button>
      </div>
      {!result ? <section className="lr-state" role="status">{notice}</section> :
        <article data-snapshot={result.snapshot}>
          <div className="lr-title"><b>卷积</b> KP-032　·　学员 K024　·　近 30 天</div>
          <div className="lr-grid">
            <section className="lr-score">
              <h2>独立首答正确率</h2>
              <strong>{result.rate == null ? "不可计算" :
                (100 * result.rate).toLocaleString("zh-CN", { maximumFractionDigits: 1 }) + "%"}</strong>
              <div className="lr-track"><div style={{width: (result.rate || 0) * 100 + "%"}}/></div>
              <p data-count>答对 {result.correct} 题，共 {result.eligible} 题</p>
            </section>
            <section className="lr-errors">
              <h2>主错因分布 <span>共 {wrong} 题</span></h2>
              {errors.map(([key,n]) => <div className="lr-row" key={key}>
                <span>{labels[key] || "其他"}</span>
                <div className="lr-track"><div style={{width: (100 * n / wrong) + "%"}}/></div>
                <b>{n} 题</b>
              </div>)}
              {!errors.length && <p>本版无错题记录</p>}
            </section>
          </div>
          <footer className="lr-footer">
            <div>截至 {result.as_of.slice(0,10)} 00:00（北京时间）<br/>
              仅统计已核定且未看提示的独立首答。正确率不表示掌握概率。
            </div>
            <div className="lr-actions">
              <button disabled={result.revision <= 1} onClick={() => load(result.revision-1)}>上一版</button>
              <span>第 {result.revision} 版</span>
              <button disabled={result.revision >= latest} onClick={() => load(result.revision+1)}>下一版</button>
            </div>
          </footer>
        </article>}
    </main>
  </>;
}
