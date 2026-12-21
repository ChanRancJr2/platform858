// Render only the fixed synthetic lesson boards. The caller owns a new directory.
import { chromium } from 'playwright';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const dir = process.argv[2];
const boards = JSON.parse(await readFile(join(dir, 'boards.json'), 'utf8'));
const browser = await chromium.launch({channel:'msedge'});
try {
  const page = await browser.newPage({offline:true});
  for (const [id, item] of Object.entries(boards)) {
    if (!/^[a-z0-9-]+$/i.test(id)) throw Error('invalid board');
    const png = await page.evaluate(({label, title, note, a, b, points, dark, step}) => {
      const c = document.createElement('canvas');
      c.width=960; c.height=540;
      const g=c.getContext('2d');
      const ink=dark?'#f0f6ff':'#122c48', sub=dark?'#a4bcd1':'#455d77';
      const teal=dark?'#52e4bb':'#007862', amber=dark?'#ffbe6c':'#af510e';
      function rect(x,y,w,h,color) {g.fillStyle=color;g.fillRect(x,y,w,h);}
      function line(path,color,width=2) {
        g.beginPath();
        path.forEach(([x,y],i)=>i?g.lineTo(x,y):g.moveTo(x,y));
        g.lineWidth=width;g.strokeStyle=color;g.stroke();
      }
      function text(s,x,y,size,color,bold=true,max=890) {
        g.font=(bold?'bold ':'')+size+'px "Microsoft YaHei"';
        g.fillStyle=color;
        if(g.measureText(s).width>max) throw Error('overflow '+s);
        g.fillText(s,x,y);
      }
      rect(0,0,960,540,dark?'#10283e':'#f6f8f4');
      rect(40,34,8,23,teal);
      text('858   /   '+label,63,54,21,teal);
      text('连续时间   ·   单位高度',697,54,20,sub,false);
      text(title,40,125,43,ink);
      const left=Math.min(a,b), right=Math.max(a,b);
      const x=i=>450+i*444/(a+b), y=j=>386-j*162/left;
      line([[450,183],[450,386],[919,386]],sub);
      for(let i=0;i<=a+b;i++){
        line([[x(i),386],[x(i),393]],sub);
        text(String(i),x(i)-6,420,22,ink,false);
      }
      text('t',926,393,22,sub,false);
      text(String(left),420,232,22,sub,false);
      g.setLineDash([5,6]);
      for (const k of new Set([left,right])) line([[x(k),224],[x(k),386]],amber);
      g.setLineDash([]);
      line(points.map(([t,v])=>[x(t),y(v)]),teal,6);
      text(left===right?'峰值时刻  '+left:'平顶  ['+left+', '+right+']',595,197,24,amber);
      text('从 0 起，宽 '+a+' 和 '+b,42,214,26,ink);
      const scale=324/(a+b), t=step??left, origin=43+scale*Math.max(0,b-t);
      rect(origin,250,scale*a,31,teal);
      rect(origin+scale*(t-b),299,scale*b,31,amber);
      rect(origin+scale*Math.max(0,t-b),343,scale*points[t][1],6,ink);
      text('t = '+t+'    重叠长度 = '+points[t][1],42,398,24,sub,false);
      line([[40,450],[915,450]],sub,1);
      text(note,42,503,28,ink);
      return c.toDataURL().split(';base64,')[1];
    },item);
    await writeFile(join(dir,id+'.png'),Buffer.from(png,'base64'),{flag:'wx'});
  }
} finally {await browser.close();}
