"""Offline provenance and isolated LibreOffice behavior for the four imports."""
import ast
import hashlib
import importlib.util
import io
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
NAMES = ("docx", "pdf", "pptx", "xlsx")


class DocumentSkillsTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("defusedxml"), "requires managed document Python")
    def test_clean_presentation_by_relationship_namespace_before_deleting(self):
        source = ROOT / "skills/pptx/scripts/clean.py"
        with patch.object(sys, "path", [str(source.parent), *sys.path]):
            methods = runpy.run_path(str(source))
        clean = methods["clean_unused_files"]
        for listed, removed in [
            (("cover",), {"ppt/slides/slide2.xml"}),
            (("cover", "missing"), set()),
            ((), {"ppt/slides/slide1.xml", "ppt/slides/slide2.xml"}),
        ]:
            with self.subTest(listed=listed), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                slides = root / "ppt/slides"
                slides.mkdir(parents=True)
                (root / "ppt/_rels").mkdir()
                for number in (1, 2):
                    (slides / f"slide{number}.xml").write_text("original slide")
                slide_ids = "".join(f"<x:sldId ref:id='{rid}'/>" for rid in listed)
                (root / "ppt/presentation.xml").write_text(
                    '<x:presentation xmlns:x="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:ref="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    f"<x:sldIdLst>{slide_ids}</x:sldIdLst></x:presentation>"
                )
                rel_path = root / "ppt/_rels/presentation.xml.rels"
                rels = "".join(
                    f'<p:Relationship Id="{rid}" Target="slides/slide{n}.xml" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"/>'
                    for rid, n in (("cover", 1), ("tail", 2))
                )
                rel_path.write_text(
                    '<p:Relationships xmlns:p="http://schemas.openxmlformats.org/package/2006/relationships">'
                    f"{rels}</p:Relationships>"
                )
                if "missing" in listed:
                    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
                    with self.assertRaisesRegex(ValueError, "unresolved slide.*missing"):
                        clean(root)
                    self.assertEqual(before, {p: p.read_bytes() for p in before})
                else:
                    self.assertEqual(set(clean(root)), removed)
                    self.assertEqual(
                        {p.relative_to(root).as_posix() for p in slides.iterdir()},
                        {"ppt/slides/slide1.xml", "ppt/slides/slide2.xml"} - removed,
                    )

    @unittest.skipUnless(importlib.util.find_spec("defusedxml"), "requires managed document Python")
    def test_accept_changes_never_publishes_on_timeout_or_remaining_revisions(self):
        source = ROOT / "skills/docx/scripts/accept_changes.py"
        with patch.object(sys, "path", [str(source.parent), *sys.path]):
            accept = runpy.run_path(str(source))["accept_changes"]
        document = (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:del><w:r><w:delText>Removed</w:delText></w:r></w:del>"
            "</w:p></w:body></w:document>"
        )
        for failure in (None, subprocess.TimeoutExpired("bwrap", 30), FileNotFoundError("bwrap")):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                input_doc, output = root / "input.docx", root / "output.docx"
                with ZipFile(input_doc, "w") as bundle:
                    bundle.writestr("word/document.xml", document)
                original = input_doc.read_bytes()
                output.write_bytes(b"previous output")
                with patch.object(subprocess, "run", side_effect=failure,
                                  return_value=subprocess.CompletedProcess([], 0)):
                    _, message = accept(str(input_doc), str(output))
                self.assertTrue(message.startswith("Error:"), message)
                self.assertEqual(input_doc.read_bytes(), original)
                self.assertEqual(output.read_bytes(), b"previous output")
                self.assertEqual(set(root.iterdir()), {input_doc, output})

    def test_conversion_requires_this_invocations_output_and_preserves_first_failure(self):
        tree = ast.parse((ROOT / "tests/smoke_document_reading.py").read_text())
        functions = ast.Module(body=[node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in {"command", "run", "convert"}], type_ignores=[])
        namespace = {"ROOT": ROOT, "sys": sys, "subprocess": subprocess}
        exec(compile(functions, "smoke_document_reading", "exec"), namespace)
        for skill, extension in (("docx", "docx"), ("pptx", "pptx")):
            for mode in ("valid", "missing-input", "stale-output", "missing-output", "native-failure"):
                with self.subTest(skill=skill, mode=mode), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    source = root / ("sample." + extension)
                    if mode != "missing-input":
                        source.write_bytes(b"synthetic input")
                    output = root / "converted"
                    result = output / "sample.pdf"
                    if mode == "stale-output":
                        output.mkdir()
                        result.write_bytes(b"old output")
                    def convert(command, **_kwargs):
                        self.assertIn(str(ROOT / "skills" / skill / "scripts/office/soffice.py"), command)
                        if mode == "valid":
                            result.write_bytes(b"new output")
                        return subprocess.CompletedProcess(command, 7 if mode == "native-failure" else 0,
                                                           "", "first conversion failure")
                    with patch.object(subprocess, "run", side_effect=convert) as run:
                        if mode == "valid":
                            self.assertEqual(namespace["convert"](source, "pdf", output, skill), result)
                            self.assertEqual(result.read_bytes(), b"new output")
                        else:
                            with self.assertRaises((FileNotFoundError, RuntimeError, AssertionError)):
                                namespace["convert"](source, "pdf", output, skill)
                        if mode in {"missing-input", "stale-output"}:
                            run.assert_not_called()
                    if mode == "stale-output":
                        self.assertEqual(result.read_bytes(), b"old output")

    def test_checked_ocr_example_rejects_missing_input_language_and_empty_text(self):
        source = (ROOT / "skills/pdf/SKILL.md").read_text().split(
            "### Extract Text from Scanned PDFs\n```python\n", 1)[1].split("\n```", 1)[0]
        for mode in ("valid", "partial", "missing", "language", "no-pages", "empty", "timeout"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                pdf = Path(directory) / "scan.pdf"
                if mode != "missing":
                    pdf.write_bytes(b"%PDF synthetic OCR input")
                before = pdf.read_bytes() if pdf.exists() else None
                images = [] if mode == "no-pages" else [object(), object()]
                render = Mock(return_value=images)
                ocr = Mock(side_effect=TimeoutError("synthetic OCR timeout") if mode == "timeout"
                           else ["", "中文 OCR"] if mode == "partial"
                           else [" ", "\n"] if mode == "empty" else ["中文 OCR", "English"])
                language = Mock(return_value=["eng"] if mode == "language" else ["chi_sim", "eng"])
                modules = {"pytesseract": SimpleNamespace(get_languages=language, image_to_string=ocr),
                           "pdf2image": SimpleNamespace(convert_from_path=render)}
                code = compile(source.replace("/absolute/scanned.pdf", str(pdf)), "pdf-SKILL-example", "exec")
                output = io.StringIO()
                with patch.dict(sys.modules, modules), redirect_stdout(output):
                    if mode in {"valid", "partial"}:
                        exec(code, {})
                        self.assertIn("Page 2", output.getvalue())
                    else:
                        with self.assertRaises((FileNotFoundError, RuntimeError, TimeoutError)):
                            exec(code, {})
                        self.assertEqual(output.getvalue(), "")
                if mode == "missing":
                    language.assert_not_called()
                elif mode == "language":
                    render.assert_not_called()
                else:
                    self.assertEqual(render.call_args.kwargs["first_page"], 1)
                    self.assertEqual(render.call_args.kwargs["last_page"], 3)
                    self.assertEqual(render.call_args.kwargs["timeout"], 120)
                    self.assertFalse(Path(render.call_args.kwargs["output_folder"]).exists())
                    if images:
                        self.assertEqual(ocr.call_args.kwargs, {"lang": "chi_sim+eng", "timeout": 60})
                if before is not None:
                    self.assertEqual(pdf.read_bytes(), before)

    def test_complete_upstream_files_and_unchanged_bytes(self):
        for name in NAMES:
            with self.subTest(skill=name):
                root = ROOT / "skills" / name
                source = dict(line.split("  ", 1)[::-1] for line in
                              (root / "upstream-files.sha256").read_text().splitlines())
                adapted = {"SKILL.md"}
                added = {"UPSTREAM.md", "upstream-files.sha256"}
                if name != "pdf":
                    adapted.add("scripts/office/soffice.py")
                else:
                    adapted.update({
                        "reference.md", "forms.md", "scripts/convert_pdf_to_images.py",
                        "scripts/check_bounding_boxes.py", "scripts/fill_fillable_fields.py",
                        "scripts/fill_pdf_form_with_annotations.py",
                    })
                if name == "docx":
                    adapted.add("scripts/accept_changes.py")
                if name == "pptx":
                    adapted.update({"scripts/clean.py", "scripts/office/helpers/__init__.py"})
                    added.add("scripts/slide_text.py")
                if name == "xlsx":
                    adapted.add("scripts/recalc.py")
                if name in {"pdf", "pptx"}:
                    added.add("THIRD_PARTY_NOTICES.md")
                actual = {str(p.relative_to(root)) for p in root.rglob("*")
                          if p.is_file() and "__pycache__" not in p.parts}
                self.assertEqual(actual, set(source) | added)
                for path, digest in source.items():
                    if path not in adapted:
                        self.assertEqual(hashlib.sha256((root / path).read_bytes()).hexdigest(), digest, path)
                self.assertEqual(hashlib.sha256((root / "LICENSE.txt").read_bytes()).hexdigest(),
                                 "58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd")

    def test_soffice_profile_lifetime_and_failure_are_preserved(self):
        for name in ("docx", "pptx", "xlsx"):
            spec = importlib.util.spec_from_file_location(
                "document_soffice_" + name, ROOT / "skills" / name / "scripts/office/soffice.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            profiles = []

            def run(command, **kwargs):
                self.assertEqual(command[0], "bwrap")
                self.assertIn("--unshare-net", command)
                self.assertIn("--clearenv", command)
                profile = Path(command[command.index("--bind") + 1], "profile")
                profiles.append(profile)
                self.assertIn("MacroSecurityLevel", (profile / "user/registrymodifications.xcu").read_text())
                self.assertNotIn("LD_PRELOAD", command)
                self.assertNotIn(str(root / "input.docx"), command)
                return subprocess.CompletedProcess(command, 7)

            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "input.docx"
                source.write_bytes(b"synthetic")
                with patch.object(module.subprocess, "run", side_effect=run):
                    self.assertEqual(module.run_soffice(
                        ["--headless", "--convert-to", "pdf", "--outdir", str(root), str(source)]
                    ).returncode, 7)
                self.assertFalse((root / "input.pdf").exists())
            self.assertFalse(profiles[0].exists())


if __name__ == "__main__":
    unittest.main()
