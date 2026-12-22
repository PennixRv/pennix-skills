"""Run explicitly with the managed document Python after system dependencies exist.

Creates synthetic fixtures under a new temporary directory; never reads user files.
"""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import zipfile

from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw, ImageFont
import pdfplumber
from pdf2image import convert_from_path
from pptx import Presentation
from pptx.util import Inches
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, RectangleObject, TextStringObject
import pytesseract

ROOT = Path(__file__).resolve().parents[1]


def run(args):
    result = command(args)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr}")
    return result.stdout


def command(args):
    return subprocess.run([str(x) for x in args], capture_output=True, text=True, timeout=90)


def convert(source, kind, directory, skill="docx"):
    if not source.is_file():
        raise FileNotFoundError(source)
    directory.mkdir(parents=True, exist_ok=True)
    result = directory / (source.stem + "." + kind.split(":")[0])
    if result.exists():
        raise RuntimeError(f"Conversion output already exists: {result}")
    run([sys.executable, ROOT / "skills" / skill / "scripts/office/soffice.py",
         "--headless", "--convert-to", kind, "--outdir", directory, source])
    assert result.is_file(), f"LibreOffice returned without output: {result}"
    return result


def fixtures(directory):
    word = directory / "sample.docx"
    w = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    document = f'''<w:document xmlns:w="{w}"><w:body>
<w:p><w:r><w:t>文档阅读测试 Document reading</w:t></w:r></w:p>
<w:tbl><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="8"/><w:left w:val="single" w:sz="8"/><w:bottom w:val="single" w:sz="8"/><w:right w:val="single" w:sz="8"/><w:insideH w:val="single" w:sz="8"/><w:insideV w:val="single" w:sz="8"/></w:tblBorders></w:tblPr><w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="3000"/></w:tblGrid>
<w:tr><w:tc><w:p><w:r><w:t>Item</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Count</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>Alpha</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>5</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:p><w:r><w:br w:type="page"/></w:r></w:p><w:p><w:r><w:t>第二页 Summary</w:t></w:r></w:p>
<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>'''
    with zipfile.ZipFile(word, "w") as bundle:
        bundle.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        bundle.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        bundle.writestr("word/document.xml", document)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "汇总"
    sheet.append([2, "中文数量"])
    sheet.append([3])
    sheet["A3"] = "=SUM(A1:A2)"
    sheet["A4"] = "=A3*2"
    workbook.create_sheet("说明")["A1"] = "公式与缓存分别读取"
    excel = directory / "sample.xlsx"
    workbook.save(excel)
    with zipfile.ZipFile(excel) as bundle:
        entries = {name: bundle.read(name) for name in bundle.namelist()}
    entries["xl/worksheets/sheet1.xml"] = entries["xl/worksheets/sheet1.xml"].replace(
        b"<f>SUM(A1:A2)</f><v></v>", b"<f>SUM(A1:A2)</f><v>5</v>")
    with zipfile.ZipFile(excel, "w") as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    presentation = Presentation()
    for number, title in enumerate(("第一项 Overview", "第二项 Results"), 1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1)).text = title
        slide.notes_slide.notes_text_frame.text = f"讲者备注 Note {number}"
    powerpoint = directory / "sample.pptx"
    presentation.save(powerpoint)
    return word, excel, powerpoint


