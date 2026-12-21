"""Local static review bundle. Synthetic text and scoped processed previews only."""

import json
import re
import sys
from html import escape

from app.course import stamp
from app.media_review import convolution

from .course_lab import CUTS
from .course_sources import ROOT, digest

# Each page is a finished editorial unit, labeled by scenario, with an independent graph.
ARTICLES = {
    "XHS-A": (
        "小红书",
        "明明会写积分，画出来怎么总是尖顶？",
        [
            (
                "错图｜两题都画成了三角形",
                "模拟备考情境。我把两个宽 2 的框翻转、平移，只有完全对齐的一瞬间面积最大。这题画尖顶没错。可第二题换成宽 1 和 3，我还是照抄了这个尖顶。",
                2,
                2,
            ),
            (
                "卡点｜短框已经进去了",
                "我用手指挡住答案，把宽 1 的框往里推。刚刚全部进入时，积分已经是 1。继续推，它还在大框里，面积凭什么马上变小？",
                1,
                3,
            ),
            (
                "复画｜补回漏掉的两格",
                "在横轴标出 0、1、3、4。从第 1 格到第 3 格，重叠始终是 1。把这一段画平，最后一格才向下连到 0。",
                1,
                3,
            ),
            (
                "换题｜这次先别连线",
                "下图是刚才的校对图。把两个宽度换成 2 和 5，平顶会有多长？私信说说你卡在找交点、写积分还是连线，演示由人工接待。",
                1,
                3,
            ),
        ],
    ),
    "XHS-B": (
        "小红书",
        "先别连线，标完这 4 个时刻再画",
        [
            (
                "批注 01｜起点 0",
                "连续时间下，固定区间 [0,1]，把另一个翻转成 [t−3,t]。当 t 为 0，只有一个公共端点，长度为零。",
                1,
                3,
            ),
            ("批注 02｜进入 1", "移动右端刚好到 1，整个短框第一次被盖住。标点 (1,1)。先别往下画。", 1, 3),
            (
                "批注 03｜离开 3",
                "移动左端 t−3 刚到 0，整个短框仍被盖住。标点 (3,1)。两点间用水平线连接。",
                1,
                3,
            ),
            (
                "批注 04｜终点 4",
                "移动左端碰到 1，两框分离。标点 (4,0)。现在按顺序连线。私信告诉我哪一个端点最难找，人工一起核图。",
                1,
                3,
            ),
        ],
    ),
    "WX-A": (
        "微信公众号",
        "做第二遍还错，可能是练习顺序出了问题",
        [
            (
                "一道做过的题，换个宽度再试",
                "模拟练习记录。第一次我先看答案，再补积分。两个宽 2 的矩形，结果是三角形。第二次遮住答案，看到的还是矩形，我直接画了尖顶。直到代入 t = 2，才发现新题给的是宽 1 和 3。",
                2,
                2,
            ),
            (
                "把答案留到最后",
                "先写出重叠区间。固定 [0,1]，移动 [t−3,t]。试算三个位置，t 为 1、2、3 时面积都是 1。最高处三个点等高，再看中间整个区间，短框始终完全被覆盖。图形必须有平顶。",
                1,
                3,
            ),
            (
                "第二天，给自己换一道题",
                "换成宽 2、3。先预测完整覆盖能持续多久，再算进入和离开的位置。对照下图，两个时刻是 2 和 3。错了就在草稿边上记下第一次偏离的步骤。想一起复查练习顺序，可以留言预约人工咨询。",
                2,
                3,
            ),
        ],
    ),
    "WX-B": (
        "微信公众号",
        "一次卷积专题课怎样拆成三次练习",
        [
            (
                "第一轮，只判断",
                "教学示范。先给一对等宽矩形，要求学生用一句话说明为何只有一个最高点。把“形状一样”追问到两块的宽度和完全重叠的持续时间。暂时不展示积分。",
                2,
                2,
            ),
            (
                "第二轮，只计算",
                "换成宽 2 和 3。给出固定框 [0,2] 和移动框 [t−3,t]，让学生分别写出交集左右端点。取较小右端减较大左端，负值归零。代入 t = 2 和 t = 3，两个结果都是 2。",
                2,
                3,
            ),
            (
                "第三轮，交换题目检查",
                "换成宽 1 和 3。让同伴只看图反推两块宽度。纵轴最高为 1，支撑总长为 4，可以反推出 1 和 3。写出平顶区间 [1,3] 再交换答案。以上是示范教法，课程安排请向人工咨询。",
                1,
                3,
            ),
        ],
    ),
    "ZH-A": (
        "知乎",
        "为什么两个矩形卷积有时是梯形？",
        [
            (
                "有一段时间，短矩形完全落在长矩形里",
                "取从零开始、单位高度的连续矩形，宽度为 a、b，0 < a ≤ b。卷积在实数 t 上等于 [0,a] 与 [t−b,t] 的交集长度。两个区间端点相接时，单点的积分为零。",
                2,
                3,
            ),
            (
                "把“完全落在里面”写成不等式",
                "移动右端至少到 a，左端还没有超过 0。这要求 a ≤ t ≤ b。在这段区间内，积分一直是 a。之前从 0 线性增加，之后到 a+b 线性降至 0，区间外为零。",
                2,
                3,
            ),
            (
                "临界情况",
                "当 a = b，两个时刻并在一起，平顶长度 b−a 为零，才出现三角形。可以换 a = 1、b = 3 验算，最高值 1 持续两格。欢迎在评论里写下验算过程。",
                2,
                2,
            ),
        ],
    ),
    "ZH-B": (
        "知乎",
        "“矩形卷积必然是三角形”漏掉了哪个条件？",
        [
            (
                "只要一个反例就足够",
                "取单位高度的连续矩形，支撑分别为 [0,1] 与 [0,3]。令 y(t) 为两者卷积，t 取实数。翻转平移后，积分区间为 [0,1] 与 [t−3,t] 的交集。",
                1,
                3,
            ),
            (
                "逐段核验",
                "t ≤ 0 或 t ≥ 4 时 y = 0。0 < t < 1 时 y = t。1 ≤ t ≤ 3 时 y = 1。3 < t < 4 时 y = 4−t。两处折点左右连续，最大值持续两格，排除了三角形。",
                1,
                3,
            ),
            (
                "补全条件",
                "在上述正宽、单位高度、连续矩形的设定下，平顶长度等于两宽之差的绝对值。两者等宽时该长度为零。试把两个宽度都设为 2，用分段式检查 t = 2 的峰值。",
                2,
                2,
            ),
        ],
    ),
}


