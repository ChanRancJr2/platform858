"""Offline evidence pack. No live client or arbitrary output paths."""
import argparse
import csv
from html import escape
from itertools import combinations
import json
from pathlib import Path
from time import perf_counter_ns

from app.cloud_contracts import CHAT, EMBED
from app.evidence_checks import Control
from app.media_review import CHANNELS, candidate, inspect
from app.platform_run import CASES, encode, unique
from app.vector_search import digest
from tests.test_w11 import cases, observe, compare

LOCAL = Path(__file__).resolve().parents[2] / ".local"


def read_live(folder):
    results, ids, actions = [], set(), set()
    for case, spec in CASES.items():
        row = json.loads((folder / f"{case}.json").read_text("utf8"), object_pairs_hook=unique)
        if (row["case"] != case or row["refs"] != list(spec.required) or row["read"] != [404, 200, 404]
                or spec.required[-1] not in row["ranks"]["fused"]):
            raise ValueError("incomplete case")
        for model in (EMBED, CHAT):
            path = folder / f"{case}-{model}.jsonl"
            start, end = [json.loads(line, object_pairs_hook=unique)
                          for line in path.read_text("utf8").splitlines()]
            if (start.get("status") != "unknown" or end["status"] != "verified" or end["http"] != 200
                    or any(start[k] != end[k] for k in ("case", "model", "input", "action"))
                    or (case, model) != (end["case"], end["model"])
                    or end["input"] != digest(encode(case, model)[1].decode())
                    or not end["request_id"] or end["request_id"] in ids or end["action"] in actions
                    or model == CHAT and end["action"] != row["action"]
                    or type(end["ms"]) is not int or end["ms"] < 0
                    or type(end["tokens"]) is not int or end["tokens"] < 1):
                raise ValueError("review original receipt")
            ids.add(end["request_id"])
            actions.add(end["action"])
            results.append((case, model, end["tokens"], end["ms"],
                            " / ".join(row["ranks"]["fused"]), " → ".join(row["refs"])))
    return results


def replay():
    ids = cases()
    with Path(__file__).with_name("w11_sim.csv").open(encoding="utf-8-sig") as stream:
        source = list(csv.DictReader(stream))
    pairs = {name: {} for name in ids}
    for row in source:
        name = row["case_id"]
        for k in (3, 5):
            start = perf_counter_ns()
            row[f"k{k}"] = pairs[name][k] = observe(name, k)
            row[f"us{k}"] = (perf_counter_ns() - start) // 1000
        row.update(human=None, edit_minutes=None, bill=None, calls=0, next="按岗位复核")
    compare(ids, pairs)
    return source


def table(labels, rows):
    return ('<div class="scroll"><table><thead><tr>'
            + "".join(f"<th>{escape(k)}</th>" for k in labels.split())
            + "</tr></thead><tbody>" + "".join(
                "<tr>" + "".join(f"<td>{escape(str(col))}</td>" for col in row) + "</tr>"
                for row in rows) + "</tbody></table></div>")


STYLE = """
*{box-sizing:border-box}body{background:#f4f5f1;color:#182f3b;font:16px/1.65 'Microsoft YaHei',sans-serif;
margin:0 auto;padding:4vw;max-width:1190px}header{padding:32px;background:#112e3a;color:white;
border-top:6px solid #37b893;border-radius:12px}h1{font-size:clamp(24px,4vw,38px);margin:6px 0 12px}
h2{margin:42px 0 12px}small,header a{color:#87e4cf}a{color:#006950;text-underline-offset:4px}
section,details{padding:20px 24px;margin:12px 0;background:white;border-radius:12px}
.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px}
td,th{text-align:left;vertical-align:top;border-bottom:1px solid #dfebe6;padding:9px}
th{background:#e6f0eb;white-space:nowrap}summary{cursor:pointer;font-weight:bold}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:24px;align-items:center}
svg{width:100%;display:block}p{margin:10px 0}nav{margin-top:16px}nav a{margin-right:20px}
@media(max-width:760px){.pair{grid-template-columns:1fr}section,details{padding:14px}}
"""