def verify_write_boundaries(directory, word, excel, pdf):
    revised, accepted = directory / "revised.docx", directory / "accepted.docx"
    with zipfile.ZipFile(word) as source, zipfile.ZipFile(revised, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "word/document.xml":
                revision = (
                    b'<w:p><w:del w:id="1" w:author="Fixture"><w:r>'
                    b'<w:delText>PRIVATE_DELETED</w:delText></w:r></w:del>'
                    b'<w:ins w:id="2" w:author="Fixture"><w:r>'
                    b'<w:t>PUBLIC_INSERTED</w:t></w:r></w:ins></w:p>'
                )
                data = data.replace(b"<w:sectPr>", revision + b"<w:sectPr>", 1)
            target.writestr(name, data)
    before = revised.read_bytes()
    run([sys.executable, ROOT / "skills/docx/scripts/accept_changes.py", revised, accepted])
    with zipfile.ZipFile(accepted) as output:
        document = output.read("word/document.xml")
    assert b"PUBLIC_INSERTED" in document and b"PRIVATE_DELETED" not in document
    assert revised.read_bytes() == before

    # Exercise the same network namespace boundary the document commands use.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        sys.path.insert(0, str(ROOT / "skills/docx/scripts"))
        from office.soffice import isolated_office
        with tempfile.TemporaryDirectory(dir=directory) as sandbox:
            check = isolated_office(Path(sandbox), [
                "/usr/bin/python3", "-I", "-c",
                "import socket, sys\n"
                "try: socket.create_connection(('127.0.0.1', int(sys.argv[1])), timeout=1)\n"
                "except OSError: sys.exit(0)\n"
                "sys.exit(1)\n", str(port),
            ], capture_output=True, text=True, timeout=5)
        assert check.returncode == 0, check.stderr

    recalculated = directory / "recalculated.xlsx"
    workbook = load_workbook(excel)
    workbook["汇总"]["A5"] = "=1/0"
    workbook["汇总"]["A6"] = "ordinary #N/A text"
    workbook.save(recalculated)
    workbook.close()
    with zipfile.ZipFile(recalculated, "a") as bundle:
        bundle.writestr("customXml/local-fixture.xml", "<fixture/>")
    report = json.loads(run([sys.executable, ROOT / "skills/xlsx/scripts/recalc.py", recalculated]))
    assert (report["status"], report["total_errors"], report["total_formulas"]) == ("errors_found", 1, 3), report
    formulas = load_workbook(recalculated, data_only=False, read_only=True)
    values = load_workbook(recalculated, data_only=True, read_only=True)
    assert formulas["汇总"]["A4"].value == "=A3*2"
    assert values["汇总"]["A4"].value == 10 and values["汇总"]["A6"].value == "ordinary #N/A text"
    formulas.close()
    values.close()
    with zipfile.ZipFile(recalculated) as bundle:
        assert bundle.read("customXml/local-fixture.xml") == b"<fixture/>"

    form = directory / "form.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    field = DictionaryObject({
        NameObject("/Subtype"): NameObject("/Widget"), NameObject("/FT"): NameObject("/Tx"),
        NameObject("/T"): TextStringObject("Example"), NameObject("/Rect"): RectangleObject([20, 20, 200, 50]),
    })
    annotation = writer.add_annotation(0, field).indirect_reference
    writer.root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/Fields"): ArrayObject([annotation])})
    writer.write(form)
    scripts = ROOT / "skills/pdf/scripts"
    assert "has fillable" in run([sys.executable, scripts / "check_fillable_fields.py", form])
    assert "does not have fillable" in run([sys.executable, scripts / "check_fillable_fields.py", pdf])
    fields, filled = directory / "fields.json", directory / "filled.pdf"
    fields.write_text(json.dumps([{"field_id": "Example", "page": 1, "value": "Test"}]))
    fill = [sys.executable, scripts / "fill_fillable_fields.py", form, fields, filled]
    run(fill)
    assert PdfReader(filled).get_fields()["Example"].value == "Test"
    filled_before = filled.read_bytes()
    assert command(fill).returncode == 1 and filled.read_bytes() == filled_before
    stale = directory / "form-page" / "page_2.png"
    before = stale.read_bytes()
    result = command([sys.executable, scripts / "convert_pdf_to_images.py", pdf, stale.parent])
    assert result.returncode == 1 and "already exists" in result.stderr and stale.read_bytes() == before
    boxes = directory / "boxes.json"
    boxes.write_text(json.dumps({"form_fields": [{"page_number": 1, "description": "example",
                                                 "label_bounding_box": [0, 0, 30, 20],
                                                 "entry_bounding_box": [10, 10, 40, 30]}]}))
    result = command([sys.executable, scripts / "check_bounding_boxes.py", boxes])
    assert result.returncode == 1 and "intersection" in result.stdout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    directory = Path(args.output_dir).absolute()
    if Path(tempfile.gettempdir()) not in directory.parents or directory.exists() or directory.is_symlink():
        parser.error("output must be a new directory below the system temporary directory")
    directory.mkdir(parents=True, mode=0o700)
    originals = fixtures(directory)
    before = {p: p.read_bytes() for p in originals}
    word, excel, powerpoint = originals
    text = run(["pandoc", "-t", "markdown", word])
    assert "文档阅读测试" in text and "Alpha" in text and "5" in text
    formulas = load_workbook(excel, read_only=True, data_only=False, keep_links=False)
    values = load_workbook(excel, read_only=True, data_only=True, keep_links=False)
    assert formulas.sheetnames == ["汇总", "说明"]
    assert formulas["汇总"]["A3"].value == "=SUM(A1:A2)" and values["汇总"]["A3"].value == 5
    assert formulas["汇总"]["A4"].value == "=A3*2" and values["汇总"]["A4"].value is None
    formulas.close(); values.close()
    for source, expected in ((excel, "中文数量"), (powerpoint, "Note 2")):
        extracted = run([str(Path(sys.executable).parent / "markitdown"), source])
        assert expected in extracted, extracted
        if source == powerpoint:
            assert extracted.index("Overview") < extracted.index("Results")
    pdf = convert(word, "pdf", directory / "render")
    reader = PdfReader(pdf)
    assert len(reader.pages) == 2
    assert "Alpha" in reader.pages[0].extract_text() and "Summary" in reader.pages[1].extract_text()
    with pdfplumber.open(pdf) as document:
        tables = document.pages[0].extract_tables()
        assert any("Alpha" in str(table) and "5" in str(table) for table in tables), tables
    pages = convert_from_path(pdf, dpi=80)
    assert len(pages) == 2 and min(pages[0].size) > 500
    slide_pdf = convert(powerpoint, "pdf", directory / "slides", "pennix-pptx")
    assert len(convert_from_path(slide_pdf, dpi=60)) == 2
    template = directory / "sample.potx"
    with zipfile.ZipFile(powerpoint) as source, zipfile.ZipFile(template, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "[Content_Types].xml":
                data = data.replace(b"presentationml.presentation.main+xml",
                                    b"presentationml.template.main+xml")
            target.writestr(name, data)
    for deck in (powerpoint, template):
        data = json.loads(run([sys.executable, ROOT / "skills/pennix-pptx/scripts/slide_text.py", deck]))
        assert any("Overview" in row for row in data[0]["text"])
        assert any("Note 2" in row for row in data[1]["notes"])
    pages_dir = directory / "form-page"
    run([sys.executable, ROOT / "skills/pdf/scripts/convert_pdf_to_images.py",
         pdf, pages_dir, "--first-page", "2", "--last-page", "2"])
    assert [p.name for p in pages_dir.iterdir()] == ["page_2.png"]
    family, font, index = run([
        "fc-match", "-f", "%{family[0]}\t%{file}\t%{index}", "Noto Sans CJK SC",
    ]).split("\t")
    assert family == "Noto Sans CJK SC", f"expected the SC face, got {family}"
    image = Image.new("RGB", (1800, 500), "white")
    fixture_text = "文档阅读 OCR 123"
    ImageDraw.Draw(image).text((80, 120), fixture_text, fill="black", font=ImageFont.truetype(font, 88, index=int(index)))
    scan = directory / "scan.pdf"
    image.save(scan, "PDF", resolution=180)
    assert not (PdfReader(scan).pages[0].extract_text() or "").strip()
    ocr = pytesseract.image_to_string(convert_from_path(scan, dpi=180)[0], lang="chi_sim+eng", timeout=60)
    ocr_text = "".join(ocr.split())
    assert ocr_text == "".join(fixture_text.split()), ocr
    for source, legacy, modern, skill in ((word, "doc:MS Word 97", "docx", "docx"),
                                           (powerpoint, "ppt:MS PowerPoint 97", "pptx", "pennix-pptx"),
                                           (excel, "xls:MS Excel 97", "xlsx", "xlsx")):
        old = convert(source, legacy, directory / ("legacy-" + modern), skill)
        new = convert(old, modern, directory / ("converted-" + modern), skill)
        if modern == "docx":
            assert "Alpha" in run(["pandoc", "-t", "markdown", new])
        elif modern == "pptx":
            assert "Overview" in run([str(Path(sys.executable).parent / "markitdown"), new])
        else:
            converted = load_workbook(new, read_only=True)
            assert converted["汇总"]["A1"].value == 2
            converted.close()
    invalid = directory / "invalid.pdf"
    invalid.write_bytes(b"not a PDF")
    try:
        PdfReader(invalid)
    except Exception:
        pass
    else:
        raise AssertionError("invalid PDF unexpectedly parsed")
    verify_write_boundaries(directory, word, excel, pdf)
    assert all(p.read_bytes() == contents for p, contents in before.items())
    print(json.dumps({"status": "passed", "fixtures": str(directory), "originals_unchanged": True, "ocr_text": ocr.strip(),
                      "checks": ["docx-chinese-table", "docx-accept-changes", "office-network-isolation",
                                 "xlsx-formulas-cache-missing", "xlsx-recalc-caches", "pptx-order-notes",
                                 "pdf-pages-table", "pdf-form-detection-failures", "chinese-ocr",
                                 "office-render", "doc-ppt-xls-conversion", "invalid-pdf"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