def chart(a, b):
    points = convolution(a, b)
    path = " ".join(f"{40 + 100 * t},{196 - 70 * y}" for t, y in points)
    ticks = "".join(f'<text x="{40 + t * 100}" y="224">{t}</text>' for t, _ in points)
    return f"""<svg viewBox="0 0 600 248" role="img" aria-label="宽{a}和{b}的卷积">
    <path d="M40 24V196H568" fill="none" stroke="#aabcc9" stroke-width="2"/>
    <polyline points="{path}" stroke="#007966" fill="none" stroke-width="5"/>
    <g text-anchor="middle" font-size="18" fill="#234261">{ticks}<text x="575" y="216">t</text>
    <text x="17" y="{202 - 70 * min(a, b)}">{min(a, b)}</text></g></svg>
    <small>连续时间 · 从零起 · 高均为 1 · 宽 {a} 和 {b}</small>"""


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f2f5f7;color:#142f4a;font:16px/1.8 'Microsoft YaHei',sans-serif}
header,main{max-width:1120px;margin:auto;padding:20px}header{border-bottom:1px solid #cfdae3}
h1,h2,h3,p{margin:.4em 0}h1{font-size:26px}h2{font-size:22px}small,summary{color:#366981}
nav{display:flex;flex-wrap:wrap;gap:6px;padding-top:12px}button{background:white;color:#194766;
border:1px solid #c8d5df;border-radius:6px;padding:9px 13px;font-weight:bold;cursor:pointer}
button[aria-pressed=true]{background:#095e59;color:white}section{background:white;border:1px solid #dbe3e9;
padding:22px;border-radius:12px;margin:10px 0 20px}section p{max-width:40em}svg{width:min(100%,500px);display:block}
video{display:block;background:#071928;width:100%;max-height:68vh;border-radius:6px}
.grid{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(270px,1fr);gap:22px}
aside button{display:block;width:100%;margin:8px 0;text-align:left;line-height:1.8}summary{cursor:pointer}
@media(max-width:740px){.grid{display:block}header,main,section{padding:12px}}
@media print{header,button{display:none}section{break-inside:avoid}}
"""


def render(folder):
    report = json.loads((folder / "report.json").read_text("utf8"))
    blocks = {}
    for key, (channel, title, pages) in ARTICLES.items():
        body = f"<small>{channel}　·　合成示范</small><h2>{title}</h2>"
        for i, (heading, line, a, b) in enumerate(pages, 1):
            body += f"<section><small>{key}　 /　{i:02}　·　{len(pages):02}</small><h3>{heading}</h3>"
            body += f"<p>{line}</p>{chart(a, b)}</section>"
        blocks[key] = body
    for key in CUTS:
        item = report["cuts"][key]
        if digest(folder / (key + ".mp4")) != item["digest"]:
            raise ValueError("file changed")
        shots = "".join(
            f"""<button data-at="{shot["start"]}">{stamp(shot["start"] * 1000)[3:8]}　
            {escape(shot["line"])}<br><small>原片 {stamp(shot["source"][0] * 1000)[:8]} –
            {stamp(shot["source"][1] * 1000)[:8]}</small></button>"""
            for shot in item["shots"]
        )
        status = (
            "退修样本 · 缺 00:41:40 等宽前提，无口播，禁止交付" if key.endswith("r1") else "合成样片 · 待审"
        )
        blocks[key] = f"""<small>{status}</small><h2>{escape(item["heading"])}</h2>
        <div class="grid"><video controls preload="metadata" poster="{key}-0.png" src="{key}.mp4"></video>
        <aside><b>{item["source"]}　/　{item["width"]} × {item["height"]}　/　{item["duration"]} 秒</b>
        {shots}<small>点击分镜定位到成片。原片时间保留在每个镜头下方。</small></aside></div>"""
    nav = "".join(f'<button aria-pressed="false" data-id="{key}">{key}</button>' for key in blocks)
    panels = "".join(f'<article id="{key}" hidden>{body}</article>' for key, body in blocks.items())
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>858 · 选片室</title>
    <style>{STYLE}</style><header><small>858　 /　 P07　 /　 信号与系统</small>
    <h1>矩形卷积 · 五渠道选片室</h1>6 份图文　·　4 条视频　·　另保留 1 条退修对照
    <details><summary>查看简报与样本边界</summary>面向复习卷积的备考生，解决把所有矩形卷积画成尖顶的困惑。
    目标为引导描述卡点和人工咨询。图文采用自绘图，视频采用两份合成课件整理版与两句既有合成示范音。
    分镜由标注生成。仅本机预览，未经业务签发。</details><nav>{nav}</nav></header><main>{panels}</main>
    <script>
    const buttons=document.querySelectorAll('nav button');
    for(const button of buttons)button.onclick=()=>{{
      for(const b of buttons){{
        const panel=document.getElementById(b.dataset.id);
        panel.hidden=b!==button;
        b.setAttribute('aria-pressed',String(!panel.hidden));
        if(panel.hidden)panel.querySelector('video')?.pause();
      }}
    }};
    for(const b of document.querySelectorAll('aside button'))b.onclick=()=>{{
      const v=b.closest('article').querySelector('video'); v.pause(); v.currentTime=Number(b.dataset.at);
    }};
    buttons[0].click();
    </script></html>"""
    with (folder / "index.html").open("x", encoding="utf8") as out:
        out.write(html)


if __name__ == "__main__":
    (run,) = sys.argv[1:]
    if not re.fullmatch("p07-[a-z0-9-]+", run):
        raise ValueError("expected p07-*")
    render(ROOT / ".local" / run)
