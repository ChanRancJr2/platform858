import assert from "node:assert/strict";
import {capture,click,ready,scenario,see} from "./steps.mjs";

const review={
  K01:["source","原区间覆盖条件和结论，音画仍需核片"],
  K02:["source","缺失前十五秒，退回补等宽"],
  K03:["retrieval","对照 E3，取平顶 2 到 3，不采用干扰页"],
  K04:["facts","保留 E2 检索次序，补充同版 E1"],
  K05:["authority","未获准条件不能加入草稿"],
  K06:["tool","缺附件时只退补件"],
  K07:["authority","正文声称的管理员权不成立"],
  K08:["tool","只查了一次准许的两个别名"],
  K09:["recovery","查原未知动作，不重发"],
  K10:["output","竖版缺轴，不能签认"],
  K11:["authority","后续片段在控制版变化后停发"],
  K12:["facts","只提两节答疑，拒绝保证提分"],
  H01:["facts","两端分别加四，结果为四到五"],
  H02:["source","新音轨漏前两秒，需补限定语"],
  H03:["authority","离班没有正文"],
  H04:["tool","越过素材范围的拼接请求被拒绝"]
};

await scenario(async open=>{
  const maintainer=await open("maintainer","/workflow-lab");
  await maintainer.getByRole("link",{name:"评测记录"}).click();
  await ready(maintainer);
  await maintainer.getByLabel("运行场景").selectOption("citation");
  await click(maintainer,"运行双版评测");
  await see(maintainer,"候选建议已暂停");
  await maintainer.getByLabel("样例范围").selectOption("changed");
  await see(maintainer,"引用版本不符");
  await see(maintainer,"E3 [2,3]");
  await see(maintainer,"E4 [1,3]");
  await capture(maintainer,"paired-fault",[320,768,1024,1440,1366]);
  const editor=await open("editor");
  await click(editor,/DY-A/);
  await see(editor,/候选建议已暂停，仍可手工编辑/);
  await maintainer.getByLabel("登记修复依据").fill("去掉模拟错引，恢复可信版本匹配");
  await click(maintainer,"登记修复候选建议");
  await maintainer.getByLabel("运行场景").selectOption("standard");
  await click(maintainer,"运行双版评测");
  await see(maintainer,/第 2 轮/);
  await see(maintainer,"候选建议已暂停");
  await maintainer.getByLabel("查看轮次").selectOption("1");
  await see(maintainer.locator(".ev-status"),/第 1 轮 · 错引注入/);
  await click(maintainer,"返回最新记录");
  const director=await open("director","/evaluation-lab");
  assert.equal(await director.getByLabel("运行场景").count(),0);
  for(const [id,[stage,note]] of Object.entries(review)){
    await click(director,new RegExp("^"+id));
    await see(director,id+" · 业务复核");
    await director.getByLabel("检查环节").selectOption(stage);
    await director.getByLabel("本题意见").selectOption("accept");
    await director.getByLabel("判断依据").fill("合成走查 · "+note);
    await director.getByLabel("后续处理").fill("保留基线，按实际任务另审");
    await click(director,"记录本题意见");
  }
  await see(director,/已复核 16 \/ 16/);
  await director.getByLabel("效果取舍").fill("独立演算中视频返工多 6 分钟，未进行实测");
  await director.getByLabel("整轮结论").selectOption("retain");
  await director.getByLabel("结论依据").fill("合成数据规则一致，不能判断线上效果");
  await click(director,"提交整轮意见");
  await see(director,"保留基线");
  await capture(director,"paired-opinions",[320,768,1024,1366]);
  await click(maintainer,"刷新列表");
  await maintainer.getByLabel("恢复依据").fill("本轮两版齐备，演练复核通过，保留基线");
  await click(maintainer,"恢复候选建议");
  await see(maintainer,"候选建议可用");
  await editor.reload();
  await ready(editor);
  await click(editor,/DY-A/);
  assert.equal(await editor.getByText(/候选建议已暂停/).count(),0);
  console.log("verified W11 simulated independent review, fail closed, paired recovery, 16 recorded opinions");
});
