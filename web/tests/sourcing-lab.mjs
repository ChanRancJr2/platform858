import assert from "node:assert/strict";
import {button,capture,click,ready,scenario,see} from "./steps.mjs";

await scenario(async open=>{
  const teacher=await open("teacher");
  const manager=await open("manager");
  const check=async(p,name,action)=>{
    await click(p,new RegExp(name));
    const note=p.getByLabel("核对依据或退回原因");
    await note.fill(action.includes("知识")?"已复算，反例在 1 到 3 为平顶":"已核独立授权及整份画面与配音");
    await note.press("Tab");
    assert.ok(await button(p,action).evaluate(node=>node===document.activeElement));
    await click(p,action);
    await see(p,/第 1 次/);
  };
  await click(manager,/原课/);
  assert.ok(await button(manager,"核准整版宣传").isDisabled());
  await see(manager,/未准原声、未准浮层/);
  await capture(manager,"file-hold",[320,768,1024,1440,1366]);
  for(const name of ["讲义","V-02"]){
    await check(teacher,name,"核准知识与反例");
    await check(manager,name,"核准整版宣传");
    await see(manager,"公开准用");
  }
  await capture(manager,"source-release");
  await teacher.context().close();
  await manager.context().close();
  const editor=await open("editor");
  await click(editor,/XHS-A/);
  await editor.getByLabel("取材范围").selectOption("attachments");
  await editor.getByLabel("附上授权讲义整理版").uncheck();
  await click(editor,"建立简报");
  await see(editor,/第 5 页卷积配图/);
  assert.equal(await editor.locator("video").count(),0);
  await editor.getByLabel("人工提纲").fill("先找出等宽条件，再画反例");
  await click(editor,"保存提纲与附件");
  await editor.reload();
  await ready(editor);
  await see(editor,"人工提纲　先找出等宽条件，再画反例");
  await capture(editor,"brief-needs-input");
  await editor.getByLabel("补入授权讲义整理版").check();
  await click(editor,"保存提纲与附件");
  await click(editor,"保存草稿");
  await editor.getByText(/查阅核准事实/).click();
  const anchors=editor.getByRole("img",{name:"合成讲义第 5 页公式与卷积图"});
  await anchors.waitFor();
  assert.equal(await anchors.locator("rect[data-region]").count(),2);
  for(const [label,part] of [["定位公式","formula"],["定位卷积图","figure"]]){
    await click(editor,label);
    assert.equal(await anchors.locator("rect[data-active=true]").getAttribute("data-region"),part);
  }
  await capture(editor,"source-locations",[320,768,1366]);
  await click(editor,/DY-A/);
  await editor.getByLabel("取材范围").selectOption("topic");
  await click(editor,"建立简报");
  await click(editor,"保存草稿");
  const title=await editor.getByLabel("标题",{exact:true}).inputValue();
  const subtitle=editor.getByLabel(/字幕稿/);
  const before=await subtitle.inputValue();
  let unblock, captured;
  const paused=new Promise(resolve=>{unblock=resolve});
  const arrived=new Promise(resolve=>{captured=resolve});
  await editor.route("**/suggestions/*",async route=>{
    const response=await route.fetch();
    captured();
    await paused;
    await route.fulfill({response}).catch(()=>{});
  },{times:1});
  await click(editor,"生成本版候选");
  await Promise.race([arrived,editor.waitForTimeout(5500).then(()=>{throw new Error("missing offer")})]);
  await click(editor,/XHS-A/);
  unblock();
  await see(editor,/错图复盘/);
  assert.equal(await editor.getByLabel("采用字幕").count(),0);
  await click(editor,/DY-A/);
  await editor.getByLabel("采用字幕").check();
  await click(editor,"仅采用所选字段");
  await see(editor,"此候选对应旧稿，仅供查阅。");
  assert.equal(await editor.getByLabel("标题",{exact:true}).inputValue(),title);
  assert.notEqual(await subtitle.inputValue(),before);
  assert.ok(await button(editor,"提交审核").isDisabled());
  await capture(editor,"subtitle-only",[320,768,1024,1440,1366]);
  console.log("AC02-05 UI roles, keyboard, attachment, interrupted response, scoped adoption");
});
