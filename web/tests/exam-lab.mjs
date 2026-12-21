import assert from "node:assert/strict";
import {button,capture,click,ready,scenario,see} from "./steps.mjs";

const path="/teaching-lab", widths=[320,768,1024,1366];
const refresh=page=>click(page,"刷新进度");
async function score(page,key,value,reason,error=""){
  await page.getByLabel("得分 "+key).fill(String(value));
  await page.getByLabel("错因 "+key).selectOption(error);
  await page.getByLabel("分项依据 "+key).fill(reason);
}
await scenario(async open=>{
  const teacher=await open("instructor",path);
  for(const who of ["甲同学","乙同学","丙同学"])await teacher.getByLabel(who).check();
  await teacher.getByLabel(/两个从零开始/).check();
  await teacher.getByLabel(/同起点/).check();
  await capture(teacher,"exam-compose",widths);
  await click(teacher,"确认组卷 · 2 题 3 人");
  await see(teacher,"独立考试中");
  const student=await open("alice",path);
  await see(student,"独立考试中");
  assert.equal(await button(student,"提交问题").count(),0);
  await student.getByLabel("重叠区间").fill("[0,1]");
  await student.getByLabel("卷积值").fill("1");
  await student.getByLabel("顶部形状").fill("平顶");
  await capture(student,"exam-taking",widths);
  let submissions=0,lookups=0;
  student.on("request",r=>{
    if(r.url().endsWith("/submissions"))submissions++;
    if(r.url().endsWith("/receipt"))lookups++;
  });
  // Simulate a visibility transition without opening another window. Hold the real
  // GET so the draft cannot briefly appear before classroom access is rechecked.
  const visibility=hidden=>student.evaluate(hidden=>{
    if(hidden){
      Object.defineProperty(document,"hidden",{configurable:true,value:true});
      Object.defineProperty(document,"visibilityState",{configurable:true,value:"hidden"});
    }else{
      delete document.hidden;
      delete document.visibilityState;
    }
    document.dispatchEvent(new Event("visibilitychange"));
  },hidden);
  await visibility(true);
  await student.getByLabel("重叠区间").waitFor({state:"detached"});
  const gate=Promise.withResolvers();
  await student.route("**/api/v1/teaching",async route=>{
    await gate.promise;
    await route.continue();
  },{times:1});
  const recheck=student.waitForRequest("**/api/v1/teaching");
  try{
    await visibility(false);
    assert.equal((await recheck).method(),"GET");
    assert.equal(await student.locator("input").count(),0);
  }finally{gate.resolve()}
  await ready(student);
  assert.equal(await student.getByLabel("重叠区间").inputValue(),"[0,1]");
  assert.equal(await student.getByLabel("卷积值").inputValue(),"1");
  assert.equal(await student.getByLabel("顶部形状").inputValue(),"平顶");
  assert.equal(submissions,0);
  assert.equal(lookups,0);
  // A different authenticated learner on the same page must neither inherit nor resurrect it.
  for(const name of ["BO","ALICE"]){
    await visibility(true);
    await student.getByLabel("重叠区间").waitFor({state:"detached"});
    await student.context().addCookies([{name:"__Host-platform858",value:process.env["LAB_"+name],
      url:"https://127.0.0.1/",httpOnly:true,secure:true,sameSite:"Lax"}]);
    await visibility(false);
    await see(student,name==="BO"?/乙同学/:/甲同学/);
    for(const label of ["重叠区间","卷积值","顶部形状"])assert.equal(await student.getByLabel(label).inputValue(),"");
    if(name==="BO")await student.getByLabel("卷积值").fill("separate");
  }
  assert.equal(submissions,0);
  assert.equal(lookups,0);
  await student.getByLabel("重叠区间").fill("[0,1]");
  await student.getByLabel("卷积值").fill("1");
  await student.getByLabel("顶部形状").fill("平顶");
  // Commit the real request but discard the receipt body in transit.
  await student.route("**/exam-attempts/*/submissions",async route=>{
    const reply=await route.fetch();
    assert.equal(reply.status(),201);
    await route.fulfill({response:reply,json:{}});
  },{times:1});
  await click(student,"确认交卷");
  await see(student,"响应中断，请查原操作。");
  await click(student,"查原操作");
  await see(student,"已查回原交卷回执，无需再次提交。");
  await see(student,"答卷已收妥");
  assert.equal(submissions,1);
  assert.equal(lookups,1);
  assert.equal(await student.locator("input").count(),0);
  await refresh(teacher);
  await teacher.getByText("教师提前结束并解除限制").click();
  await teacher.getByLabel("解除依据").fill("本组合成考试结束，停止收卷");
  await click(teacher,"结束并解除");
  await click(teacher,"丙同学 · 未交");
  await teacher.getByLabel("核查结果").selectOption("delivered");
  await teacher.getByLabel("送达证据").fill("核对模拟通知凭据");
  await click(teacher,"登记核查");
  await see(teacher,"考试通知　已送达");
  await click(teacher,"甲同学 · 已交");
  await click(teacher,"生成量表候选");
  await see(teacher,/量表候选 · 离线模拟/);
  await score(teacher,"1.1",0,"区间位置不符","overlap");
  await score(teacher,"1.2",2,"数值正确");
  await score(teacher,"2.1",5,"保留了平顶");
  await teacher.getByLabel("签认意见").fill("逐项复核三处");
  await capture(teacher,"exam-sign",widths);
  await click(teacher,"确认签分");
  await see(teacher,/第 1 版签分 · 7 分/);
  await teacher.getByLabel("选题依据").fill("针对重叠区间选三题");
  await click(teacher,"确认发放 3 题");
  await refresh(student);
  await click(student,"复练本");
  await see(student,/布置 3/);
  const exercises=student.locator("article.tc-record");
  const first=exercises.nth(0),last=exercises.nth(2);
  await first.getByLabel("独立作答").fill("1");
  await first.getByRole("button",{name:"提交首答"}).click();
  await ready(student);
  await last.getByRole("button",{name:/查看提示 1/}).click();
  await ready(student);
  await see(student,"提示曝光未知");
  await click(student,"我已看到提示 1");
  await last.getByLabel("独立作答").fill("3");
  await last.getByRole("button",{name:"提交首答"}).click();
  await ready(student);
  await refresh(teacher);
  const review=teacher.locator("article.tc-record").filter({hasText:"第 1 题"});
  await review.getByLabel("首答判定").selectOption("yes");
  await review.getByLabel("判定依据").fill("重叠为一个单位");
  await review.getByRole("button",{name:"签认首答"}).click();
  await ready(teacher);
  await refresh(student);
  await see(student,"1 / 1");
  await capture(student,"exam-practice",widths);
  await click(student,"考试与成绩");
  await student.getByLabel("申诉理由").fill("请复核区间长度是否可以给步骤分");
  await click(student,"提交申诉");
  await see(student,/正在复核/);
  const moderator=await open("moderator",path);
  await see(moderator,/请复核区间长度/);
  assert.equal(await moderator.getByLabel(/得分 /).count(),1);
  await score(moderator,"1.1",1,"端点有误，长度正确，给一步分","overlap");
  await moderator.getByLabel("签认意见").fill("其余两项保持原判");
  await capture(moderator,"exam-revision",widths);
  await click(moderator,"签认改判");
  await see(moderator,"当前没有待处理的申诉。");
  await refresh(student);
  await see(student,/第 2 版签分 · 8 分/);
  await see(student,/第 1 版签分 · 7 分/);
  await click(student,"复练本");
  assert.equal(await exercises.count(),3);
  await see(student,"1 / 1");
  assert.equal(submissions,1);
  console.log("AC20 real form, 1 submission, 1 receipt read, 3 practice tasks, grade 7 to 8, exposure excluded");
});
