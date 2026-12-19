import { useRef, useState } from "react";

type Action = "login" | "renew" | "logout" | "read";
type Task = { revision: number; state: string };

async function session(action: Exclude<Action, "read">, key: string) {
  const challenge = await fetch("/api/v1/session/csrf", { cache: "no-store", redirect: "error" });
  if (!challenge.ok) throw new Error();
  const { csrf } = await challenge.json();
  return fetch("/api/v1/session/" + action, {
    method: "POST", redirect: "error",
    headers: {
      "X-CSRF-Token": csrf,
      ...(action === "login" ? { Authorization: "Bearer " + key } : {}),
    },
  });
}

export function SessionLab() {
  const secret = useRef<HTMLInputElement>(null);
  const task = useRef<HTMLInputElement>(null);
  const [signedIn, setSignedIn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("请使用本次实验生成的访问密钥。");
  const [snapshot, setSnapshot] = useState<Task>();

  async function perform(action: Action) {
    if (busy) return;
    setBusy(true);
    setSnapshot(undefined);
    const key = secret.current?.value ?? "";
    if (secret.current) secret.current.value = "";
    try {
      const result = action === "read"
        ? await fetch("/api/v1/tasks/" + encodeURIComponent(task.current!.value.trim()),
                      { cache: "no-store", redirect: "error" })
        : await session(action, key);
      if (!result.ok) {
        if (result.status === 401) setSignedIn(false);
        setNote(result.status === 401 ? "请重新登录" : result.status === 404
          ? "任务不可见" : result.status === 403 ? "请求校验失败" : "服务暂不可用");
      } else if (action === "read") {
        const data = await result.json();
        if (!Number.isInteger(data.revision) || typeof data.state !== "string") throw new Error();
        setSnapshot(data);
        setNote("已核验访问权限");
      } else {
        setSignedIn(action !== "logout");
        setNote({ login: "登录成功", renew: "已续期", logout: "已退出" }[action]);
      }
    } catch {
      setNote("无法确认操作结果，请检查连接。");
    } finally {
      setBusy(false);
    }
  }

  return <main className="wrap lab">
    <div className="bar"><strong>858 信号与系统</strong><small>隔离实验</small></div>
    <section className="banner">
      <h1>会话验证</h1>
      <p>验证登录、任务访问和会话失效。仅使用合成账号。</p>
    </section>
    <section className="probes">
      <div className="bar"><h3>{signedIn ? "任务查询" : "账号登录"}</h3>
        <em data-state={signedIn ? "正常" : ""}>{signedIn ? "已登录" : "未登录"}</em>
      </div>
      <form onSubmit={event => {event.preventDefault(); void perform(signedIn ? "read" : "login");}}>
        {signedIn ?
          <label key="task">任务编号<input required ref={task} disabled={busy} pattern="[0-9a-fA-F-]{36}" /></label> :
          <label key="secret">实验密钥<input required autoComplete="off" ref={secret} disabled={busy} type="password" /></label>}
        <div className="actions">
          <button disabled={busy}>{signedIn ? "查询任务" : "登录"}</button>
          {signedIn && <>
            <button type="button" disabled={busy} onClick={() => perform("renew")}>续期</button>
            <button type="button" disabled={busy} onClick={() => perform("logout")}>退出</button>
          </>}
        </div>
      </form>
      <div role="status">{busy ? "正在核验…" : note}</div>
      {snapshot && <div className="result">任务状态 {snapshot.state} · 修订 {snapshot.revision}</div>}
    </section>
  </main>;
}
