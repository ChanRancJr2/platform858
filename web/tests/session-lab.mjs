import assert from "node:assert/strict";
import { chromium } from "playwright";

const origin = process.env.LAB_ORIGIN;
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "msedge" });
try {
  const page = await browser.newPage({ viewport: {width: 1240, height: 780} });
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto(origin + "/session-lab");
  const button = name => page.getByRole("button", { name, exact: true });
  const see = text => page.getByText(text, { exact: true }).waitFor();
  await page.getByLabel("实验密钥").fill(process.env.LAB_KEY);
  await button("登录").click();
  await see("登录成功");
  const cookies = await page.context().cookies();
  const sid = cookies.find(c => c.name === "__Host-platform858");
  assert.ok(sid && sid.httpOnly && sid.secure && sid.sameSite === "Lax");
  assert.ok(!(await page.evaluate(() => document.cookie)).includes(sid.value));
  await page.getByLabel("任务编号").fill(process.env.LAB_TASK);
  await button("查询任务").click();
  await see("任务状态 queued · 修订 1");
  await page.getByLabel("任务编号").fill("00000000-0000-0000-0000-000000000000");
  await button("查询任务").click();
  await see("任务不可见");
  assert.equal(await page.locator(".result").count(), 0);
  await button("续期").click();
  await see("已续期");
  await button("退出").click();
  await see("已退出");
  assert.ok(!(await page.context().cookies()).some(c => c.name === sid.name));
  assert.deepEqual(errors, []);
  if (process.env.LAB_SCREENSHOT) await page.screenshot({path: process.env.LAB_SCREENSHOT});
} finally {
  await browser.close();
}
