"""Non-sensitive whole-deck acceptance fixtures; not the Skill's default template."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "skills/pennix-pptx/scripts/backend.py"
SANS = "MiSans Latin, MiSans"
INK, PAPER, ACCENT, MUTED = "#162A39", "#F7F8F4", "#005C5B", "#425866"


def text(x, y, content, size=34, color=INK, weight="normal", family=SANS, frame=None):
    bounds = f' data-pptx-frame="{frame}"' if frame else ""
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}" font-family="{family}"{bounds}>{escape(content)}</text>')


def group(key, bounds, *nodes):
    return f'<g id="{key}" data-pptx-bounds="{bounds}">' + "".join(nodes) + "</g>"


def page(role, background, *nodes):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" lang="zh-CN" width="1280" height="720" '
        f'viewBox="0 0 1280 720" font-family="{SANS}" data-pptx-page-role="{role}">'
        f'<rect id="page-bg" data-pptx-role="background" width="1280" height="720" fill="{background}"/>'
        + "".join(nodes) + "</svg>")


def visual(tool, spec):
    spec.update({"theme": {"font_family": SANS, "accent": ACCENT, "text": INK,
                          "bg": PAPER, "surface": PAPER, "palette": [ACCENT]}, "font_size": 28})
    return tool("data_visual_svg", ["render", "--input", "-"], json.dumps(spec, ensure_ascii=False))


def technical(tool):
    chart = visual(tool, {"type": "column_chart", "key": "latency", "frame": [87, 211, 705, 416],
                          "categories": ["旧版", "新版"], "series": [{"name": "P95 延迟", "values": [84, 61]}],
                          "value_title": "P95 延迟（ms）"})
    table = visual(tool, {"type": "comparison_matrix", "key": "rollout", "frame": [87, 220, 1106, 286],
                          "headers": ["选项", "本窗口能知道什么", "要承担什么"],
                          "rows": [["先开 5%", "真实流量下的变化", "当班监控，随时回退"],
                                   ["先补压测", "继续摸清预发容量", "本周仍缺线上反馈"]],
                          "column_widths": [1, 1.7, 1.6]})
    titles = ["本周先跑 5% 灰度", "预发 P95 延迟从 84 ms 降到 61 ms", "灰度只改一个开关",
              "在两个选项中，先选小流量验证", "任一阈值触发，就结束灰度", "今天需要两个决定"]
    slides = [
        page("cover", INK,
             group("title", "72 96 520 455",
                   text(88, 164, "本周先跑", 64, PAPER, "bold", "Source Han Serif SC"),
                   text(77, 455, "5%", 192, "#F0D775", "bold", frame="77 229 465 302")),
             group("scope", "600 305 590 185", text(605, 384, "验证新版接口限流", 43, PAPER),
                   text(605, 456, "观察 30 分钟，暂不决定全量", 30, "#CBDCDC"))),
        page("content", PAPER, group("title", "80 54 1122 123", text(88, 118, titles[1], 50, weight="bold")),
             chart, group("scope", "848 230 363 285",
                          text(866, 288, "每版本三轮", 35, weight="bold"),
                          text(866, 349, "同一数据集和负载", 29, MUTED),
                          text(866, 488, "未测试线上峰值", 35, ACCENT, "bold"))),
        page("content", PAPER, group("title", "80 54 1122 123", text(88, 118, titles[2], 57, weight="bold")),
             group("flag", "88 228 1105 146",
                   '<rect x="88" y="228" width="1105" height="146" fill="#162A39"/>',
                   text(128, 318, "rate_limit_v2 = on", 37, PAPER, family="JetBrains Mono, MiSans",
                        frame="128 250 650 108"),
                   text(800, 318, "# 灰度", 34, PAPER, family="MiSans")),
             group("readout", "86 424 1107 185", text(88, 466, "5% 流量", 43, ACCENT, "bold"),
                   text(404, 466, "30 分钟", 43, ACCENT, "bold"),
                   text(748, 466, "请求配比保持不变", 34, MUTED),
                   text(88, 574, "开灰度前先记录 P95 基线", 34))),
        page("content", PAPER, group("title", "80 54 1122 123", text(88, 118, titles[3], 51, weight="bold")),
             table, group("recommendation", "85 543 1109 72",
                          text(89, 592, "前提：当班人能看面板，也能立即回退。", 32, ACCENT, "bold"))),
        page("content", PAPER, group("title", "80 54 1122 123", text(88, 118, titles[4], 56, weight="bold")),
             group("error-rate", "79 184 470 248", text(87, 230, "错误率", 32, MUTED),
                   text(81, 343, "> 0.5%", 79, ACCENT, "bold"), text(89, 406, "触发就回退", 33)),
             group("latency", "660 184 535 248", text(672, 230, "P95 延迟", 32, MUTED),
                   text(668, 343, "> 基线 × 1.2", 67, ACCENT, "bold"),
                   text(675, 406, "且连续 5 分钟", 33)),
             group("rollback", "88 500 1105 101",
                   '<rect x="88" y="500" width="1105" height="101" fill="#162A39"/>',
                   text(122, 567, "当班负责人关闭开关，再复查两个指标", 35, PAPER, "bold"))),
        page("ending", INK, group("title", "80 54 1122 123", text(87, 137, titles[5], 64, PAPER, "bold")),
             group("request", "80 242 1109 199", text(86, 315, "这周是否开 5%？", 56, "#F0D775", "bold"),
                   text(87, 413, "谁负责监控和回退？", 56, PAPER, "bold")),
             group("next", "83 526 1110 79", text(89, 575, "窗口通过后，再评估是否扩大范围。", 34, "#CBDCDC"))),
    ]
    speech = [
        "今天请大家定一件事：这周是否用百分之五的流量验证新版限流。建议先开灰度，不决定全量。预发响应时间下降，但线上峰值还没有测到。先看证据，再看退出条件。",
        "两组使用同一预发数据集、并发和请求比例，每个版本三轮，取三轮 P95 的中位数。旧版八十四毫秒，新版六十一毫秒，相差二十三毫秒。这支持小流量验证，不代表生产环境也会下降二十三毫秒。线上峰值仍须观察。",
        "本次只打开 rate_limit_v2，范围为百分之五，不同时改并发和请求配比。当班同事先记录灰度前的尾部延迟，再观察三十分钟。异常时先撤这个开关，避免多个改动混在一起。",
        "小流量试点能提供生产反馈，但必须有人盯面板并随时回退。先补压测不会影响线上，本周也仍然没有生产反馈。因为缺的是实际流量信号，建议先试点；当班和回退条件不满足就不开始。",
        "错误率超过千分之五就回退，不等延迟也变差。另一个条件是 P95 高于灰度前基线百分之二十，且连续五分钟。任意一个条件触发，当班人就关开关并复查两个指标。五分钟只约束延迟条件。",
        "请确认这周是否开百分之五，以及谁负责这三十分钟的监控和回退。窗口通过后整理结果，再讨论扩大范围，不自动全量。如果当班人没有落实，今天就不启动。",
    ]
    return titles, slides, speech, [25, 45, 35, 45, 50, 40]


def product(tool):
    titles = ["先交付离线首用，不同时铺开云端功能", "三类用户问题，需要不同证据",
              "这一轮保留哪些能力", "试点通过后，再讨论扩展"]
    table = visual(tool, {"type": "comparison_matrix", "key": "product-choice", "frame": [88, 205, 1100, 330],
                          "headers": ["能力", "本轮处置", "理由"],
                          "rows": [["本地材料制稿", "交付", "首用无需额外服务"],
                                   ["逐页讲稿", "交付", "支持真实排练与修订"],
                                   ["在线分享与语音", "暂不纳入", "避免扩大隐私与依赖边界"]],
                          "column_widths": [1.3, 1, 2]})
    slides = [
        page("cover", "#EEEAE1",
             group("title", "85 140 1110 280",
                   text(88, 235, "先把第一次使用做完整", 64, family="Source Han Serif SC"),
                   text(90, 365, "材料 → 可编辑页面 → 可排练讲稿", 40, ACCENT)),
             group("scope", "88 535 1100 90", text(90, 590, "合成决策材料：本轮不承诺云端扩展", 29, MUTED))),
        page("content", PAPER, group("title", "80 54 1122 123", text(88, 118, titles[1], 52, weight="bold")),
             group("questions", "88 230 1100 370",
                   text(90, 270, "能不能用？", 42, ACCENT, "bold"),
                   text(420, 270, "新环境首用，不手动补依赖", 34),
                   text(90, 415, "好不好讲？", 42, ACCENT, "bold"),
                   text(420, 415, "页面、备注与独立稿逐页一致", 34),
                   text(90, 560, "改了会怎样？", 42, ACCENT, "bold"),
                   text(420, 560, "局部修订保留未改对象和品牌", 34))),
        page("content", PAPER, group("title", "80 54 1122 123", text(88, 118, titles[2], 55, weight="bold")),
             table, group("limit", "88 565 1100 75", text(90, 615, "先验证首用与编辑，再扩大服务范围。", 32, ACCENT))),
        page("ending", INK,
             group("title", "88 112 1100 260", text(90, 208, titles[3], 58, PAPER, "bold"),
                   text(90, 335, "先收集首用、排练和局部修改反馈", 39, "#F0D775")),
             group("decision", "88 490 1100 115", text(90, 560, "今天确认试点范围和验收人。", 39, PAPER))),
    ]
    speech = [
        "这是一组用于验收的合成产品材料。建议先把从本地材料到成稿和讲稿的第一次使用做完整，不同时铺开在线分享和语音。要解决的是用户第一次能否拿到可用结果，而不是先列更多功能。",
        "可用性看新环境首用，不能让用户临时补依赖。表达质量看页面、备注和独立讲稿是否对应，以及能否自然讲完。修改质量看原品牌和未改对象是否保留。这三类证据不能互相代替。",
        "本轮交付本地材料制稿和逐页讲稿。在线分享和语音暂不纳入，因为它们会扩大依赖和隐私边界。暂不纳入不表示永远不做；先把当前路径的实际体验验证清楚。",
        "试点中分别收集首次使用、真实排练和局部修改反馈，再决定是否扩展服务。今天请确认试点范围和验收人，不在没有这些结果时承诺下一轮功能。",
    ]
    return titles, slides, speech, [30, 40, 45, 25]


def reference(tool):
    """A warm editorial reference: shared edges and native surfaces, not a screenshot."""
    paper, ink, accent = "#F3EADC", "#332A26", "#8B4C39"
    titles = ["先验证收益，再扩大范围", "预发结果支持试点，不支持全量",
              "保留两条不同的退出条件"]
    theme = {"font_family": SANS, "text": ink, "accent": accent,
             "bg": paper, "surface": paper, "palette": [accent]}
    chart = tool("data_visual_svg", ["render", "--input", "-"], json.dumps({
        "type": "column_chart", "key": "reference-latency", "frame": [90, 215, 710, 410],
        "categories": ["旧版", "新版"], "series": [{"name": "P95 延迟", "values": [84, 61]}],
        "value_title": "P95 延迟（ms）", "theme": theme, "font_size": 28}, ensure_ascii=False))
    table = tool("data_visual_svg", ["render", "--input", "-"], json.dumps({
        "type": "comparison_matrix", "key": "reference-conditions", "frame": [88, 230, 1104, 280],
        "headers": ["指标", "条件", "动作"],
        "rows": [["错误率", "> 0.5%", "立即回退"], ["P95 延迟", "> 基线 × 1.2，连续 5 分钟", "回退"]],
        "column_widths": [1, 2.3, 1], "theme": theme, "font_size": 28}, ensure_ascii=False))
    slides = [
        page("cover", paper, group("title", "84 112 1110 380",
             text(90, 245, titles[0], 67, ink, family="Source Han Serif SC"),
             text(90, 387, "5% 流量 · 30 分钟 · 单一开关", 42, accent)),
             group("reference-rule", "85 555 1110 70",
                   text(90, 605, "合成视觉参考：米白底、陶土强调色、共享左边线", 29, ink))),
        page("content", paper, group("title", "80 54 1122 123", text(88, 118, titles[1], 51, ink, "bold")),
             chart, group("limit", "845 240 350 260",
                          text(860, 310, "同数据、同负载", 33, ink),
                          text(860, 450, "尚未测试线上峰值", 31, accent, "bold"))),
        page("ending", paper, group("title", "80 54 1122 123", text(88, 118, titles[2], 55, ink, "bold")),
             table, group("action", "85 555 1110 70",
                          text(90, 605, "任一条件触发，就关闭灰度开关。", 34, accent, "bold"))),
    ]
    speech = [
        "这份合成稿借鉴米白背景、陶土强调色和共享左边线，不复制整页图片。建议先用百分之五的流量观察三十分钟，只改限流开关。先验证收益，再讨论是否扩大范围。",
        "两组使用同一预发数据集和负载，每版本三轮。旧版 P95 为八十四毫秒，新版六十一毫秒。这个结果支持试点，但线上峰值尚未测试，不能据此决定全量。",
        "错误率超过千分之五立即回退，不需要等待五分钟。延迟条件则是超过基线百分之二十且连续五分钟。两者任意一个触发，就由当班人关闭开关并复查指标。",
    ]
    return titles, slides, speech, [25, 45, 50]


def build(workspace: Path, tool, kind: str) -> Path:
    project = workspace / kind
    (project / "svg_output").mkdir(parents=True)
    (project / "notes").mkdir()
    titles, slides, speeches, seconds = {"technical": technical, "product": product, "reference": reference}[kind](tool)
    pages = []
    for number, (title, svg, speech, duration) in enumerate(zip(titles, slides, speeches, seconds), 1):
        key = f"{number:02d}-page"
        (project / "svg_output" / f"{key}.svg").write_text(svg)
        (project / "notes" / f"{key}.md").write_text(speech + "\n")
        pages.append({"part": f"ppt/slides/slide{number}.xml", "title": title, "seconds": duration,
                      "sources": ["合成验收材料"], "speech": speech})
    (project / "pages.json").write_text(json.dumps(pages, ensure_ascii=False, indent=2))
    return project


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--backend", type=Path, default=BACKEND)
    parser.add_argument("--kind", choices=["technical", "product", "reference"], required=True)
    args = parser.parse_args()
    def tool(name, arguments, data=None):
        return subprocess.check_output(
            [sys.executable, str(args.backend), name, "--workspace", str(args.workspace), "--", *arguments],
            input=data, text=True)
    print(build(args.workspace, tool, args.kind))
