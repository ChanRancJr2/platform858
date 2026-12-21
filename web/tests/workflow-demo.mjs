import assert from "node:assert/strict";
import {chromium} from "playwright";

const origin = process.env.LAB_ORIGIN;
const seconds = Number(process.env.APP858_DEMO_SECONDS);
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(Number.isInteger(seconds) && seconds > 0 && seconds <= 900);
const browser = await chromium.launch({
  channel: "msedge",
  headless: process.env.APP858_DEMO_SMOKE === "1",
});
try {
  const pages = [];
  for (const [role, caption] of [
    ["CASHIER", "核款专员"], ["ADMISSIONS", "招生顾问"],
    ["REVIEWER", "运营审批"], ["EDITOR", "内容编辑"],
  ]) {
    const context = await browser.newContext({viewport: {width: 1280, height: 820}, serviceWorkers: "block"});
    await context.route("**/*", route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    await context.addCookies([{name: "__Host-platform858", value: process.env["LAB_"+role],
      url: "https://127.0.0.1/", httpOnly: true, secure: true, sameSite: "Lax"}]);
    const page = await context.newPage();
    await page.goto(origin + "/workflow-lab");
    await page.getByText(caption + "　/　首次营销联调").waitFor({timeout: 8000});
    if (role === "EDITOR" || role === "REVIEWER") {
      assert.equal(await page.locator("nav button[aria-pressed]").count(), 10);
      await page.getByRole("link",{name:"统一工作台"}).click();
      await page.getByRole("link",{name:"作品管理"}).waitFor({timeout:8000});
      if(role==="EDITOR")await page.getByText("查看原任务").waitFor({timeout:8000});
    }
    pages.push(page);
  }
  console.log("四个独立岗位已就绪。请在交接后刷新。关闭全部演练窗口或等待 "+seconds+" 秒后结束。");
  const until = Date.now()+seconds*1000;
  while (browser.isConnected() && pages.some(page=>!page.isClosed()) && Date.now()<until) {
    await new Promise(resolve=>setTimeout(resolve, 500));
  }
} finally {
  await browser.close();
}
