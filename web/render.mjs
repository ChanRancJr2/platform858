// Offline rendering of course diagrams and channel-specific slides.
import { chromium } from "playwright";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";

const file = process.argv[2];
const {cards, format, topic, label, offset=0, total=cards.length} = JSON.parse(readFileSync(file, "utf8"));
const dims = {wide:[1280,720], vertical:[720,1280], card:[900,1200], banner:[1200,675]};
const [width,height]=dims[format];
const tall=height>width;
const browser=await chromium.launch({channel:process.env.ACADEMY_BROWSER || "msedge",headless:true});
try{
 const page=await browser.newPage({viewport:{width,height}});
 await page.route("**/*",route=>route.abort());
 const lines=(points,stroke="#087868",weight=6,fill="none") =>
   '<path d="'+points+'" stroke="'+stroke+'" stroke-linecap="round" stroke-linejoin="round" stroke-width="'+weight+'" fill="'+fill+'"/>';
 function plot(order,copy){
   let body="";
   const mark=(x,y,label,fill="#29495c")=>'<text x="'+x+'" y="'+y+'" fill="'+fill+'" font-size="23" font-family="Arial,Microsoft YaHei" text-anchor="middle">'+label+'</text>';
   for(let i=1;i<18;i++) body+=lines("M"+(i*40)+" 15v214","#dbe9e7",1);
   for(let i=1;i<6;i++) body+=lines("M20 "+i*40+"h700","#dbe9e7",1);
   body+=lines("M25 196 H718 M696 187l22 9 -22 9 M80 218V22l-8 14 M80 22l8 14","#546d79",2);
   if(topic==="sample"){
     const val=i=>114-62*Math.sin(i/65);
     body+=lines(Array.from({length:601},(_,i)=>(i?"L":"M")+(i+81)+" "+val(i)).join(" "));
     for(let k=10;k<601;k+=order===1?120:48){
       body+=lines("M"+(k+81)+" 196V"+val(k),"#e58538",3)+'<circle cx="'+(k+81)+'" cy="'+val(k)+'" r="6" fill="#e58538"/>';
     }
     body+=mark(51,46,"x(t)")+mark(705,225,"t");
   }else if(topic==="shift"){
     const left=/左移|t\s*\+\s*2/.test(copy) && !/向右/.test(copy);
     const x=left?342:146, dest=left?146:342;
     body+=lines("M"+x+" 194V95h196V194","#e58538",5,"#fdf1df");
     body+=lines("M"+dest+" 194V95h196V194","#087868",6,"#caeee6");
     body+=lines(left?"M435 59h-194l13 -9m-13 9 13 9":"M241 59h194l-13 -9m13 9 -13 9","#253c55",3);
     body+=mark(340,41,left?"−2 s":"+2 s")+mark(x+98,144,"x(t)")+mark(dest+98,144,"y(t)");
     for(let i=0;i<3;i++) body+=mark(146+i*196,225,String((left?-1:1)+2*i));
   }else{
     if(/翻转|交集|重叠区间|平移/.test(copy) && !/不等宽|三角/.test(copy)){
       body+=lines("M118 194V61H602V194","#e58538",5,"#fdeedc");
       body+=lines("M239 194V61H481V194","#087868",6,"#b4ebde");
       body+=mark(360,39,"t = 3 s")+mark(360,138,"[0, 2]","#085548");
       for(let i=0;i<5;i++) body+=mark(118+i*121,225,String(i-1));
     }else{
       body+=lines("M80 194L270 61H460L650 194","#087868",7,"#c8ede5");
       body+=lines("M270 194V61H460V194","#e58538",3);
       body+=mark(54,68,"2")+mark(705,226,"t");
       for(let i=0;i<4;i++) body+=mark(80+i*190,225,String(i*2));
     }
   }
   return '<svg viewBox="0 0 740 235" width="100%" aria-hidden="true">'+body+'</svg>';
 }
 const html='<!doctype html><meta charset="utf-8"><style>'+
 '*{box-sizing:border-box}body{font-family:"Microsoft YaHei",sans-serif;margin:0;background:#f7faf7;color:#122f43;padding:5.3vw 6vw;display:flex;flex-direction:column;height:100vh}'+
 'header,footer{display:flex;align-items:center;justify-content:space-between;font-weight:600;letter-spacing:.04em}header{color:#087868;font-size:'+(tall?'3.1':'1.85')+'vw}'+
 'h1{margin:'+(tall?'7':'2.6')+'vw 0 0;font-size:'+(tall?'6.1':'3.95')+'vw;line-height:1.38;font-weight:800;letter-spacing:-.03em}'+
 'main{margin:auto 0;display:grid;grid-template-columns:'+(tall?'1fr':'1.1fr 1fr')+';gap:4vw;align-items:center}'+
 'article{font-size:'+(tall?'4.4':'2.65')+'vw;line-height:1.65;white-space:pre-wrap;overflow-wrap:anywhere}'+
 'section{border-radius:2vw;background:#edf5f2;padding:3vw 1.8vw}footer{border-top:2px solid #d5e3de;padding-top:2.1vw;font-size:'+(tall?'2.5':'1.55')+'vw;color:#4d666c}'+
 'small{font-size:inherit;color:#79552b}.num{font-family:Arial;font-variant-numeric:tabular-nums}'+
 '</style><header><div>858  /  信号与系统</div><div class="num"></div></header><h1></h1><main><section></section><article></article></main><footer><span></span><small></small></footer>';
 for(let i=0;i<cards.length;i++){
   const card=cards[i];
   await page.setContent(html);
   await page.evaluate(({card,label,n,figure})=>{
     document.querySelector("h1").textContent=card.title;
     document.querySelector("article").textContent=card.text;
     document.querySelector("section").innerHTML=figure;
     document.querySelector(".num").textContent=n;
     document.querySelector("footer span").textContent=card.source;
     document.querySelector("small").textContent=label+"  ·  模拟课程";
     const main=document.querySelector("main"),footer=document.querySelector("footer"),article=document.querySelector("article");
     for(let k=0;k<26 && (document.body.scrollHeight>innerHeight || main.getBoundingClientRect().bottom>footer.getBoundingClientRect().top);k++) {
       article.style.fontSize=(parseFloat(getComputedStyle(article).fontSize)*.94)+"px";
     }
     if(document.body.scrollHeight>innerHeight+2 || parseFloat(getComputedStyle(article).fontSize)<19) throw Error("slide overflow");
   },{card,label,n:String(offset+i+1).padStart(2,"0")+"  /  "+String(total).padStart(2,"0"),figure:plot(offset+i,card.text)});
   await page.screenshot({path:join(dirname(file),"slide-"+(offset+i)+".png")});
 }
}finally{await browser.close()}
