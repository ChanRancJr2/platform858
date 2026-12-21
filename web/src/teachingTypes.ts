import type {FormEvent} from "react";

export const roles:Record<string,string>={learner:"我的课堂",instructor:"考试与签分",coach:"私教答疑",
  moderator:"申诉复核",registrar:"班级资格",manager:"资料管理"};
export const errors:Record<string,string>={plot:"作图",overlap:"重叠区间",piece:"分段计算",shift:"翻转平移",other:"其他"};
export const labels:Record<string,string>={received:"已收妥",assigned:"已发放",declined:"已拒绝本次建议",seen:"已确认提示曝光",
  first:"已保留首答",correction:"已保存订正",marked:"已签认首答",hint:"提示已打开，请确认是否看过",taken:"教师已接管",
  returned:"已交还",noted:"教师回复已保存",corrected:"已更正",verified:"复算通过",clarify:"需要补充条件",
  teacher:"转教师",queued:"等待核验",released:"片段核验通过",scheduled:"考试已安排",closed:"考试已解除",signed:"已签分",
  revised:"已改判",candidate:"候选已生成",late:"迟到建议已隔离",filed:"申诉已受理",approved:"新讲义与题解已核准",
  left:"已离班",joined:"已重入",suspended:"已停用",delivered:"已送达",not_delivered:"未送达",unknown:"未知",pending:"待核送达",
  upcoming:"待开考",exam:"独立考试中",holding:"已截止，等待解除",outside:"可自习",none:"未看提示"};
export const date=(s:string)=>new Date(s).toLocaleString("zh-CN",{hour12:false});
export function values(e:FormEvent<HTMLFormElement>){e.preventDefault();return new FormData(e.currentTarget)}
export function hasText(f:FormData,k:string){return String(f.get(k)??"").trim()}

export type Problem={topic:string;a:number|null;b:number|null;t:number|null;claim:number|null;origin:boolean|null;unit:boolean|null;continuous:boolean|null};
export const problemText=(q:Problem)=>[q.topic==="overlap"?"重叠长度":q.topic==="shift"?"翻转平移":"其他题型",
  "宽 "+(q.a??"?")+"、"+(q.b??"?"),"t = "+(q.t??"?"),q.claim==null?"":"所给值 "+q.claim].filter(Boolean).join(" · ");
export type Lesson={code:string;label:string;version:string;permit:number;playable?:boolean};
export type Message={id:string;at:string;revision:number;problem:Problem;parts:string[];outcome:string;cursor:number;more:boolean;
  correction?:{reason:string;received:boolean}};
export type Impact={stop:string;reason:string;at:string;unreleased:number;solutions:string[];publications:number;
  approved:boolean;corrected:number;notified:number;pending?:number;candidate?:{version:string;label:string;text:string};
  worklist?:{id:string;name:string;problem:Problem}[]};
export type Slot={slot:number;point:number};
export type Criterion=Slot&{label:string;max:number};
export type Score=Slot&{units:number;error:string|null};
export type Grade={revision:number;id:string;at:string;total:number;points:(Score&{max:number;reason:string})[]};
export type Paper={id:string;version:string;start:string;due:string;release:string;receipt?:Slip;
  questions?:{slot:number;prompt:string}[];points?:Criterion[];grades?:Grade[];pending?:Claim};
export type Slip={id:string;at:string;receipt:string};
export type Claim=Slot&{id:string;reason:string};
export type Task={id:string;round:string;slot:number;error:string;text:string;basis?:string;valid:boolean;received:boolean;
  first:number|null;answers:string[];decisions:boolean[];revision:number;hint:string;hints:string[];tiers:number;can_ack:boolean};
export type Practice={items:Task[];score:{correct:number;eligible:number;rate:number|null;assigned:number;missing:number;submitted:number;unknown:number;seen:number;as_of:string}};
export type Suggestion=Slot&{error:string;choices:{id:string;text:string}[]};
export type Guard={control:number;membership:number;exam_revision:number;phase:string;thread:string;taken:boolean;study:boolean};
export type Learner=Guard&{member:boolean;name:string;notice:boolean;history?:Message[];pages?:Lesson[];notes?:{text:string;at:string}[];
  class_id:string;practice?:Practice;paper?:Paper};
export type Student=Guard&{student:string;name:string;active:boolean;id:string;revision:number;notice:string;notice_revision:number;
  receipt?:Slip;pending?:Claim;blocked?:boolean;answers?:(Slot&{value:string})[];grades?:Grade[];practice?:Practice;suggestions?:Suggestion[];
  candidate?:{late:boolean;points:(Score&{basis:string})[]};questions?:{id:string;outcome:string;problem:Problem;waiting:boolean;
    released:number;retrieved:number;used:number;parts:string[];at:string}[]};
export type Staff={exam?:string;version:string;learners?:Student[];pages?:Lesson[];impact?:Impact;
  start:string;due:string;release:string;questions?:{slot:number;prompt:string}[];points?:Criterion[];
  bank?:{code:string;prompt:string;criteria:string[]}[]};
export type Board={csrf:string}&({role:"learner";data:Learner}|{role:"instructor"|"coach"|"moderator"|"registrar"|"manager";data:Staff});
export const keyOf=(p:Slot)=>p.slot+"."+p.point;
export const samePoint=(p:Slot,q:Slot)=>keyOf(p)===keyOf(q);
