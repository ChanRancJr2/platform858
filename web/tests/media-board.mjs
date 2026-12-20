// Synthetic reference frame and a deliberate right-edge crop. No remote resources.
import { chromium } from "playwright";
import { mkdir, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";

const dir = new URL("../../.local/p0611-input/", import.meta.url);
const browser = await chromium.launch({channel: "msedge"});
try {
  const page = await browser.newPage({ offline: true });
  const frames = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 1200;
    canvas.height = 675;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#f7f6f1";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#143d43";
    ctx.font = "bold 45px Microsoft YaHei";
    ctx.fillText("矩形卷积", 72, 91);
    ctx.font = "32px Microsoft YaHei";
    ctx.fillText("等宽条件", 74, 157);
    ctx.fillStyle = "#1b6660";
    ctx.fillRect(716, 42, 424, 126);
    ctx.fillStyle = "white";
    ctx.font = "28px Microsoft YaHei";
    ctx.fillText("时移练习", 746, 86);
    ctx.font = "44px Consolas";
    ctx.fillText("x(t-4)", 746, 143);
    ctx.strokeStyle = "#baccc9";
    ctx.lineWidth = 2;
    for (let n=0; n<=5; n++) {
      const x = 120 + n*190;
      ctx.beginPath();
      ctx.moveTo(x, 220);
      ctx.lineTo(x, 574);
      ctx.stroke();
      ctx.fillStyle = "#143d43";
      ctx.font = "36px Arial";
      ctx.textAlign = "center";
      ctx.fillText(String(n), x, 622);
    }
    ctx.strokeStyle = "#143d43";
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.moveTo(120, 212);
    ctx.lineTo(120, 560);
    ctx.lineTo(1110, 560);
    ctx.stroke();
    ctx.strokeStyle = "#c55629";
    ctx.lineWidth = 9;
    ctx.beginPath();
    ctx.moveTo(120, 555);
    ctx.lineTo(500, 234);
    ctx.lineTo(880, 555);
    ctx.stroke();
    const crop = document.createElement("canvas");
    crop.width = 565;
    crop.height = canvas.height;
    crop.getContext("2d").drawImage(canvas, 0, 0);
    return [canvas, crop].map(c => c.toDataURL().split(",")[1]);
  });
  await mkdir(dir, {recursive:true});
  for (const [index, name] of ["board", "crop"].entries()) {
    const bytes = Buffer.from(frames[index], "base64");
    await writeFile(new URL(name+".png", dir), bytes, {flag:"wx"});
    console.log(name, createHash("sha256").update(bytes).digest("hex"));
  }
} finally {
  await browser.close();
}