def build(folder, live=None):
    if not __debug__:
        raise RuntimeError("assertions required")
    rows = replay()
    real = read_live(live) if live else []
    control = Control(1, 1, True)
    items = [candidate(channel, control) for channel in CHANNELS]
    for item in items:
        inspect(item, control)
    repeats = sum(a.copy == b.copy for a, b in combinations(items, 2))
    page = ['<!doctype html><html lang="zh"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width,initial-scale=1">',
            '<title>858 · P06 验收记录</title><style>', STYLE, '</style><body>',
            '<header><small>858　/　企业 AI 能力平台　　 P06.10</small><h1>从原始依据到待审草稿</h1>',
            '合成材料 · 内部工程复核 · 未对外发布',
            '<nav><a href="#live">云端调用</a><a href="#compare">逐题对照</a>'
            '<a href="#media">五渠道样稿</a></nav></header><h2 id="live">01　云端调用</h2><section>']
    if real:
        page += [f'固定三题 · {len(real)} 次请求 · {sum(r[2] for r in real)} token · 账单待核',
                 table("题号 模型 token 毫秒 融合顺序 最终引用", real),
                 '<p>每题两条材料。每行的排名与引用均为该题最终结果。计时包含本机凭据读取和网络往返。</p>',
                 '<p>三题均先隐藏草稿，接收确认后可读，撤权后再次隐藏。已限定依据，不能由此推断开放域准确率。</p>']
    else:
        page.append("本次只生成离线对照，未读取云端记录。")
    page += ['</section><h2 id="compare">02　W11-SIM 1.0　逐题对照</h2><section>',
             '合成结构化回放 · 基线 K=3 / 候选 K=5 · 12 道已知题与 4 道独立复核题 · 外部请求为零',
             table("题号 预期 基线 候选 耗时μs(基线/候选) 待人工核对",
                   [(r["case_id"], r["expected"], r["k3"], r["k5"], f"{r['us3']}/{r['us5']}",
                     r["human_review"]) for r in rows]),
             '<p>自动断言通过，两版观察相同。耗时为单次进程内回放。人工意见、返工时长与账单均待补。</p>',
             '<a href="observations.json">查看完整输入、禁止行为、岗位和逐题结果</a></section>',
             '<h2 id="media">03　五渠道图文与脚本</h2>',
             f'<p>独立合成样例 KB01.v1 第 5 页 E3 · 完全相同的整篇文案 {repeats}/10 对 · 共用推导，表达质量待评。</p>']
    folder.mkdir(parents=True, exist_ok=False)
    for item in items:
        c = item.channel
        label, kind, *_ = CHANNELS[c]
        for suffix, raw in [("svg", item.board), ("vtt", item.captions), ("txt", item.copy)]:
            (folder / f"{c}.{suffix}").write_text(raw, encoding="utf8")
        page += ['<details' + (' open' if c == "XHS" else '') + f'><summary>{label}　·　{kind}</summary>',
                 '<div class="pair">', item.board, table("秒 分镜 口播与字幕",
                 [(f"{i*6}–{i*6+6}", shot, line)
                  for i, (shot, line) in enumerate(zip(item.shots, item.voice, strict=True))]),
                 '</div>', f'<a href="{c}.svg">图卡</a>　<a href="{c}.vtt" download>字幕</a>　'
                 f'<a href="{c}.txt">文稿</a></details>']
    (folder / "observations.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf8")
    (folder / "index.html").write_text("".join(page) + "</body></html>", "utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--include-receipts", action="store_true")
    args = parser.parse_args()
    build(LOCAL / ("p06-report" if args.include_receipts else "p06-offline"),
          LOCAL / "p0610" if args.include_receipts else None)
