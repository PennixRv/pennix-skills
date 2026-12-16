#!/usr/bin/env python3
"""Regression tests for the ready-only paired prompt renderer."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SKILL = Path(__file__).resolve().parents[1]
HANDOFF = SKILL / "scripts/handoff.py"
RENDER = SKILL / "scripts/render_handoff_prompt.py"
sys.path.insert(0, str(SKILL / "scripts"))
import render_handoff_prompt as renderer


class RenderHandoffPromptTests(unittest.TestCase):
    def test_native_full_history_passes_have_bounded_large_package_timeouts(self):
        for helper in (renderer._run_validate, renderer._run_lifecycle_status):
            with patch.object(renderer.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, '{"status":"ready"}', "")) as run:
                helper(Path("/synthetic"), "synthetic.json")
                self.assertEqual(run.call_args.kwargs["timeout"], 60)
            with patch.object(renderer.subprocess, "run", side_effect=subprocess.TimeoutExpired([], 60)):
                with self.assertRaises(renderer.PromptError):
                    helper(Path("/synthetic"), "synthetic.json")

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="pennix-handoff-prompt-")
        self.root = Path(self.temp.name).resolve()
        (self.root / ".trellis/scripts").mkdir(parents=True)
        (self.root / ".trellis/scripts/task.py").write_text("print('{\"current_task\": null, \"source\": \"none\", \"session_source\": \"session:source\"}')\n", encoding="utf-8")
        (self.root / "evidence.md").write_text("fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "fixture@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Fixture"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "fixture"], check=True)
        self.rollout = Path(self.temp.name) / "rollout.jsonl"
        self.rollout.write_text(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "确认 `handoff` 继续。"}}, ensure_ascii=False) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_cli(self, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["python3", str(script), "--project-root", str(self.root), *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)

    def write(self) -> str:
        request = Path(self.temp.name) / "request.json"
        request.write_text(json.dumps({"session_label": "renderer fixture", "facts": ["verified"], "evidence_paths": ["evidence.md"], "next_action": "continue", "blockers": [], "risks": [], "validation": [], "memory_projection": {"semantic_capsule": "preserved semantic scene", "local": ["research/worktime-memory.md"], "archive_refs": []}, "rollout": {"path": str(self.rollout)}}), encoding="utf-8")
        result = self.run_cli(HANDOFF, "write", "--request", str(request), "--explicit-user-request")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["handoff_path"]

    def test_ready_renderer_emits_short_index_for_already_published_pair(self) -> None:
        relative = self.write()
        self.make_ready(relative)
        prompt = self.root / Path(relative).with_name("session-handoff-prompt.md")
        before = prompt.read_bytes()
        rendered = self.run_cli(RENDER, "--handoff", relative)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertTrue(rendered.stdout.startswith("可直接复制到新会话的短提示词：\n\n```text\n"))
        self.assertTrue(rendered.stdout.endswith("\n```\n"))
        self.assertIn("当前会话位于", rendered.stdout)
        self.assertNotIn("新开 Codex 会话", rendered.stdout)
        self.assertIn("完整阅读", rendered.stdout)
        self.assertIn("--view core", rendered.stdout)
        self.assertIn("--view prompt", rendered.stdout)
        self.assertIn("prompt_sha256", rendered.stdout)
        self.assertIn("不得执行 pending next action", rendered.stdout)
        self.assertIn("$pennix-session-handoff", rendered.stdout)
        self.assertEqual(prompt.read_bytes(), before)
        self.assertIn("新会话必经路径", prompt.read_text(encoding="utf-8"))
        prompt_text = prompt.read_text(encoding="utf-8")
        self.assertIn("$trellis-finish-work", prompt_text)
        self.assertIn("不要从此快照关闭任务", prompt_text)
        self.assertIn("handoff read --view core", prompt_text)
        self.assertIn("next_offset", prompt_text.split("## 已核验项目快照", 1)[0])
        self.assertIn("source.rollout", prompt_text)
        self.assertIn("preserved semantic scene", prompt_text)
        self.assertIn("research/worktime-memory.md", prompt_text)
        self.assertIn("不执行 pending next action", prompt_text)
        self.assertIn("只读研究不以 task.py start 推定实施授权", prompt_text)
        self.assertIn("变更工作只有在当前阶段授权与接受门禁满足时才开始", prompt_text)
        self.assertIn("`$trellis-delivery-review-and-closeout` 核验后使用原生 `complete` 或 `cancel`", prompt_text)
        self.assertIn("`$trellis-finish-work` 仅记录进展", prompt_text)
        self.assertIn("已经运行的工作恢复其检查点", prompt_text)
        self.assertLess(prompt_text.index("认领任务归属（`claim`）"), prompt_text.index("实际分类和阶段"))
        self.assertIn("确认任务归属（`consume`）", prompt_text)
        self.assertLess(prompt_text.index("$trellis-start"), prompt_text.index("$trellis-continue"))
        self.assertIn(relative, rendered.stdout)
        repeated = self.run_cli(RENDER, "--handoff", relative)
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertEqual(repeated.stdout, rendered.stdout)

    def test_captured_package_remains_readable_after_source_moves(self) -> None:
        relative = self.write()
        self.make_ready(relative)
        self.rollout.rename(self.rollout.with_name("archived-rollout.jsonl"))
        rendered = self.run_cli(RENDER, "--handoff", relative)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertEqual(self.run_cli(HANDOFF, "validate", "--handoff", relative).returncode, 0)
        for view in ("core", "history", "prompt"):
            offset, pieces = 0, []
            while True:
                result = self.run_cli(HANDOFF, "read", "--handoff", relative,
                                      "--view", view, "--offset", str(offset), "--length", "128")
                self.assertEqual(result.returncode, 0, result.stderr)
                page = json.loads(result.stdout)
                self.assertEqual(page["offset"], offset)
                self.assertEqual(page["next_offset"], offset + len(page["text"]))
                pieces.append(page["text"])
                if page["complete"]:
                    self.assertEqual(page["next_offset"], page["total_chars"])
                    break
                self.assertGreater(page["next_offset"], offset)
                offset = page["next_offset"]
            self.assertTrue("".join(pieces))
        history = (self.root / relative).with_name("session-handoff-history.jsonl")
        history.write_bytes(history.read_bytes() + b"{}\n")
        for view in ("core", "history", "prompt"):
            result = self.run_cli(HANDOFF, "read", "--handoff", relative, "--view", view)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)

    def test_renderer_keeps_long_candidates_only_in_history(self) -> None:
        candidate = "candidate scene " * 10000
        self.rollout.write_text(
            json.dumps({
                "type": "event_msg",
                "payload": {"type": "user_message", "message": candidate},
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        relative = self.write()
        self.make_ready(relative)
        rendered = self.run_cli(RENDER, "--handoff", relative)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        core = json.loads((self.root / relative).read_text(encoding="utf-8"))
        history = (self.root / relative).with_name("session-handoff-history.jsonl").read_text()
        self.assertEqual(json.loads(history.splitlines()[0])["value"]["text"], " ".join(candidate.split()))
        self.assertNotIn("conversation", core)
        prompt = (self.root / Path(relative).with_name("session-handoff-prompt.md")).read_text(encoding="utf-8")
        self.assertIn("candidate", prompt)
        self.assertIn("数量：1", prompt)
        self.assertNotIn(candidate, prompt)

    def test_invalid_package_never_emits_prompt(self) -> None:
        relative = self.write()
        prompt = (self.root / relative).with_name("session-handoff-prompt.md")
        before = prompt.read_bytes()
        (self.root / relative).write_text("changed\n", encoding="utf-8")
        rendered = self.run_cli(RENDER, "--handoff", relative)
        self.assertNotEqual(rendered.returncode, 0)
        self.assertEqual(rendered.stdout, "")
        self.assertEqual(prompt.read_bytes(), before)
        self.assertIn("handoff 未就绪: recovery_required", rendered.stderr)

    def test_renderer_is_idempotent_after_source_becomes_ready(self) -> None:
        relative = self.write()
        prepared_prompt = self.run_cli(RENDER, "--handoff", relative)
        self.assertEqual(prepared_prompt.returncode, 2, prepared_prompt.stderr)
        self.assertEqual(prepared_prompt.stdout, "")
        self.assertIn("未就绪: absent", prepared_prompt.stderr)
        self.assertEqual(self.run_cli(HANDOFF, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        self.assertEqual(self.run_cli(HANDOFF, "seal", "--handoff", relative, "--explicit-user-request").returncode, 0)
        observation = self.root / ".trellis/.runtime/observation.json"
        observation.parent.mkdir(parents=True, exist_ok=True)
        observation.write_text(json.dumps({
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "boundary-proof"},
            "source_session": {"status": "verified", "identity": "session:source"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "incomplete", "completion_artifact": None},
            "memory": {"status": "unverified", "proof_ref": None},
        }), encoding="utf-8")
        finalized = self.run_cli(HANDOFF, "finalize", "--handoff", relative, "--observation", str(observation.relative_to(self.root)))
        self.assertEqual(finalized.returncode, 0, finalized.stderr)
        delivered_prompt = self.run_cli(RENDER, "--handoff", relative)
        self.assertEqual(delivered_prompt.returncode, 0, delivered_prompt.stderr)
        self.assertEqual(delivered_prompt.stdout, self.run_cli(RENDER, "--handoff", relative).stdout)

    def test_historical_renderer_never_creates_or_rewrites_the_pair(self) -> None:
        relative = self.write()
        core = self.root / relative
        payload = json.loads(core.read_text())
        prompt = core.with_name("session-handoff-prompt.md")
        for version in (8, 9, 10, 12):
            with self.subTest(version=version):
                payload["schema_version"] = version
                payload.pop("prompt_sha256", None)
                payload["source"].pop("session_source", None)
                core.write_text(json.dumps(payload))
                prompt.unlink(missing_ok=True)
                self.assertNotEqual(self.run_cli(RENDER, "--handoff", relative).returncode, 0)
                self.assertFalse(prompt.exists())
                prompt.write_text("original historical navigation\n")
                before = (core.read_bytes(), prompt.read_bytes())
                result = self.run_cli(RENDER, "--handoff", relative)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual((core.read_bytes(), prompt.read_bytes()), before)

    def test_renderer_refuses_a_different_existing_pair(self) -> None:
        relative = self.write()
        self.make_ready(relative)
        prompt = self.root / Path(relative).with_name("session-handoff-prompt.md")
        prompt.write_text("existing pair\n", encoding="utf-8")
        before = prompt.read_bytes()
        result = self.run_cli(RENDER, "--handoff", relative)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(prompt.read_bytes(), before)
        self.assertIn("handoff lifecycle 未就绪: recovery_required", result.stderr)

    def test_pending_lifecycle_never_emits_prompt(self) -> None:
        relative = self.write()
        prompt = (self.root / relative).with_name("session-handoff-prompt.md")
        before = prompt.read_bytes()
        prepared = self.run_cli(HANDOFF, "prepare", "--handoff", relative, "--mode", "core_only")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        rendered = self.run_cli(RENDER, "--handoff", relative)
        self.assertNotEqual(rendered.returncode, 0)
        self.assertEqual(rendered.stdout, "")
        self.assertEqual(prompt.read_bytes(), before)
        self.assertIn("handoff lifecycle 未就绪: pending", rendered.stderr)

    def make_ready(self, relative):
        for args in (("prepare", "--mode", "core_only"), ("seal", "--explicit-user-request")):
            result = self.run_cli(HANDOFF, *args, "--handoff", relative)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
