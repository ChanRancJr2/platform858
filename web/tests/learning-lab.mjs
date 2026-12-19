import assert from "node:assert/strict";
import { chromium } from "playwright";

const origin = process.env.LAB_ORIGIN;
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || "msedge"});
try {
  const snapshots = [];
  for (const key of ["LAB_STUDENT","LAB_TEACHER"]) {
    const context = await browser.newContext({ viewport: {width:1180, height:720} });
    const login = async value => context.addCookies([{
      // Supply the secure host-only cookie to the test context. No request is made to this URL.
      name:"__Host-platform858", value, url:"https://127.0.0.1/", httpOnly:true, secure:true, sameSite:"Lax",
    }]);
    await login(process.env[key]);
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto(origin + "/learning-lab");
    const see = text => page.getByText(text, {exact:true}).waitFor();
    const click = name => page.getByRole("button",{name,exact:true}).click();
    await see("答对 14 题，共 24 题");
    await click("上一版");
    await see("62.5%");
    await see("答对 15 题，共 24 题");
    const id = await page.locator("article").getAttribute("data-snapshot");
    assert.match(id,/^[a-f0-9-]{36}$/);
    snapshots.push(id);
    if (key === "LAB_STUDENT" && process.env.LAB_CAPTURE === "1") {
      await page.mouse.move(1,1);
      await page.screenshot({path:"../tmp/k024-verified.png", fullPage:true});
    }
    await click("下一版");
    await see("第 2 版");
    await page.setViewportSize({width:390,height:840});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await login(process.env.LAB_OPERATOR);
    await click("刷新最新结果");
    await see("当前账号无法查看这份报告");
    assert.equal(await page.locator("article").count(),0);
    assert.deepEqual(errors,[]);
    await context.close();
  }
  assert.equal(snapshots[0],snapshots[1]);
  console.log("Edge: teacher and learner match, revision navigation and access loss verified");
} finally {
  await browser.close();
}
