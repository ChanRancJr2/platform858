import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import test from "node:test";
import { chromium } from "playwright";

test("本地服务探测、断连及恢复", { timeout: 45000 }, async (t) => {
  const python = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";
  const server = spawn(python, [
    "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1",
    "--port", "0", "--no-access-log", "--no-use-colors",
  ], {
    cwd: new URL("../../backend/", import.meta.url), windowsHide: true,
    env: { ...process.env, APP858_ENV: "test" },
  });
  const closed = once(server, "exit");
  t.after(async () => {
    if (server.exitCode === null) server.kill();
    await closed;
  });
  t.signal.addEventListener("abort", () => server.kill(), { once: true });
  const lines = createInterface({ input: server.stderr });
  const url = await new Promise((resolve, reject) => {
    lines.on("line", line => {
      const match = line.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) resolve(match[1]);
    });
    closed.then(() => reject(new Error("API 启动失败，请检查配置和依赖")), reject);
  });

  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "msedge" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.setDefaultTimeout(8000);
  const errors = [];
  const script = page.waitForResponse(res => res.request().resourceType() === "script");
  page.on("pageerror", error => errors.push(error.message));
  const home = await page.goto(url, { waitUntil: "networkidle" });
  assert.equal(home.status(), 200);
  assert.match((await script).headers()["content-type"], /javascript/);
  assert.deepEqual(errors, []);
  assert.match(await page.locator("body").innerText(), /业务尚未就绪/);
  await page.getByText("业务尚未就绪").waitFor();
  await page.getByText("HTTP 200").waitFor();
  await page.getByText("HTTP 503").waitFor();
  if (process.env.SCREENSHOT_PATH) await page.screenshot({ path: process.env.SCREENSHOT_PATH });
  const refresh = page.getByRole("button", { name: "重新检查" });
  await page.route("**/health/live", route => route.abort());
  await refresh.click();
  await page.getByText("无法确认服务状态").waitFor();
  assert.equal(await page.getByText("HTTP 200").count(), 0);
  await page.unroute("**/health/live");
  await page.route("**/health/ready", route => route.fulfill({ status: 200, json: {} }));
  const badResponse = page.waitForResponse("**/health/ready");
  await refresh.click();
  await badResponse;
  await refresh.waitFor();
  await page.getByText("无法确认服务状态").waitFor();
  await page.unroute("**/health/ready");
  await refresh.click();
  await page.getByText("业务尚未就绪").waitFor();
  await page.setViewportSize({ width: 360, height: 740 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
  assert.deepEqual(errors, []);
});
