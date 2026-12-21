import assert from "node:assert/strict";
import {chromium} from "playwright";

const origin = process.env.LAB_ORIGIN;
const seconds = Number(process.env.APP858_DEMO_SECONDS);
const scene = process.env.APP858_DEMO_SCENE ?? "marketing";
const roles = {
  marketing: [
    ["CASHIER", "核款专员"], ["ADMISSIONS", "招生顾问"],
    ["REVIEWER", "运营审批"], ["EDITOR", "内容编辑"],
  ],
  tutoring: [
    ["INSTRUCTOR", "考试与签分"], ["MANAGER", "资料管理"],
    ["COACH", "私教答疑"], ["ALICE", "我的课堂"],
  ],
  exam: [
    ["MODERATOR", "申诉复核"], ["REGISTRAR", "班级资格"],
    ["INSTRUCTOR", "考试与签分"], ["ALICE", "我的课堂"],
  ],
};
assert.ok(Object.hasOwn(roles, scene));
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(Number.isInteger(seconds) && seconds > 0 && seconds <= 900);
const browser = await chromium.launch({
  channel: "msedge",
  headless: process.env.APP858_DEMO_SMOKE === "1",
});
try {
  const pages = [];
  for (const [role, caption] of roles[scene]) {
    const context = await browser.newContext({viewport: {width: 1280, height: 820}, serviceWorkers: "block"});
    await context.route("**/*", route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    await context.addCookies([{name: "__Host-platform858", value: process.env["LAB_"+role],
      url: "https://127.0.0.1/", httpOnly: true, secure: true, sameSite: "Lax"}]);
    const page = await context.newPage();
    if (scene === "marketing") {
      await page.goto(origin + "/workflow-lab");
      await page.getByText(caption + "　/　首次营销联调").waitFor({timeout: 8000});
    } else {
      await page.goto(origin + "/teaching-lab");
      await page.getByRole("heading", {name: caption, level: 1, exact: true}).waitFor({timeout: 8000});
      await page.locator("main[aria-busy=false]").waitFor({timeout: 8000});
      if (role === "ALICE") await page.getByRole("button", {name: "提交问题"}).waitFor({timeout: 8000});
    }
    if (role === "EDITOR" || role === "REVIEWER") {
      assert.equal(await page.locator("nav button[aria-pressed]").count(), 10);
      await page.getByRole("link",{name:"统一工作台"}).click();
      await page.getByRole("link",{name:"作品管理"}).waitFor({timeout:8000});
      if(role==="EDITOR")await page.getByText("查看原任务").waitFor({timeout:8000});
    }
    await page.evaluate(title => { document.title = "858 · " + title; }, caption);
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
