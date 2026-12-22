#!/usr/bin/env python3
"""Exercise the real installed backend; run inside a registered scratch workspace."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import zipfile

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
            if not any(b"<a:tbl" in deck.read(n) for n in names if n.startswith("ppt/slides/slide")):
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
    tool("svg_to_pptx", ["/work/edited", "--roundtrip", "-o", "/work/revised.pptx"])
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
    return {"status": "passed", "runtime": {k: status[k] for k in (
                "bundle_id", "engine_version", "python_abi")},
            "decks": results, "local_edit": "selected title changed; masters, layouts, themes, "
            "charts, workbooks, notes and unselected pages unchanged; rendered; input unchanged"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--skill", type=Path, required=True)
    parser.add_argument("--document-python", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.workspace.resolve(), args.skill.resolve(), args.document_python.resolve()),
                     ensure_ascii=False, indent=2))
