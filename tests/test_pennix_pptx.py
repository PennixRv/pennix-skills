"""The migrated reader, paired backend boundary and single-source speaker notes."""
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/pennix-pptx"


def methods(name):
    with patch.object(sys, "path", [str(SKILL / "scripts"), *sys.path]):
        return runpy.run_path(str(SKILL / "scripts" / name))


class PresentationTests(unittest.TestCase):
    def test_retained_anthropic_files_and_exact_license(self):
        source = dict(line.split("  ", 1)[::-1] for line in
                      (SKILL / "upstream-files.sha256").read_text().splitlines())
        removed = {"scripts/add_slide.py", "scripts/clean.py"}
        adapted = {"SKILL.md", "scripts/thumbnail.py", "scripts/office/soffice.py",
                   "scripts/office/helpers/__init__.py"}
        added = {
            "UPSTREAM.md", "THIRD_PARTY_NOTICES.md", "upstream-files.sha256",
            "scripts/slide_text.py", "scripts/backend.py", "scripts/speaker_notes.py",
            "backend.json", "sources.json", "references/authoring.md",
            "references/editing.md", "references/presentation.md",
        }
        actual = {str(p.relative_to(SKILL)) for p in SKILL.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts}
        self.assertEqual(actual, (set(source) - removed) | added)
        for path in set(source) - removed - adapted:
            self.assertEqual(hashlib.sha256((SKILL / path).read_bytes()).hexdigest(), source[path], path)
        self.assertEqual(hashlib.sha256((SKILL / "LICENSE.txt").read_bytes()).hexdigest(),
                         "58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd")
        manifest = json.loads((ROOT / "collection.json").read_text())
        self.assertIn("pennix-pptx", manifest["skills"])
        self.assertNotIn("pptx", manifest["skills"])
        self.assertFalse((ROOT / "skills/pptx").exists())

    def test_backend_refuses_unpaired_or_missing_runtime_without_fallback(self):
        backend = methods("backend.py")
        expected = json.loads((SKILL / "backend.json").read_text())
        for value in (
            {"state": "missing", "detail": "not installed"},
            {**expected, "state": "ready", "bundle_id": "foreign"},
        ):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, json.dumps({"pptx_runtime": value}), "")) as run:
                with self.assertRaises(ValueError):
                    backend["runtime"]()
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0], [
                    "pennix", "status", "--component", "pennix-skills", "--json"])

    def test_backend_is_offline_and_never_mounts_the_unselected_home(self):
        backend = methods("backend.py")
        value = {"paths": {"root": "/runtime", "engine": "/runtime/engine",
                          "python": "/runtime/venv/bin/python", "fontconfig": "/runtime/fonts.conf"}}
        for tool, arguments in (
                ("svg_to_pptx", ["--quick-generate"]),
                ("svg_to_pptx", ["--roundtrip"]),
                ("svg_quality_checker", ["--quick-generate"]),
                ("svg_quality_checker", ["--roundtrip"]),
                ("text_measure", ["calibrate"])):
            command = backend["sandbox"](value, Path("/selected/work"), tool, arguments)
            self.assertIn("--unshare-net", command)
            self.assertIn("--clearenv", command)
            mounted = [command[i + 1] for i, word in enumerate(command)
                       if word in {"--ro-bind", "--ro-bind-try", "--bind"}]
            self.assertNotIn(str(Path.home()), mounted)
            self.assertNotIn("PENNIX_PPTX_AUTHORING", command)

    def test_font_patch_preserves_explicit_sc_in_new_and_existing_text(self):
        builder = runpy.run_path(str(ROOT / "scripts/build-pptx-bundle.py"))
        original = ("EA_FONTS = _WINDOWS_EA_FACES | {\n}\n"
                    "    'Source Han Serif SC': 'SimSun',\n"
                    "    'Source Han Serif CN': 'SimSun',\n")
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "official.zip"
            path = "scripts/svg_to_pptx/drawingml/utils.py"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("ppt-master/skills/ppt-master/" + path, original)
            changed = builder["engine_files"](archive)["engine/" + path].decode()
            self.assertIn("'Source Han Serif SC': 'Source Han Serif SC'", changed)
            self.assertIn("'Source Han Serif CN': 'SimSun'", changed)
            self.assertIn("'MiSans', 'MiSans L3', 'MiSans TC'", changed)
            self.assertNotIn("PENNIX_PPTX_AUTHORING", changed)
            root = Path(directory)
            specs = {"engine": {"name": archive.name, "url": "https://example.invalid/official.zip",
                                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()},
                     "wheels": [], "fonts": []}
            (root / "sources.json").write_text(json.dumps(specs))
            (root / "backend.json").write_text(json.dumps({"bundle_id": "test"}))
            with patch.dict(builder["build"].__globals__, SKILL=root), \
                    patch.object(builder["gzip"], "GzipFile", wraps=builder["gzip"].GzipFile) as compressor:
                builder["build"](root, root / "payload.tar.gz")
            self.assertEqual(compressor.call_args.kwargs["compresslevel"], 9)

    def test_zero_exit_failed_or_stale_export_report_is_not_delivery(self):
        backend = methods("backend.py")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            report = work / "deck/validation/candidate.report.json"
            report.parent.mkdir(parents=True)
            value = {"schema": "ppt-master.pptx-postflight-report.v1",
                     "status": "passed-with-warnings", "output": {"path": "/work/candidate.pptx"},
                     "checks": {"quality_gate": "passed"}, "quality": {"source_match": "passed"}}
            args = ["/work/deck", "--quick-generate", "-o", "/work/candidate.pptx"]
            report.write_text(json.dumps(value))
            backend["export_report"](work, args)
            for changed in ({**value, "status": "failed"},
                            {**value, "quality": {"source_match": "failed"}},
                            {**value, "schema": "unknown"}):
                report.write_text(json.dumps(changed))
                with self.assertRaises(ValueError):
                    backend["export_report"](work, args)

    def test_export_help_is_readable_and_roundtrip_cannot_drop_native_objects(self):
        backend = methods("backend.py")
        globals_ = backend["main"].__globals__
        with tempfile.TemporaryDirectory() as directory, patch.dict(globals_, runtime=lambda: {}):
            prefix = ["backend.py", "svg_to_pptx", "--workspace", directory, "--"]
            with patch.object(sys, "argv", [*prefix, "/work/deck", "--roundtrip", "-o", "/work/out.pptx"]):
                with self.assertRaisesRegex(ValueError, "native-charts-and-tables"):
                    backend["main"]()
            with patch.object(sys, "argv", [*prefix, "--help"]), \
                    patch.dict(globals_, sandbox=lambda *args: ["verified-tool", "--help"]), \
                    patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
                self.assertEqual(backend["main"](), 0)

    @unittest.skipUnless(importlib.util.find_spec("defusedxml"), "requires managed document Python")
    def test_notes_reject_same_count_but_swapped_parts_or_speech(self):
        notes = methods("speaker_notes.py")
        pages = [
            {"part": f"ppt/slides/slide{n}.xml", "title": f"页面{n}", "seconds": 30,
             "sources": ["bench.csv"], "speech": f"第{n}页口播"} for n in (2, 1)]
        slides = [{"part": p["part"], "notes": [p["speech"]]} for p in pages]
        with patch.dict(notes["script"].__globals__, read_slide_text=lambda _: slides):
            text = notes["script"](Path("input.pptx"), pages)
            self.assertIn("预计口播：60 秒", text)
            self.assertLess(text.index("第2页口播"), text.index("第1页口播"))
            with self.assertRaisesRegex(ValueError, "mismatch"):
                notes["script"](Path("input.pptx"), pages[::-1])
            changed = [{**p, "speech": "另一页的口播"} for p in pages]
            with self.assertRaisesRegex(ValueError, "mismatch"):
                notes["script"](Path("input.pptx"), changed)


if __name__ == "__main__":
    unittest.main()
