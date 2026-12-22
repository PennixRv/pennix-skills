#!/usr/bin/env python3
"""Exercise the real installed backend; run inside a registered scratch workspace."""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

import presentation_fixture as fixture


def run(work: Path, skill: Path, document_python: Path) -> dict:
    if not work.is_dir() or any(work.iterdir()):
        raise ValueError("acceptance workspace must be an empty existing directory")
    backend = skill / "scripts/backend.py"

    def command(argv, data=None):
        result = subprocess.run([str(a) for a in argv], input=data, text=True,
                                capture_output=True, timeout=600)
        with (work / "commands.log").open("a") as output:
            output.write(json.dumps([str(a) for a in argv]) + "\n" + result.stdout + result.stderr + "\n")
        if result.returncode:
            raise RuntimeError(f"acceptance command failed: {argv[0]}: {result.stderr[-1200:]}")
        return result.stdout

    def tool(name, arguments, data=None):
        return command([sys.executable, backend, name, "--workspace", work, "--", *arguments], data)

    status = json.loads(command([sys.executable, backend, "status"]))
    results = {}
    for kind in ("technical", "product", "reference"):
        project = fixture.build(work, tool, kind)
        calibration = json.loads(tool("text_measure", [
            "calibrate", f"/work/{kind}", "--role", "body:MiSans Latin, MiSans:34",
            "--role", "serif:Source Han Serif SC:64:bold", "--role", "code:JetBrains Mono, MiSans:37",
            "--sample", "灰度 P95 5% rate_limit_v2 = on", "--json"]))
        if any(row["substituted"] or row["missing_glyphs"] for row in calibration["font_diagnostics"]):
            raise ValueError("actual font calibration contains substitution or missing glyphs")
        tool("svg_quality_checker", [f"/work/{kind}", "--quick-generate", "--canonical-authoring",
                                     "--stage", "final", "--receipt", "json"])
        tool("svg_to_pptx", [f"/work/{kind}", "--quick-generate", "--native-charts-and-tables",
                             "--no-animations", "--with-notes", "-o", f"/work/{kind}.pptx"])
        command([document_python, skill / "scripts/speaker_notes.py",
                 work / f"{kind}.pptx", project / "pages.json", work / f"{kind}-讲稿.md"])
        render = work / f"{kind}-render"
        render.mkdir()
        tool("render", ["--headless", "--convert-to", "pdf", "--outdir",
                        f"/work/{kind}-render", f"/work/{kind}.pptx"])
        pdf = render / f"{kind}.pdf"
        command(["pdftoppm", "-scale-to", "1280", "-png", pdf, render / "page"])
        pages = json.loads((project / "pages.json").read_text())
        if len(list(render.glob("page-*.png"))) != len(pages):
            raise ValueError("rendered page count differs")
        with zipfile.ZipFile(work / f"{kind}.pptx") as deck:
            names = deck.namelist()
            if not any(ET.fromstring(deck.read(n)).find(
                    ".//{http://schemas.openxmlformats.org/drawingml/2006/main}tbl") is not None
                    for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")):
                raise ValueError("native table missing")
            if kind != "product" and (
                    not any(n.startswith("ppt/charts/chart") and n.endswith(".xml") for n in names)
                    or not any(n.startswith("ppt/embeddings/") for n in names)):
                raise ValueError("native chart or workbook missing")
        results[kind] = {"pages": len(pages), "notes": "matched", "render": "passed",
                         "pdf_fonts": command(["pdffonts", pdf])}

    original = work / "technical.pptx"
    original_bytes = original.read_bytes()
    tool("pptx_to_svg", ["/work/technical.pptx", "--roundtrip", "-o", "/work/edited"])
    page = work / "edited/authoring-svg-flat/slide_02.svg"
    old, new = "预发 P95 延迟从 84 ms 降到 61 ms", "预发 P95：84 ms 对比 61 ms"
    content = page.read_text()
    if content.count(old) != 1:
        raise ValueError("selected title is not unique")
    page.write_text(content.replace(old, new))
    tool("svg_quality_checker", ["/work/edited", "--roundtrip", "--receipt", "json"])
    tool("svg_to_pptx", ["/work/edited", "--roundtrip", "--native-charts-and-tables",
                         "-o", "/work/revised.pptx"])
    with zipfile.ZipFile(original) as before, zipfile.ZipFile(work / "revised.pptx") as after:
        for name in before.namelist():
            preserve = (name.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/",
                                         "ppt/charts/", "ppt/embeddings/", "ppt/notesSlides/"))
                        or name in {f"ppt/slides/slide{n}.xml" for n in (1, 3, 4, 5, 6)})
            if preserve and before.read(name) != after.read(name):
                raise ValueError(f"unselected source object changed: {name}")
        if new not in after.read("ppt/slides/slide2.xml").decode():
            raise ValueError("selected title edit missing")
    if original.read_bytes() != original_bytes:
        raise ValueError("input was modified")
    command([document_python, skill / "scripts/speaker_notes.py", work / "revised.pptx",
             work / "technical/pages.json", work / "revised-讲稿.md"])
    render = work / "revised-render"
    render.mkdir()
    tool("render", ["--headless", "--convert-to", "pdf", "--outdir", "/work/revised-render",
                    "/work/revised.pptx"])
    command(["pdftoppm", "-scale-to", "1280", "-png", render / "revised.pdf", render / "page"])
    # Exercise actual roundtrip edits, including the upstream SC-to-SimSun regression.
    cover = work / "edited/authoring-svg-flat/slide_01.svg"
    cover.write_text(cover.read_text().replace("本周先跑", "本周先试"))
    svg_namespace = "http://www.w3.org/2000/svg"
    ET.register_namespace("", svg_namespace)
    for number in (2, 4):
        source = work / f"edited/authoring-svg-flat/slide_{number:02d}.svg"
        tree = ET.parse(source)
        metadata = next(tree.iter(f"{{{svg_namespace}}}metadata"))
        value = json.loads(metadata.text)
        if number == 2:
            value["series"][0]["values"][0] = 85
        else:
            value["rows"][1][2]["paragraphs"][0]["runs"][0]["text"] = "当班人已确认，随时回退"
        metadata.text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        tree.write(source, encoding="unicode")
        if number == 2:
            source.write_text(source.read_text().replace("84 ms 对比", "85 ms 对比"))
    pages = json.loads((work / "technical/pages.json").read_text())
    pages[1]["speech"] = pages[1]["speech"].replace("八十四", "八十五").replace("二十三", "二十四")
    pages[0]["title"] = "本周先试 5% 灰度"
    pages[1]["title"] = "预发 P95：85 ms 对比 61 ms"
    (work / "edited/notes/slide_02.md").write_text(pages[1]["speech"] + "\n")
    (work / "edited/pages.json").write_text(json.dumps(pages, ensure_ascii=False))
    tool("svg_quality_checker", ["/work/edited", "--roundtrip", "--receipt", "json"])
    tool("svg_to_pptx", ["/work/edited", "--roundtrip", "--native-charts-and-tables",
                         "-o", "/work/revised-native.pptx"])
    command([document_python, skill / "scripts/speaker_notes.py", work / "revised-native.pptx",
             work / "edited/pages.json", work / "revised-native-讲稿.md"])
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    with zipfile.ZipFile(work / "revised-native.pptx") as deck:
        cover_xml = ET.fromstring(deck.read("ppt/slides/slide1.xml"))
        changed = [r for r in cover_xml.findall(".//a:r", ns)
                   if r.findtext("a:t", namespaces=ns) == "本周先试"]
        if len(changed) != 1 or changed[0].find("a:rPr/a:ea", ns).get("typeface") != "Source Han Serif SC":
            raise ValueError("edited serif text did not retain the original SC font")
        if "当班人已确认" not in deck.read("ppt/slides/slide4.xml").decode():
            raise ValueError("edited native table cell missing")
        chart = next(n for n in deck.namelist() if n.startswith("ppt/charts/chart") and n.endswith(".xml"))
        chart_values = ET.fromstring(deck.read(chart)).findall(
            ".//{http://schemas.openxmlformats.org/drawingml/2006/chart}v")
        if "85" not in {v.text for v in chart_values}:
            raise ValueError("edited native chart value missing")
        workbook = next(n for n in deck.namelist() if n.startswith("ppt/embeddings/") and n.endswith(".xlsx"))
        with zipfile.ZipFile(io.BytesIO(deck.read(workbook))) as book:
            values = ET.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(
                ".//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
            if "85" not in {v.text for v in values}:
                raise ValueError("edited chart workbook value missing")
    render = work / "revised-native-render"
    render.mkdir()
    tool("render", ["--headless", "--convert-to", "pdf", "--outdir", "/work/revised-native-render",
                    "/work/revised-native.pptx"])
    command(["pdftoppm", "-scale-to", "1280", "-png", render / "revised-native.pdf", render / "page"])
    return {"status": "passed", "runtime": {k: status[k] for k in (
                "bundle_id", "engine_version", "python_abi")},
            "decks": results, "local_edit": "selected title changed; masters, layouts, themes, "
            "charts, workbooks, notes and unselected pages unchanged; rendered; input unchanged",
            "native_edit": "SC serif retained; chart and workbook, table and notes edits survived export and render"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--skill", type=Path, required=True)
    parser.add_argument("--document-python", type=Path, required=True)
    args = parser.parse_args()
    # Resolving the executable symlink would discard the managed venv's pyvenv.cfg.
    print(json.dumps(run(args.workspace.resolve(), args.skill.resolve(), args.document_python.absolute()),
                     ensure_ascii=False, indent=2))
