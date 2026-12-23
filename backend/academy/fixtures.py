"""Synthetic 858 material. All wording, cohorts, offers and people are fictional."""
from __future__ import annotations

from datetime import date
from hashlib import sha256
from uuid import UUID,uuid5,NAMESPACE_URL
import json
import re
from psycopg.types.json import Jsonb
from sqlalchemy import text

from .db import row,rows,audit

YEAR=2027
DAY=date(2026,12,23)
DATASET="signals-2027.1"
PEOPLE=[("demo","演示管理员","admin"),("ops","周一 · 运营","editor"),("advisor","林顾问","advisor"),
        ("teacher","顾老师","teacher"),("S01","夏同学","student"),("S02","何同学","student")]
TOPICS={"conv":"连续时间卷积","sample":"理想采样","shift":"信号时移"}
COURSE={
    "conv":("卷积先找重叠区间","两个单位高度矩形信号的支撑区间分别为 [0,2] 和 [0,4] 秒。"
            "计算卷积时，将第二个信号翻转并平移，得到 [t-4,t]，与 [0,2] 取交集。"
            "重叠长度为 max(0,min(2,t)-max(0,t-4))，结果在 2 到 4 秒间保持为 2。"
            "两个矩形等宽时才得到三角形；不等宽时中间出现平台。","讲义第 18 页","00:00:03–00:00:21"),
    "sample":("采样频率如何选","对严格带限的连续时间信号，最高频率为 3 kHz。"
              "理想冲激采样后频谱按采样频率周期延拓。为避免混叠，取采样频率大于 6 kHz，"
              "例如 8 kHz，采样周期为 125 微秒。不要把角频率当作普通频率。"
              "临界频率还需考虑端点谱线，实际选取应留出过渡带。","讲义第 36 页","00:00:02–00:00:20"),
    "shift":("时移到底向哪边","信号 x(t) 只在 [1,3] 秒内非零。"
             "考察 y(t)=x(t-2) 时，令 1≤t-2≤3，解得 3≤t≤5。"
             "波形整体向右移动 2 秒，宽度保持 2 秒。"
             "若改为 x(t+2)，区间变成 [-1,1] 秒，波形左移。","讲义第 9 页","00:00:02–00:00:19"),
}
PRICES=[
    ("starter","基础班",980,90,1,"每周集中答疑","每周 4 小时，入门试听后练习基础题"),
    ("plus","强化班",1680,180,3,"每天群答疑","每周 6 小时，含推导题专项讲评"),
    ("mentor","督学班",2680,270,5,"每周一对一答疑","每周 8 小时，跟进错题和复测"),
]
ALLOWED=["content","admissions","assessment","tutor","platform","data"]


def uid(label:str) -> UUID:
    return uuid5(NAMESPACE_URL,"https://example.invalid/858/"+label)


def fingerprint(data)->str:
    return sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def put_source(c,code,topic,kind,name,body,location,*,permitted=None,attributes=None,
               revision=1,active=True,media=None,cohort=YEAR):
    material_id=uid(f"source/{code}/{revision}")
    source_group={"source_group":DATASET,"simulated":True, "as_of":str(DAY),**(attributes or {})}
    new=row(c,"""INSERT INTO source(id,code,revision,cohort,topic,kind,name,body,location,media,digest,
             active,permitted,attributes) VALUES(:id,:code,:v,:cohort,:topic,:kind,:name,:body,:location,
             :media,:digest,:active,:allowed,:attrs) ON CONFLICT (code,revision) DO NOTHING RETURNING id""",
             id=material_id,code=code,v=revision,cohort=cohort,topic=topic,kind=kind,name=name,body=body,
             location=location,media=media,digest=fingerprint([name,body,location,media]),active=active,
             allowed=permitted if permitted is not None else ALLOWED,attrs=Jsonb(source_group))
    if new:
        # Small passages find a fact; retrieval returns the full parent with context.
        sentences=[s for s in re.split("(?<=[。！？])",body) if s.strip()]
        for i in range(0,len(sentences),2):
            part="".join(sentences[i:i+2])
            c.execute(text("""INSERT INTO chunk(id,source_id,seq,body) VALUES(:id,:src,:i,:body)"""),
                      dict(id=uid(f"{material_id}/{i}"),src=material_id,i=i//2,body=part))
    return material_id


def seed(c):
    for who,display,duty in PEOPLE:
        c.execute(text("""INSERT INTO account(id,display_name,duty) VALUES(:who,:name,:role)
                ON CONFLICT (id) DO NOTHING"""),dict(who=who,name=display,role=duty))
    for code,(title,body,page,video) in COURSE.items():
        put_source(c,code+"-note",code,"note",title,body,page,attributes={"lesson":code})
        put_source(c,code+"-clip",code,"video","试听 · "+title,body,video,
                   attributes={"lesson":code,"level":"基础","start":3 if code=="conv" else 2,
                               "end":{"conv":21,"sample":20,"shift":19}[code]})
    put_source(c,"weekly","time","sample","在职一周学习量","工作日晚间安排 3 次 40 分钟回放，周末用 2 小时复盘。每周合计 4 小时，基础班可回看 90 天。","学习计划第 1 页")
    put_source(c,"feedback","foundation","review","入门试听反馈","基础薄弱的同学反馈，先找端点再画重叠区间更容易跟上。","模拟评价截图 · 已脱敏",attributes={"scope":"模拟授权展示"})
    put_source(c,"score","foundation","score","2026 届成绩摘要","2026 届合成教学样本共 12 人，覆盖一组学员，不代表全部考生。","模拟成绩表 · 第 1 页",attributes={"year":2026,"range":"一组合成样本"})
    put_source(c,"private","conv","teacher","内部批改备注","错例待教师复核，未批准对外展示。","内部记录",permitted=["assessment"])
    put_source(c,"revoked","sample","note","过期样章","已勘误，不能作为采样条件。","过期讲义第 3 页",active=False)
    for code,name,price,replay,counts,support,plan in PRICES:
        for start,end,value in [(date(2026,1,1),date(2026,9,1),price-120),(date(2026,9,1),date(2028,1,1),price)]:
            c.execute(text("""INSERT INTO offering(code,cohort,name,price_cents,start_on,end_on,replay_days,
                    reviews,support,plan) VALUES(:code,:y,:name,:cents,:start,:end,:r,:n,:s,:p) ON CONFLICT DO NOTHING"""),
                      dict(code=code,y=YEAR,name=name,cents=value*100,start=start,end=end,r=replay,n=counts,s=support,p=plan))
    for who in ["S01","S02","S03","S04"]:
        c.execute(text("""INSERT INTO roster(person,cohort,group_code,registration,active)
                VALUES(:who,:year,'starter',:ref,true) ON CONFLICT DO NOTHING"""),
                  dict(who=who,year=YEAR,ref="R-"+who))


def offers(c,cohort=YEAR,as_of=DAY):
    return rows(c,"""SELECT code,cohort,name,price_cents,price_cents/100 AS price,replay_days,reviews,
             support,plan,start_on,end_on FROM offering WHERE cohort=:y AND start_on<=:d AND :d<end_on
             ORDER BY price_cents""",y=cohort,d=as_of)
