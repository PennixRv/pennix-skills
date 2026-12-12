#!/usr/bin/env python3
"""Regression tests for the Pennix session-handoff helper."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock


SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts/handoff.py"
SPEC = importlib.util.spec_from_file_location("handoff", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
handoff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(handoff)


class HandoffTests(unittest.TestCase):
    def make_root(self, task_dir: str | None = None) -> Path:
        root = Path(tempfile.mkdtemp(prefix="pennix-session-handoff-"))
        (root / ".trellis/scripts").mkdir(parents=True)
        selected = "None" if task_dir is None else repr({"id": "fixture-task", "dir": task_dir, "status": "in_progress"})
        (root / ".trellis/scripts/task.py").write_text(
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            "task = " + selected + "\n"
            "session = os.environ.get('FIXTURE_TARGET', 'source')\n"
            "source = 'none' if task is None else 'session:' + session\n"
            "if args and args[0] == 'continuity':\n"
            "    if args[1] == 'capture':\n"
            "        raise SystemExit(97)\n"
            "    status = os.environ.get('FIXTURE_CR_STATUS', 'ready')\n"
            "    if status == 'unavailable':\n"
            "        print('continuity command unavailable')\n"
            "        raise SystemExit(2)\n"
            "    if status == 'withheld':\n"
            "        print(json.dumps({'status': 'withheld', 'code': 'TASK_CONTINUITY_WITHHELD', 'reason': 'fixture withholding'}))\n"
            "        raise SystemExit(1)\n"
            "    current = {'task': {'id': 'fixture-task', 'path': " + repr(task_dir) + ", 'status': 'in_progress'}, 'phase': {'current_phase_id': None, 'task_route_revision': None, 'input_revision': None, 'phases': []}, 'evidence_digest': '" + "0" * 64 + "', 'git': {'head': '" + "1" * 40 + "', 'branch': 'main', 'clean': True, 'status_digest': '" + "2" * 64 + "'}}\n"
            "    value = {'status': status, 'source_digest': '" + "c" * 64 + "', 'captured_source_digest': '" + "d" * 64 + "', 'current': current}\n"
            "    print(json.dumps(value))\n"
            "elif args and args[0] == 'transfer':\n"
            "    op = args[1]\n"
            "    states = {'status': ('ready', 3), 'quiesce': ('quiescing', 1), 'seal': ('sealed', 2), 'retire': ('ready', 3), 'claim': ('claimed', 4), 'consume': ('consumed', 5), 'release': ('released', 1)}\n"
            "    status, generation = states[op]\n"
            "    print(json.dumps({'status': status, 'generation': generation, 'continuity_digest': '" + "c" * 64 + "'}))\n"
            "else:\n"
            "    print(json.dumps({'current_task': task, 'source': source, 'session_source': 'session:' + session}))\n",
            encoding="utf-8",
        )
        return root

    def make_git_root(self, *, with_task: bool = False) -> Path:
        root = self.make_root(".trellis/tasks/demo" if with_task else None)
        (root / "evidence.md").write_text("verified fixture\n", encoding="utf-8")
        if with_task:
            task_dir = root / ".trellis/tasks/demo"
            task_dir.mkdir(parents=True)
            (task_dir / "prd.md").write_text("continue fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "fixture@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Fixture"], check=True)
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "fixture"], check=True)
        return root

    def make_rollout(self) -> Path:
        handle = tempfile.NamedTemporaryFile("wb", suffix=".jsonl", delete=False)
        path = Path(handle.name)
        records = [
            {"type": "event_msg", "timestamp": "2026-09-04T01:00:00Z", "payload": {"type": "user_message", "message": "审查 `pennix-session-handoff`，不要复制 rollout。"}},
            {"type": "response_item", "timestamp": "2026-09-04T01:00:01Z", "payload": {"type": "reasoning", "encrypted_content": "must not enter handoff"}},
            {"type": "compacted", "timestamp": "2026-09-04T01:00:01Z", "payload": {"type": "compacted", "replacement_history": ["must not be expanded"]}},
            {"type": "event_msg", "timestamp": "2026-09-04T01:00:02Z", "payload": {"type": "agent_message", "message": "已完成本地核验，下一步运行测试。"}},
            {"type": "response_item", "timestamp": "2026-09-04T01:00:03Z", "payload": {"type": "function_call", "name": "shell", "call_id": "call-1", "arguments": "hidden"}},
            {"type": "response_item", "timestamp": "2026-09-04T01:00:04Z", "payload": {"type": "function_call_output", "call_id": "call-1", "output": "passed"}},
            {"type": "event_msg", "timestamp": "2026-09-04T01:00:05Z", "payload": {"type": "user_message", "message": "`pennix-session-handoff` 已确认，继续提交。"}},
            {"type": "event_msg", "timestamp": "2026-09-04T01:00:06Z", "payload": {"type": "user_message", "message": "token th-abcdefghijklmnopqrstuvwx 不应出现在交接中。"}},
        ]
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n")
            if record is records[1]:
                handle.write(b"\0" * 16 + b"\n")
        handle.close()
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def run_cli(self, root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["python3", str(SCRIPT), "--project-root", str(root), *arguments], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)

    def prompt_sha256(self, root: Path, relative: str) -> str:
        result = self.run_cli(root, "read", "--handoff", relative, "--view", "prompt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)["prompt_sha256"]

    def make_request(self, root: Path, rollout: Path | None = None, capsule: str = "verified fixture decisions and risks") -> Path:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        request = Path(handle.name)
        json.dump({
            "session_label": "fixture handoff", "facts": ["fixture task and Git state were checked"],
            "evidence_paths": ["evidence.md"], "next_action": "continue the fixture task", "blockers": [], "risks": [],
            "validation": [{"command": "fixture check", "result": "passed"}],
            "rollout": {"path": str(rollout or self.make_rollout()), "session_id": "fixture-session"},
            "memory_projection": {"semantic_capsule": capsule, "local": [], "archive_refs": []},
        }, handle, ensure_ascii=False)
        handle.write("\n")
        handle.close()
        self.addCleanup(request.unlink, missing_ok=True)
        return request

    @staticmethod
    def handoff_path_from(stdout: str) -> str:
        return json.loads(stdout)["handoff_path"]

    @staticmethod
    def history_records(core: Path) -> list:
        return [json.loads(line) for line in core.with_name(handoff.HISTORY_NAME).read_text().splitlines()]

    @staticmethod
    def rewrite_history(core: Path, payload: dict, records: list) -> None:
        text = "".join(handoff._history_record(record["type"], record["value"]) for record in records)
        data = text.encode("utf-8")
        core.with_name(handoff.HISTORY_NAME).write_bytes(data)
        payload["history"].update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), characters=len(text), records=len(records))
        core.write_text(json.dumps(payload))

    def test_task_symlink_is_rejected_before_resolve(self) -> None:
        root = self.make_root(".trellis/tasks/link")
        try:
            real = root / ".trellis/tasks/real"
            real.mkdir(parents=True)
            (real / "prd.md").write_text("fixture\n", encoding="utf-8")
            (root / ".trellis/tasks/link").symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(handoff.ContractError, "symbolic path"):
                handoff._task_snapshot(root)
        finally:
            shutil.rmtree(root)

    def test_cli_requires_explicit_request_before_writing(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        request = self.make_request(root)
        result = self.run_cli(root, "write", "--request", str(request))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('"status": "recovery_required"', result.stdout)
        self.assertFalse((root / handoff.HANDOFFS).exists())

    def test_cli_write_validate_and_rollout_candidates(self) -> None:
        root = self.make_git_root(with_task=True)
        self.addCleanup(shutil.rmtree, root)
        rollout = self.make_rollout()
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, rollout)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        destination = root / relative
        self.assertRegex(relative, r"^\.trellis/session-handoffs/\d{8}T\d{12}Z/session-handoff\.json$")
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(destination.parent.stat().st_mode), 0o700)
        payload = json.loads(destination.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 13)
        self.assertEqual(set(payload["source"]["rollout"]), {"path", "session_id", "capture_end", "record_count", "parser_version"})
        records = self.history_records(destination)
        timeline = [record["value"] for record in records if record["type"] == "timeline"]
        candidates = [record["value"] for record in records if record["type"] == "candidate"]
        self.assertTrue(all("summary" not in item and "source" not in item for item in timeline))
        self.assertNotIn("integrity", payload)
        self.assertEqual(payload["handoff_id"], Path(relative).parts[-2])
        self.assertTrue(any(item["kind"] == "user" for item in candidates))
        self.assertEqual([item["state"] for item in timeline], ["corrected", "accepted"])
        self.assertEqual(timeline[1]["supersedes_event_index"], 1)
        self.assertEqual(next(r["value"]["kind"] for r in records if r["type"] == "omission"), "nul_padding_record")
        self.assertEqual(payload["history"]["counts"]["compacted_span"], 1)
        self.assertNotIn("must not enter handoff", json.dumps(records, ensure_ascii=False))
        self.assertNotIn("th-abcdefghijklmnopqrstuvwx", json.dumps(records, ensure_ascii=False))
        validated = self.run_cli(root, "validate", "--handoff", relative)
        self.assertEqual(validated.returncode, 0, validated.stderr)
        self.assertEqual(json.loads(validated.stdout)["status"], "ready")

    def test_observation_preserves_distinct_proof_references(self) -> None:
        normalized = handoff.validate_observation({
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "boundary-proof"},
            "source_session": {"status": "verified", "identity": "source-session"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "completed", "completion_artifact": "task-proof"},
            "memory": {"status": "verified", "proof_ref": "memory-proof"},
        })
        self.assertEqual(normalized["boundary"]["proof_ref"], "boundary-proof")
        self.assertEqual(normalized["capsule"]["proof_ref"], "capsule-proof")
        self.assertEqual(normalized["memory"]["proof_ref"], "memory-proof")

    def test_consumed_conversation_fields_are_validated(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        core = root / relative
        original = json.loads(core.read_text())
        for history in ([], {}, {**original["history"], "path": "../outside.jsonl"}):
            with self.subTest(history=type(history).__name__):
                payload = copy.deepcopy(original)
                payload["history"] = history
                core.write_text(json.dumps(payload))
                result = self.run_cli(root, "validate", "--handoff", relative)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stdout)["status"], "recovery_required")
                self.assertNotIn("Traceback", result.stderr)

    def test_invalid_consumed_shapes_fail_at_every_entry(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        core = root / relative
        original = json.loads(core.read_text())
        mutations = [
            (("history", "counts"), {}),
            (("history", "counts", "candidate"), True),
            (("history", "records"), 1),
            (("history", "capture", "capture_end"), original["source"]["rollout"]["capture_end"] + 1),
            (("history", "sha256"), "0" * 64),
            (("history", "path"), "/tmp/history.jsonl"),
            (("history", "characters"), 0),
            (("history", "bytes"), 0),
            (("source", "git", "recent_commits"), [0]),
            (("project", "extra"), "unconsumed"),
            (("verified", "validation", 0), {"command": "missing result"}),
            (("memory_projection", "semantic_capsule"), ""),
            (("source", "rollout", "coverage"), {}),
        ]
        for path, value in mutations:
            with self.subTest(path=path):
                payload = copy.deepcopy(original)
                target = payload
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                core.write_text(json.dumps(payload))
                for arguments in (("validate",), ("read", "--view", "core"), ("prepare",)):
                    result = self.run_cli(root, *arguments, "--handoff", relative)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], "recovery_required")
                    self.assertNotIn("Traceback", result.stderr)
                result = subprocess.run(["python3", str(SKILL / "scripts/render_handoff_prompt.py"), "--project-root", str(root), "--handoff", relative], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((root / handoff.LIFECYCLE_RUNTIME).exists())
        self.assertTrue(core.with_name("session-handoff-prompt.md").is_file())

    def test_empty_capsule_is_rejected_without_creating_a_package(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        result = self.run_cli(root, "write", "--request", str(self.make_request(root, capsule=" ")), "--explicit-user-request")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((root / handoff.HANDOFFS).exists())

    def test_views_page_long_unicode_without_writes_or_loss(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        rollout = root / "long.jsonl"
        message = "决定 `paging`：" + "汉字😀🧑‍💻 " * 2000
        rollout.write_text(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": message}}, ensure_ascii=False) + "\n")
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, rollout, capsule="合同😀 " * 1800)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        core = root / relative
        before = core.read_bytes()
        payload = json.loads(before)
        for view, event_index in (("core", None), ("history", None), ("history", 1)):
            offset, pieces = 0, []
            while True:
                result = self.run_cli(root, "read", "--handoff", relative, "--view", view, "--offset", str(offset), "--length", "4096", *([] if event_index is None else ["--event-index", str(event_index)]))
                self.assertEqual(result.returncode, 0, result.stdout)
                page = json.loads(result.stdout)
                self.assertEqual(page["offset"], offset)
                self.assertEqual(page["next_offset"], offset + len(page["text"]))
                pieces.append(page["text"])
                offset = page["next_offset"]
                if page["complete"]:
                    break
            content = "".join(pieces)
            self.assertEqual(len(content), page["total_chars"])
            if view == "core":
                self.assertEqual(json.loads(content), payload)
                self.assertEqual(payload["history"]["counts"]["candidate"], 1)
            elif event_index is None:
                self.assertEqual(content, core.with_name(handoff.HISTORY_NAME).read_text())
            else:
                value = json.loads(content)
                self.assertEqual(value["text"], message.strip())
                self.assertEqual(value, self.history_records(core)[0]["value"])
            end = handoff.read_view(root, relative, view, offset, 1, event_index)
            self.assertTrue(end["complete"])
            self.assertEqual(end["text"], "")
        for arguments in (("--offset", "-1"), ("--length", "0"), ("--offset", "99999999"), ("--event-index", "1")):
            self.assertEqual(self.run_cli(root, "read", "--handoff", relative, "--view", "core", *arguments).returncode, 2)
        for index in ("0", "2"):
            self.assertEqual(self.run_cli(root, "read", "--handoff", relative, "--view", "history", "--event-index", index).returncode, 2)
        self.assertEqual(core.read_bytes(), before)
        self.assertFalse((root / handoff.LIFECYCLE_RUNTIME).exists())

    def test_legal_coverage_exceptions_and_empty_history(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        rollout = self.make_rollout()
        with rollout.open("ab") as handle:
            for record in ({"type": "future_kind", "payload": {}}, {"type": "response_item", "payload": {"type": "future_item"}}, {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": []}}, {"type": "response_item", "payload": {"type": "function_call", "name": "tool", "call_id": "unmatched"}}):
                handle.write(json.dumps(record).encode() + b"\n")
            handle.write(b"\n" + b'{"type":"partial')
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, rollout)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stdout)
        relative = self.handoff_path_from(written.stdout)
        payload = json.loads((root / relative).read_text())
        core = root / relative
        records = self.history_records(core)
        self.assertEqual({r["value"]["name"]: r["value"]["count"] for r in records if r["type"] == "count" and r["value"]["category"] == "unknown"}, {"future_kind": 1, "response_item:future_item": 1})
        self.assertEqual([r["value"]["call_id"] for r in records if r["type"] == "incomplete_tool_call"], ["unmatched"])
        self.assertTrue(any(r["type"] == "omission" and r["value"]["kind"] == "trailing_partial_record" for r in records))
        self.assertEqual(self.run_cli(root, "validate", "--handoff", relative).returncode, 0)
        without_partial = [r for r in records if not (r["type"] == "omission" and r["value"]["kind"] == "trailing_partial_record")]
        self.rewrite_history(core, payload, without_partial)
        self.assertEqual(self.run_cli(root, "validate", "--handoff", relative).returncode, 2)
        self.rewrite_history(core, payload, records)
        rollout.write_bytes(b"")
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, rollout)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stdout)
        relative = self.handoff_path_from(written.stdout)
        self.assertEqual(handoff.read_view(root, relative, "history", 0, 4096)["text"], "")

    def test_history_attestation_ranges_are_checked_and_receipted(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        payload = json.loads((root / relative).read_text())
        size = handoff.read_view(root, relative, "history", 0, 1)["total_chars"]
        candidate_size = handoff.read_view(root, relative, "history", 0, 1, 1)["total_chars"]
        base = {"target_source": "session:target", "core_view_read": True, "prompt_read": True, "trellis_started": True, "facts_reconciled": True, "action_authorized": False, "task_disposition": "none", "task_path": None, "history_read": "none", "history_refs": []}
        with self.assertRaises(handoff.ContractError):
            handoff.validate_attestation({**base, "continuation_status": "absent"})
        def check(value: dict) -> None:
            handoff._validate_history_reading(root, payload, handoff.validate_attestation(value))
        for change in ({"history_read": "partial"}, {"history_refs": [{"event_index": None, "offset": 0, "next_offset": 1}]}, {"history_read": "full", "history_refs": [{"event_index": 1, "offset": 0, "next_offset": candidate_size}]}, {"history_read": "full", "history_refs": [{"event_index": None, "offset": 1, "next_offset": size}]}, {"history_read": "partial", "history_refs": [{"event_index": True, "offset": 0, "next_offset": 1}]}, {"history_read": "partial", "history_refs": [{"event_index": 999, "offset": 0, "next_offset": 1}]}, {"history_read": "partial", "history_refs": [{"event_index": None, "offset": 0, "next_offset": size + 1}]}, {"history_read": "partial", "history_refs": [{"event_index": None, "offset": 1, "next_offset": 1}]}):
            with self.subTest(change=change), self.assertRaises(handoff.ContractError):
                check({**base, **change})
        old = {**base, "core_read": base["core_view_read"]}
        del old["core_view_read"]
        with self.assertRaises(handoff.ContractError):
            check(old)
        check(base)
        check({**base, "history_read": "partial", "history_refs": [{"event_index": 1, "offset": 0, "next_offset": candidate_size}]})
        full = {**base, "history_read": "full", "history_refs": [{"event_index": None, "offset": size // 2, "next_offset": size}, {"event_index": None, "offset": 0, "next_offset": size // 2}]}
        check(full)
        handoff.lifecycle_prepare(root, relative, "core_only")
        handoff.lifecycle_seal(root, relative, explicit=True)
        attestation = root / "attestation.json"
        attestation.write_text(json.dumps({**full, "prompt_sha256": self.prompt_sha256(root, relative)}))
        with mock.patch.dict(os.environ, {"FIXTURE_TARGET": "target"}):
            result = handoff.lifecycle_admit(root, relative, "attestation.json")
            self.assertEqual(result[1]["status"], "recorded")
            self.assertEqual(handoff.lifecycle_admit(root, relative, "attestation.json")[1]["status"], "idempotent")
        events = handoff._read_events(handoff._lifecycle_path(root, payload["handoff_id"]), payload["handoff_id"])
        self.assertIn("history_read=full", events[-1]["evidence_refs"])
        self.assertIn("history_refs=" + json.dumps(full["history_refs"], ensure_ascii=True, sort_keys=True, separators=(",", ":")), events[-1]["evidence_refs"])

    def test_core_only_mode_admits_after_boundary_is_sealed(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        (root / ".trellis/scripts/task.py").write_text(
            "import json, os\nprint(json.dumps({'current_task': None, 'source': 'none', 'session_source': 'session:' + os.environ.get('FIXTURE_TARGET', 'source')}))\n",
            encoding="utf-8",
        )
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, capsule="verified semantic capsule")), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        observation = root / ".trellis/.runtime/observation.json"
        observation.parent.mkdir(parents=True, exist_ok=True)
        proof = {
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "boundary-proof"},
            "source_session": {"status": "verified", "identity": "session:foreign"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "completed", "completion_artifact": "task-proof"},
            "memory": {"status": "verified", "proof_ref": "memory-proof"},
        }
        observation.write_text(json.dumps(proof), encoding="utf-8")
        finalize = ("finalize", "--handoff", relative, "--observation", str(observation.relative_to(root)))
        _, _, payload = handoff._core(root, relative)
        receipt = handoff._lifecycle_path(root, payload["handoff_id"])
        before = receipt.read_bytes()
        self.assertIn("different source session", self.run_cli(root, *finalize).stdout)
        proof["source_session"]["identity"] = "session:source"
        observation.write_text(json.dumps(proof), encoding="utf-8")
        self.assertIn("observation cannot seal", self.run_cli(root, *finalize).stdout)
        self.assertEqual(receipt.read_bytes(), before)
        self.assertEqual(handoff.lifecycle_status(root, relative)["status"], "pending")
        with mock.patch.dict(os.environ, {"FIXTURE_TARGET": "foreign"}):
            self.assertIn("prepared source session", self.run_cli(root, "seal", "--handoff", relative, "--explicit-user-request").stdout)
            self.assertIn("captured source session", self.run_cli(root, "prepare", "--handoff", relative).stdout)
        self.assertEqual(self.run_cli(root, "seal", "--handoff", relative, "--explicit-user-request").returncode, 0)
        self.assertEqual(self.run_cli(root, *finalize).returncode, 0)
        attestation = root / ".trellis/.runtime/attestation.json"
        attestation_data = {
            "target_source": "session:target", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }
        other = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        other_relative = self.handoff_path_from(other.stdout)
        admit = ("admit", "--handoff", relative, "--attestation", str(attestation.relative_to(root)))
        before = receipt.read_bytes()
        paired = (root / relative).with_name(handoff.PROMPT_NAME)
        core = root / relative
        original_core = core.read_bytes()
        original_prompt = paired.read_bytes()
        with mock.patch.dict(os.environ, {"FIXTURE_TARGET": "target"}):
            for digest in ({}, {"prompt_sha256": self.prompt_sha256(root, other_relative)}):
                attestation.write_text(json.dumps({**attestation_data, **digest}), encoding="utf-8")
                self.assertIn("requires the prompt_sha256", self.run_cli(root, *admit).stdout)
            attestation_data["prompt_sha256"] = self.prompt_sha256(root, relative)
            attestation.write_text(json.dumps(attestation_data), encoding="utf-8")
            paired.write_bytes((root / other_relative).with_name(handoff.PROMPT_NAME).read_bytes())
            self.assertIn("does not match the package digest", self.run_cli(root, *admit).stdout)
            self.assertIn("does not match the package digest", self.run_cli(root, "read", "--handoff", relative, "--view", "prompt").stdout)
            payload["prompt_sha256"] = self.prompt_sha256(root, other_relative)
            core.write_text(json.dumps(payload), encoding="utf-8")
            attestation.write_text(json.dumps({**attestation_data, "prompt_sha256": payload["prompt_sha256"]}), encoding="utf-8")
            self.assertIn("differs from the prepare receipt", self.run_cli(root, *admit).stdout)
            self.assertEqual(receipt.read_bytes(), before)
            core.write_bytes(original_core)
            paired.write_bytes(original_prompt)
            attestation.write_text(json.dumps(attestation_data), encoding="utf-8")
        with mock.patch.dict(os.environ, {"FIXTURE_TARGET": "target"}):
            blocked = handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))
        self.assertEqual(blocked[1]["status"], "recorded")
        self.assertEqual(blocked[1]["state"]["target"], "reconciled")
        self.assertEqual(blocked[1]["state"]["retention"], "archive_eligible")

    def test_rollout_append_after_capture_remains_ready(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        rollout = self.make_rollout()
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, rollout)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stdout + written.stderr)
        relative = self.handoff_path_from(written.stdout)
        with rollout.open("ab") as handle:
            handle.write(b'{"type":"event_msg","payload":{"type":"task_complete"}}\n')
        validated = self.run_cli(root, "validate", "--handoff", relative)
        self.assertEqual(json.loads(validated.stdout)["status"], "ready")

    def test_semantic_capsule_and_post_compaction_reentry_are_preserved(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        capsule = "目标与已否决方案：" + ("语义现场 " * 5000)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, capsule=capsule)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        payload = json.loads((root / relative).read_text(encoding="utf-8"))
        self.assertEqual(payload["memory_projection"]["semantic_capsule"], capsule)
        prepared = self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        handoff.lifecycle_seal(root, relative, explicit=True)
        observation = root / ".trellis/.runtime/observation.json"
        observation.parent.mkdir(parents=True, exist_ok=True)
        observation.write_text(json.dumps({
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "boundary-proof"},
            "source_session": {"status": "verified", "identity": "session:source"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "incomplete", "completion_artifact": None},
            "memory": {"status": "unverified", "proof_ref": None},
        }), encoding="utf-8")
        self.assertEqual(self.run_cli(root, "finalize", "--handoff", relative, "--observation", str(observation.relative_to(root))).returncode, 0)

        attestation = root / ".trellis/.runtime/attestation.json"
        attestation.parent.mkdir(parents=True, exist_ok=True)
        attestation.write_text(json.dumps({
            "target_source": "session:target", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "prompt_sha256": self.prompt_sha256(root, relative),
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        os.environ["FIXTURE_TARGET"] = "target"
        self.addCleanup(os.environ.pop, "FIXTURE_TARGET", None)
        admitted = handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))
        self.assertEqual(admitted[1]["status"], "recorded")

        attestation.write_text(json.dumps({
            "target_source": "session:other", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "prompt_sha256": self.prompt_sha256(root, relative),
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        os.environ["FIXTURE_TARGET"] = "other"
        self.addCleanup(os.environ.pop, "FIXTURE_TARGET", None)
        with self.assertRaisesRegex(handoff.ContractError, "already been consumed"):
            handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))

        os.environ["FIXTURE_TARGET"] = "target"
        attestation.write_text(json.dumps({
            "target_source": "session:target", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "prompt_sha256": self.prompt_sha256(root, relative),
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        repeated = handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))
        self.assertEqual(repeated[1]["status"], "idempotent")
        events = handoff._read_events(handoff._lifecycle_path(root, Path(relative).parts[-2]), Path(relative).parts[-2])
        self.assertEqual(sum(event["event_type"] == "admit" and event["target_status"] == "reconciled" for event in events), 1)

    def test_new_core_has_no_snapshot_or_projection_limits(self) -> None:
        root = self.make_git_root(with_task=True)
        self.addCleanup(shutil.rmtree, root)
        (root / ".trellis/tasks/demo/task.json").write_text(json.dumps({
            "id": "fixture-task", "status": "in_progress", "notes": "detail " * 20000,
        }), encoding="utf-8")
        rollout = root / "large-rollout.jsonl"
        rollout.write_text(
            "".join(
                json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "决定 `item-%d`" % index}}, ensure_ascii=False) + "\n"
                for index in range(600)
            ),
            encoding="utf-8",
        )
        request_path = self.make_request(root, rollout, capsule="现场 " * 5000)
        request = json.loads(request_path.read_text(encoding="utf-8"))
        request["facts"] = ["fact-%d" % index for index in range(64)]
        request["validation"] = [{"command": "check-%d" % index, "result": "ok"} for index in range(24)]
        request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        written = self.run_cli(root, "write", "--request", str(request_path), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        payload = json.loads((root / relative).read_text(encoding="utf-8"))
        self.assertEqual(payload["work_context"]["task"]["id"], "fixture-task")
        self.assertEqual(payload["history"]["counts"]["candidate"], 600)
        self.assertEqual(len(payload["verified"]["facts"]), 64)
        self.assertNotIn("integrity", payload)
        self.assertIn("sha256", payload["history"])
        self.assertEqual(json.loads(self.run_cli(root, "validate", "--handoff", relative).stdout)["status"], "ready")
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        receipt = json.loads(handoff._lifecycle_path(root, Path(relative).parts[-2]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["cr_source_digest"], "c" * 64)
        self.assertNotIn("integrity", receipt)
        self.assertNotIn("package_digest", receipt)

    def test_legacy_schema_is_rejected(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, capsule="verified semantic capsule")), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        core = root / relative
        payload = json.loads(core.read_text(encoding="utf-8"))
        payload["schema_version"] = 5
        payload["project"]["identity_digest"] = "sha256:legacy"
        payload["source"]["evidence"] = [{"path": "evidence.md", "bytes": 1, "sha256": "sha256:legacy"}]
        payload["source"]["rollout"].update({"device": 1, "inode": 2, "prefix_sha256": "sha256:legacy"})
        payload["integrity"] = {"payload_digest": "sha256:legacy", "source_digest": "sha256:legacy"}
        core.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        validated = self.run_cli(root, "validate", "--handoff", relative)
        self.assertNotEqual(validated.returncode, 0)
        self.assertEqual(json.loads(validated.stdout)["status"], "recovery_required")

    def test_admit_requires_paired_assets_and_recovers_one_incomplete_intake(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        (root / ".trellis/scripts/task.py").write_text(
            "import json, os\nprint(json.dumps({'current_task': None, 'source': 'none', 'session_source': 'session:' + os.environ.get('FIXTURE_TARGET', 'source')}))\n",
            encoding="utf-8",
        )
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, capsule="verified semantic capsule")), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        attestation = root / ".trellis/.runtime/attestation.json"
        attestation.parent.mkdir(parents=True, exist_ok=True)
        attestation.write_text(json.dumps({
            "target_source": "session:target", "core_view_read": False, "history_read": "none", "history_refs": [], "prompt_read": False,
            "trellis_started": False, "facts_reconciled": False, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        prompt = (root / relative).with_name(handoff.PROMPT_NAME)
        original_prompt = prompt.read_bytes()
        prompt.unlink()
        with self.assertRaisesRegex(handoff.ContractError, "paired handoff prompt"):
            handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))
        prompt.write_bytes(original_prompt)
        handoff_id = Path(relative).parts[-2]
        self.assertEqual(sum(event["target_status"] == "reconciled" for event in handoff._read_events(handoff._lifecycle_path(root, handoff_id), handoff_id)), 0)

        handoff.lifecycle_seal(root, relative, explicit=True)
        observation = root / ".trellis/.runtime/observation.json"
        observation.write_text(json.dumps({
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "boundary-proof"},
            "source_session": {"status": "verified", "identity": "session:source"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "incomplete", "completion_artifact": None},
            "memory": {"status": "unverified", "proof_ref": None},
        }), encoding="utf-8")
        self.assertEqual(self.run_cli(root, "finalize", "--handoff", relative, "--observation", str(observation.relative_to(root))).returncode, 0)
        os.environ["FIXTURE_TARGET"] = "target"
        self.addCleanup(os.environ.pop, "FIXTURE_TARGET", None)
        incomplete = handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))
        self.assertEqual(incomplete[1]["status"], "incomplete")
        self.assertEqual(incomplete[1]["state"]["target"], "not_admitted")
        attestation.write_text(json.dumps({
            "target_source": "session:target", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": False,
            "trellis_started": False, "facts_reconciled": False, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        self.assertEqual(handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))[1]["status"], "incomplete")
        attestation.write_text(json.dumps({
            "target_source": "session:target", "core_view_read": False, "history_read": "none", "history_refs": [], "prompt_read": False,
            "trellis_started": False, "facts_reconciled": False, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        self.assertEqual(handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))[1]["status"], "incomplete")
        attestation.write_text(json.dumps({
            "target_source": "session:target", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "prompt_sha256": self.prompt_sha256(root, relative),
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        self.assertEqual(handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))[1]["status"], "recorded")
        self.assertEqual(sum(event["target_status"] == "reconciled" for event in handoff._read_events(handoff._lifecycle_path(root, handoff_id), handoff_id)), 1)

    def test_finalize_requires_the_canonical_prompt_pair(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        observation = root / ".trellis/.runtime/observation.json"
        observation.parent.mkdir(parents=True, exist_ok=True)
        observation.write_text(json.dumps({
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "boundary-proof"},
            "source_session": {"status": "verified", "identity": "fixture-session"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "incomplete", "completion_artifact": None},
            "memory": {"status": "unverified", "proof_ref": None},
        }), encoding="utf-8")
        (root / relative).with_name(handoff.PROMPT_NAME).unlink()
        missing = self.run_cli(root, "finalize", "--handoff", relative, "--observation", str(observation.relative_to(root)))
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("paired handoff prompt", missing.stdout)
        handoff_id = Path(relative).parts[-2]
        self.assertEqual([event["event_type"] for event in handoff._read_events(handoff._lifecycle_path(root, handoff_id), handoff_id)], ["prepare"])

    def test_rollout_prefix_mutation_and_evidence_drift_are_reconciled_by_target(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        rollout = self.make_rollout()
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, rollout)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stdout + written.stderr)
        relative = self.handoff_path_from(written.stdout)
        raw = rollout.read_bytes()
        rollout.write_bytes(b" " + raw[1:])
        mutated = self.run_cli(root, "validate", "--handoff", relative)
        self.assertEqual(json.loads(mutated.stdout)["status"], "ready")

        written = self.run_cli(root, "write", "--request", str(self.make_request(root, self.make_rollout())), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stdout + written.stderr)
        relative = self.handoff_path_from(written.stdout)
        (root / "evidence.md").write_text("changed\n", encoding="utf-8")
        drifted = self.run_cli(root, "validate", "--handoff", relative)
        self.assertEqual(json.loads(drifted.stdout)["status"], "ready")

    def test_old_fixed_path_is_not_a_valid_package(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        result = self.run_cli(root, "validate", "--handoff", ".trellis/session-handoff.json")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timestamped handoff package", json.loads(result.stdout)["reason"])

    def test_lifecycle_archive_purge_restore_and_session_provenance(self) -> None:
        root = self.make_root()
        self.addCleanup(shutil.rmtree, root)
        (root / "evidence.md").write_text("verified fixture\n", encoding="utf-8")
        (root / ".trellis/scripts/task.py").write_text(
            "import json, os\nprint(json.dumps({'current_task': None, 'source': 'none', 'session_source': 'session:' + os.environ.get('FIXTURE_TARGET', 'source')}))\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "fixture@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Fixture"], check=True)
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "fixture"], check=True)
        rollout = self.make_rollout()
        request = self.make_request(root, rollout)
        written = self.run_cli(root, "write", "--request", str(request), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        handoff_id = Path(relative).parts[-2]
        package = root / Path(relative).parent

        prepare = self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only")
        self.assertEqual(prepare.returncode, 0, prepare.stderr)
        self.assertEqual(json.loads(prepare.stdout)["status"], "recorded")
        repeated = self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only")
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertEqual(json.loads(repeated.stdout)["status"], "idempotent")

        observation = root / "observation.json"
        observation.write_text(json.dumps({
            "availability": "available",
            "boundary": {"status": "sealed", "proof_ref": "local-boundary"},
            "source_session": {"status": "verified", "identity": "session:source"},
            "capsule": {"status": "verified", "proof_ref": "local-capsule"},
            "task": {"status": "completed", "completion_artifact": "task-complete"},
            "memory": {"status": "verified", "proof_ref": "local-memory"},
        }), encoding="utf-8")
        handoff.lifecycle_seal(root, relative, explicit=True)
        finalized = self.run_cli(root, "finalize", "--handoff", relative, "--observation", str(observation.relative_to(root)))
        self.assertEqual(finalized.returncode, 0, finalized.stderr)
        self.assertEqual(json.loads(finalized.stdout)["status"], "recorded")
        attestation = root / "attestation.json"
        attestation.write_text(json.dumps({
            "target_source": "session:target-session", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "prompt_sha256": self.prompt_sha256(root, relative),
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        os.environ["FIXTURE_TARGET"] = "target-session"
        self.addCleanup(os.environ.pop, "FIXTURE_TARGET", None)
        admitted = self.run_cli(root, "admit", "--handoff", relative, "--attestation", str(attestation.relative_to(root)))
        self.assertEqual(admitted.returncode, 0, admitted.stderr)
        self.assertEqual(json.loads(admitted.stdout)["status"], "recorded")
        prompt = package / "session-handoff-prompt.md"
        original_prompt = prompt.read_bytes()
        prompt.unlink()
        missing_canonical_prompt = self.run_cli(root, "retention", "archive", "--handoff", relative, "--confirm-handoff-id", handoff_id)
        self.assertEqual(missing_canonical_prompt.returncode, 0)
        self.assertFalse(json.loads(missing_canonical_prompt.stdout)["eligible"])
        self.assertEqual(handoff.inspect_handoff(root, relative)["historical_lifecycle"]["state"]["retention"], "archive_eligible")
        archive = handoff.storage.zip_path(root, handoff_id)
        self.assertFalse(archive.exists())
        prompt.write_bytes(original_prompt)

        def retention(action):
            preview = self.run_cli(root, "retention", action, "--handoff", relative, "--confirm-handoff-id", handoff_id)
            self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
            receipt = json.loads(preview.stdout)
            self.assertEqual(receipt["status"], "preview")
            return self.run_cli(root, "retention", action, "--handoff", relative, "--confirm-handoff-id", handoff_id, "--confirm", receipt["digest"])
        archived = retention("archive")
        self.assertEqual(archived.returncode, 0, archived.stderr)
        manifest = handoff.storage.verify(archive, handoff_id)
        self.assertEqual(set(manifest["members"]), handoff.storage.PRIMARY | {handoff.storage.LIFECYCLE, handoff.storage.JOURNAL})
        repeated_archive = retention("archive")
        self.assertEqual(repeated_archive.returncode, 0, repeated_archive.stderr)
        self.assertEqual(json.loads(repeated_archive.stdout)["status"], "idempotent")

        core = root / relative
        purged = retention("purge")
        self.assertEqual(purged.returncode, 0, purged.stderr)
        self.assertFalse(core.exists())
        self.assertFalse(prompt.exists())
        self.assertFalse(core.with_name(handoff.HISTORY_NAME).exists())
        self.assertTrue((root / "evidence.md").exists())

        archived_bytes = archive.read_bytes()
        archive.write_bytes(b"incomplete ZIP")
        incomplete_status = self.run_cli(root, "status", "--handoff", relative)
        self.assertNotEqual(incomplete_status.returncode, 0)
        incomplete_restore = self.run_cli(root, "retention", "restore", "--handoff", relative, "--confirm-handoff-id", handoff_id)
        self.assertNotEqual(incomplete_restore.returncode, 0)
        self.assertEqual(archive.read_bytes(), b"incomplete ZIP")
        self.assertFalse(core.exists())
        archive.write_bytes(archived_bytes)

        restored = retention("restore")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertTrue(core.is_file())
        self.assertTrue(prompt.is_file())
        self.assertTrue(core.with_name(handoff.HISTORY_NAME).is_file())
        status = self.run_cli(root, "status", "--handoff", relative)
        self.assertEqual(status.returncode, 2, status.stderr)
        self.assertEqual(json.loads(status.stdout)["status"], "pending")
        self.assertEqual(json.loads(status.stdout)["historical_lifecycle"]["state"]["retention"], "restored")
        reopened = retention("reopen")
        self.assertEqual(reopened.returncode, 0, reopened.stderr)

    def test_lifecycle_rejects_source_session_reuse_and_serializes_idempotence(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        rollout = self.make_rollout()
        request = self.make_request(root, rollout)
        written = self.run_cli(root, "write", "--request", str(request), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: handoff.lifecycle_prepare(root, relative, "core_only"), range(2)))
        self.assertEqual({result[1]["status"] for result in results}, {"recorded", "idempotent"})
        handoff_id = Path(relative).parts[-2]
        attestation = root / ".trellis/.runtime" / "attestation.json"
        attestation.parent.mkdir(parents=True, exist_ok=True)
        attestation.write_text(json.dumps({
            "target_source": "session:fixture-session", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True,
            "prompt_sha256": self.prompt_sha256(root, relative),
            "trellis_started": True, "facts_reconciled": True, "action_authorized": False,
            "task_disposition": "none", "task_path": None,
        }), encoding="utf-8")
        with self.assertRaisesRegex(handoff.ContractError, "source session id"):
            handoff.lifecycle_admit(root, relative, str(attestation.relative_to(root)))
        self.assertTrue(handoff_id)

    def test_receipt_lock_allows_only_one_reconciled_admit_target(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        handoff_id, _, _ = handoff._core(root, relative)
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)

        desired = {"source": "prepared", "target": "reconciled", "retention": "archive_eligible"}

        def admit(target: str) -> str:
            try:
                return handoff._append_event(
                    root, handoff_id, "admit", desired, ["target=session:" + target],
                )["status"]
            except handoff.ContractError:
                return "rejected"

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(admit, ["target-a", "target-b"]))

        self.assertEqual(sorted(outcomes), ["recorded", "rejected"])
        events = handoff._read_events(handoff._lifecycle_path(root, handoff_id), handoff_id)
        self.assertEqual(sum(event["event_type"] == "admit" and event["target_status"] == "reconciled" for event in events), 1)

    def test_taskless_local_seal_rejects_same_source(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root, capsule="capsule")), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        handoff.lifecycle_prepare(root, relative, "core_only")
        with self.assertRaisesRegex(handoff.ContractError, "explicit-user-request"):
            handoff.lifecycle_seal(root, relative, explicit=False)
        handoff.lifecycle_seal(root, relative, explicit=True)
        self.assertEqual(handoff.lifecycle_status(root, relative)["status"], "ready")
        attestation = root / "attestation.json"
        payload = {"target_source": "session:source", "core_view_read": True, "history_read": "none", "history_refs": [], "prompt_read": True, "trellis_started": True, "facts_reconciled": True, "action_authorized": False, "task_disposition": "none", "task_path": None}
        payload["prompt_sha256"] = self.prompt_sha256(root, relative)
        attestation.write_text(json.dumps(payload))
        with self.assertRaisesRegex(handoff.ContractError, "handoff source session"):
            handoff.lifecycle_admit(root, relative, "attestation.json")
        with mock.patch.dict(os.environ, {"FIXTURE_TARGET": "target"}):
            payload["target_source"] = "session:target"
            attestation.write_text(json.dumps(payload))
            self.assertEqual(handoff.lifecycle_admit(root, relative, "attestation.json")[1]["status"], "recorded")

    def test_schema_8_9_10_are_rejected_without_mutation(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        core = root / relative
        current = json.loads(core.read_text())
        core.with_name(handoff.PROMPT_NAME).unlink()
        observation = root / ".trellis/.runtime/observation.json"
        observation.parent.mkdir(parents=True, exist_ok=True)
        observation.write_text(json.dumps({
            "availability": "available", "boundary": {"status": "sealed", "proof_ref": "boundary"},
            "source_session": {"status": "verified", "identity": "source"},
            "capsule": {"status": "verified", "proof_ref": "capsule"},
            "task": {"status": "incomplete", "completion_artifact": None},
            "memory": {"status": "unverified", "proof_ref": None},
        }))
        for version in (8, 9, 10):
            with self.subTest(version=version):
                payload = copy.deepcopy(current)
                payload["schema_version"] = version
                core.write_text(json.dumps(payload))
                receipt = handoff._lifecycle_path(root, payload["handoff_id"])
                receipt.parent.mkdir(parents=True, exist_ok=True)
                receipt.write_text("opaque historical lifecycle receipt\n")
                before = (core.read_bytes(), receipt.read_bytes())
                with self.assertRaises(handoff.ContractError):
                    handoff.validate(root, payload, payload["handoff_id"])
                self.assertEqual(self.run_cli(root, "validate", "--handoff", relative).returncode, 2)
                historical = self.run_cli(root, "read", "--handoff", relative, "--view", "core")
                self.assertEqual(historical.returncode, 0 if version in (8, 9) else 2)
                if version in (8, 9):
                    self.assertFalse(json.loads(historical.stdout)["admission_eligible"])
                self.assertEqual(self.run_cli(root, "status", "--handoff", relative).returncode, 2)
                archive = root / handoff.ARCHIVE_RUNTIME / payload["handoff_id"]
                archive.mkdir(parents=True, exist_ok=True)
                (archive / handoff.HANDOFF_NAME).write_bytes(core.read_bytes())
                (archive / "session-handoff-prompt.md").write_text("historical prompt\n")
                operations = {
                    "prepare": ["prepare"],
                    "finalize": ["finalize", "--observation", str(observation.relative_to(root))],
                    "seal": ["seal", "--explicit-user-request"],
                    "admit": ["admit", "--attestation", "missing.json"],
                    "retention": ["retention", "archive", "--confirm-handoff-id", payload["handoff_id"]],
                    "restore": ["retention", "restore", "--confirm-handoff-id", payload["handoff_id"]],
                    "reopen": ["retention", "reopen", "--confirm-handoff-id", payload["handoff_id"]],
                    "purge": ["retention", "purge", "--confirm-handoff-id", payload["handoff_id"]],
                    "ownership_quiesce": ["ownership", "quiesce", "--explicit-user-request"],
                    "ownership_claim": ["ownership", "claim", "--expected-generation", "0", "--explicit-user-request"],
                }
                for label, args in operations.items():
                    result = self.run_cli(root, *args, "--handoff", relative)
                    preview_only = label in {"retention", "restore", "reopen", "purge"} and version in (8, 9)
                    self.assertEqual(result.returncode, 0 if preview_only else 2, (label, result.stdout))
                    if preview_only:
                        self.assertEqual(json.loads(result.stdout)["status"], "preview")
                    self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.run_cli(root, "ownership", "status", "--handoff", relative).returncode, 2)
                self.assertEqual((core.read_bytes(), receipt.read_bytes()), before)
                shutil.rmtree(archive)

    def test_schema_12_reads_the_original_pair_but_cannot_admit_again(self) -> None:
        root = self.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        core = root / relative
        handoff.lifecycle_prepare(root, relative, "core_only")
        handoff.lifecycle_seal(root, relative, explicit=True)
        handoff._append_event(root, core.parent.name, "admit",
                              {"source": "boundary_sealed", "target": "reconciled", "retention": "archive_eligible"},
                              ["target=session:target"])
        payload = json.loads(core.read_text())
        payload["schema_version"] = 12
        del payload["source"]["session_source"]
        del payload["prompt_sha256"]
        core.write_text(json.dumps(payload), encoding="utf-8")
        before = {path: path.read_bytes() for path in core.parent.iterdir()}
        page = handoff.read_view(root, relative, "prompt", 0, 8192)
        self.assertEqual(page["text"].encode(), before[core.with_name(handoff.PROMPT_NAME)])
        self.assertFalse(page["admission_eligible"])
        self.assertNotIn("prompt_sha256", page)
        self.assertEqual(handoff.inspect_handoff(root, relative)["historical_lifecycle"]["state"]["target"], "reconciled")
        self.assertEqual(handoff.lifecycle_status(root, relative)["status"], "pending")
        self.assertIn("create a current package", self.run_cli(root, "admit", "--handoff", relative, "--attestation", "unused.json").stdout)
        self.assertEqual({path: path.read_bytes() for path in core.parent.iterdir()}, before)

    def test_invalid_current_is_not_a_taskless_snapshot(self) -> None:
        root = self.make_root()
        self.addCleanup(shutil.rmtree, root)
        for extra in ({"error": {"reason": "invalid"}}, {"stale": True}, {"source": "unbound_ambiguous"}, {"candidates": ["one"]}):
            value = {"current_task": None, "source": "none", "session_source": "session:source", **extra}
            (root / ".trellis/scripts/task.py").write_text("import json\nprint(" + repr(json.dumps(value)) + ")\n")
            with self.assertRaises(handoff.ContractError):
                handoff._task_snapshot(root)

    def test_current_exit_one_only_consumes_valid_taskless_json(self) -> None:
        root = self.make_root()
        self.addCleanup(shutil.rmtree, root)
        script = root / ".trellis/scripts/task.py"
        healthy = {"current_task": None, "source": "none", "session_source": "session:source", "stale": False}
        for exit_code, value, stderr, accepted in (
            (1, healthy, "", True),
            (2, healthy, "", False),
            (1, {**healthy, "error": {"reason": "permission"}}, "", False),
            (1, {**healthy, "stale": True}, "", False),
            (1, {**healthy, "source": "unbound_ambiguous"}, "", False),
            (1, {**healthy, "candidates": ["one", "two"]}, "", False),
            (1, {"source": "none"}, "", False),
            (1, [], "", False),
            (1, healthy, "permission denied", False),
        ):
            with self.subTest(exit_code=exit_code, value=value, stderr=stderr):
                script.write_text("import sys\nprint(" + repr(json.dumps(value)) + ")\n"
                                  "sys.stderr.write(" + repr(stderr) + ")\nsys.exit(" + str(exit_code) + ")\n")
                if accepted:
                    self.assertEqual(handoff._task_current(root), healthy)
                    self.assertIsNone(handoff._task_snapshot(root))
                else:
                    with self.assertRaises(handoff.ContractError):
                        handoff._task_current(root)

    def test_cr_observation_does_not_gate_package_readiness_or_write_a_record(self) -> None:
        observations = {
            "ready": ("ready", "ready", "c" * 64),
            "absent": ("absent", "absent", "c" * 64),
            "stale": ("stale", "stale", "c" * 64),
            "withheld": ("withheld", "withheld", None),
            "unavailable": (None, "unavailable", None),
        }
        for observed_status, (receipt_status, observation_state, digest) in observations.items():
            with self.subTest(status=observed_status):
                root = self.make_git_root(with_task=True)
                self.addCleanup(shutil.rmtree, root)
                with mock.patch.dict(os.environ, {"FIXTURE_CR_STATUS": observed_status}):
                    written = self.run_cli(
                        root, "write", "--request", str(self.make_request(root)), "--explicit-user-request",
                    )
                    self.assertEqual(written.returncode, 0, written.stderr)
                    relative = self.handoff_path_from(written.stdout)
                    payload = json.loads((root / relative).read_text(encoding="utf-8"))
                    continuity = payload["work_context"]["task"]["continuity"]
                    self.assertEqual(continuity["source_digest"], digest)
                    self.assertEqual(continuity["current"] is not None, digest is not None)

                    prepared = self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only")
                    self.assertEqual(prepared.returncode, 0, prepared.stderr)
                    receipt = handoff._read_events(handoff._lifecycle_path(root, payload["handoff_id"]), payload["handoff_id"])
                    prepare = next(event for event in receipt if event["event_type"] == "prepare")
                    self.assertEqual(prepare["cr_status"], receipt_status)
                    self.assertEqual(prepare["cr_source_digest"], digest)
                    self.assertEqual(prepare["cr_observation_state"], observation_state)
                    self.assertEqual(handoff.lifecycle_status(root, relative)["cr_observation_state"], observation_state)

                    handoff.ownership_operation(root, "quiesce", relative, explicit=True)
                    handoff.ownership_operation(root, "seal", relative, explicit=True, expected_generation=1)
                    self.assertEqual(handoff.lifecycle_status(root, relative)["status"], "ready")

    def test_ownership_recovery_preserves_source_binding_and_retry_generation(self) -> None:
        root = self.make_git_root(with_task=True)
        self.addCleanup(shutil.rmtree, root)
        request = self.make_request(root, self.make_rollout())
        written = self.run_cli(root, "write", "--request", str(request), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        core_before = (root / relative).read_bytes()
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        source_digest, target_digest = "c" * 64, "e" * 64
        for status in ("claiming", "recovery_required"):
            with self.subTest(status=status), mock.patch.dict(os.environ, {"FIXTURE_TARGET": "target"}):
                previous = {"status": status, "generation": 3, "target_session_id": "target", "continuity_digest": source_digest}
                claimed = {**previous, "status": "claimed", "target_continuity_digest": target_digest}
                with mock.patch.object(handoff, "_ownership_call", side_effect=[previous, claimed]) as transfer:
                    result = handoff.ownership_operation(root, "claim", relative, explicit=True, expected_generation=3, expected_continuity_digest=target_digest)
                    self.assertEqual(result["ownership"], claimed)
                    self.assertEqual(transfer.call_args.kwargs["expected_continuity_digest"], target_digest)
        for status in ("retiring", "recovery_required"):
            previous = {"status": status, "generation": 3, "source_session_id": "source", "continuity_digest": source_digest}
            retired = {**previous, "status": "ready"}
            with self.subTest(status=status), mock.patch.object(handoff, "_ownership_gate"), mock.patch.object(handoff, "_ownership_call", side_effect=[previous, retired]):
                self.assertEqual(handoff.ownership_operation(root, "retire", relative, explicit=True, expected_generation=3)["ownership"], retired)
        with self.assertRaisesRegex(handoff.ContractError, "valid expected"):
            handoff.ownership_operation(root, "claim", relative, explicit=True, expected_generation=3, expected_continuity_digest="invalid")
        self.assertEqual((root / relative).read_bytes(), core_before)

    def test_another_handoff_passes_the_current_generation_to_native_quiesce(self) -> None:
        root = self.make_git_root(with_task=True)
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        core_before = (root / relative).read_bytes()
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        native = {"status": "quiescing", "generation": 6, "source_session_id": "source"}
        with mock.patch.object(handoff, "_ownership_call", return_value=native) as transfer:
            result = handoff.ownership_operation(root, "quiesce", relative, explicit=True, expected_generation=5)
        self.assertEqual(result["ownership"], native)
        self.assertEqual(transfer.call_args.args[6], 5)
        self.assertTrue(transfer.call_args.kwargs["explicit"])
        self.assertFalse(transfer.call_args_list[0].kwargs["bind_package"])
        self.assertEqual((root / relative).read_bytes(), core_before)

    def test_reconcile_requires_authorization_and_refuses_pending_intent(self) -> None:
        root = self.make_git_root(with_task=True)
        self.addCleanup(shutil.rmtree, root)
        written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
        relative = self.handoff_path_from(written.stdout)
        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        with self.assertRaisesRegex(handoff.ContractError, "explicit-user-request"):
            handoff.ownership_reconcile(root, relative, explicit=False, expected_generation=2)
        with mock.patch.object(handoff, "_read_ownership_intent", return_value={"operation": "quiesce"}), \
                mock.patch.object(handoff, "_ownership_call") as transfer:
            with self.assertRaisesRegex(handoff.ContractError, "pending ownership"):
                handoff.ownership_reconcile(root, relative, explicit=True, expected_generation=2)
            transfer.assert_not_called()

    def test_quiesce_cli_accepts_current_generation_for_another_handoff(self) -> None:
        for generation in (None, 5):
            with self.subTest(generation=generation):
                root = self.make_git_root(with_task=True)
                self.addCleanup(shutil.rmtree, root)
                task_script = root / ".trellis/scripts/task.py"
                task_script.write_text(task_script.read_text().replace(
                    "    status, generation = states[op]\n",
                    "    status, generation = states[op]\n"
                    "    if op == 'quiesce':\n"
                    "        generation = int(args[args.index('--expected-generation') + 1]) + 1\n",
                ), encoding="utf-8")
                written = self.run_cli(root, "write", "--request", str(self.make_request(root)), "--explicit-user-request")
                self.assertEqual(written.returncode, 0, written.stderr)
                relative = self.handoff_path_from(written.stdout)
                self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
                arguments = [] if generation is None else ["--expected-generation", str(generation)]
                result = self.run_cli(root, "ownership", "quiesce", "--handoff", relative, *arguments, "--explicit-user-request")
                self.assertEqual(result.returncode, 0, result.stderr)
                ownership = json.loads(result.stdout)["ownership"]
                self.assertEqual(ownership["status"], "quiescing")
                self.assertEqual(ownership["generation"], (generation or 0) + 1)

    def test_ownership_adapter_keeps_core_immutable_and_records_distinct_receipts(self) -> None:
        root = self.make_git_root(with_task=True)
        self.addCleanup(shutil.rmtree, root)
        task_script = root / ".trellis/scripts/task.py"
        task_script.write_text(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "target = os.environ.get('TRELLIS_CONTEXT_ID') == 'target'\n"
            "task = None if target else {'id': 'fixture-task', 'dir': '.trellis/tasks/demo', 'status': 'in_progress'}\n"
            "if args == ['current', '--json']:\n"
            "    print(json.dumps({'current_task': task, 'source': 'session:' + ('target' if target else 'source'), 'session_source': 'session:' + ('target' if target else 'source')}))\n"
            "elif args and args[0] == 'continuity':\n"
            "    current = {'task': {'id': 'fixture-task', 'path': '.trellis/tasks/demo', 'status': 'in_progress'}, 'phase': {'current_phase_id': None, 'task_route_revision': None, 'input_revision': None, 'phases': []}, 'evidence_digest': '" + "0" * 64 + "', 'git': {'head': '" + "1" * 40 + "', 'branch': 'main', 'clean': True, 'status_digest': '" + "2" * 64 + "'}}\n"
            "    print(json.dumps({'status': 'ready', 'source_digest': '" + "c" * 64 + "', 'captured_source_digest': '" + "c" * 64 + "', 'current': current}))\n"
            "elif args and args[0] == 'transfer':\n"
            "    op = args[1]\n"
            "    task_ref = args[args.index('--task-path') + 1]\n"
            "    task_path = Path('.trellis/tasks/in_progress/demo') if task_ref == 'demo' else Path(task_ref)\n"
            "    if not task_path.is_dir():\n"
            "        print(json.dumps({'code': 'TASK_TRANSFER_WITHHELD', 'reason': 'task path is unavailable'}))\n"
            "        raise SystemExit(1)\n"
            "    with open('.trellis/.runtime/ownership-args.jsonl', 'a', encoding='utf-8') as handle:\n"
            "        handle.write(json.dumps(args) + '\\n')\n"
            "    if op == 'status':\n"
            "        try:\n"
            "            status = open('.trellis/.runtime/ownership-status').read()\n"
            "        except FileNotFoundError:\n"
            "            status = 'ready'\n"
            "        print(json.dumps({'status': status, 'generation': 5 if status == 'consumed' else 3, 'package_digest': args[args.index('--package-digest') + 1] if '--package-digest' in args else None, 'continuity_digest': '" + "c" * 64 + "'}))\n"
            "        raise SystemExit(0)\n"
            "    generations = {'quiesce': 1, 'seal': 2, 'retire': 3, 'claim': 4, 'consume': 5, 'release': 1}\n"
            "    statuses = {'quiesce': 'quiescing', 'seal': 'sealed', 'retire': 'ready', 'claim': 'claimed', 'consume': 'consumed', 'release': 'released'}\n"
            "    if op == 'claim' and args[args.index('--expected-generation') + 1] != '3':\n"
            "        print(json.dumps({'code': 'TASK_TRANSFER_STALE_GENERATION', 'reason': 'fixture rejected stale claim'}))\n"
            "        raise SystemExit(1)\n"
            "    open('.trellis/.runtime/ownership-status', 'w').write(statuses[op])\n"
            "    print(json.dumps({'status': statuses[op], 'generation': generations[op], 'package_digest': args[args.index('--package-digest') + 1], 'continuity_digest': '" + "c" * 64 + "'}))\n"
            "else:\n"
            "    raise SystemExit(2)\n",
            encoding="utf-8",
        )
        rollout = self.make_rollout()
        request = self.make_request(root, rollout)
        written = self.run_cli(root, "write", "--request", str(request), "--explicit-user-request")
        self.assertEqual(written.returncode, 0, written.stderr)
        relative = self.handoff_path_from(written.stdout)
        before = (root / relative).read_bytes()
        handoff_id = Path(relative).parts[-2]

        self.assertEqual(self.run_cli(root, "prepare", "--handoff", relative, "--mode", "core_only").returncode, 0)
        observation = root / ".trellis/.runtime/observation.json"
        observation.parent.mkdir(parents=True, exist_ok=True)
        observation.write_text(json.dumps({
            "availability": "available",
            "boundary": {"status": "unsealed", "proof_ref": None},
            "source_session": {"status": "verified", "identity": "session:source"},
            "capsule": {"status": "verified", "proof_ref": "capsule-proof"},
            "task": {"status": "incomplete", "completion_artifact": None},
            "memory": {"status": "unverified", "proof_ref": None},
        }), encoding="utf-8")
        self.assertEqual(self.run_cli(root, "finalize", "--handoff", relative, "--observation", str(observation.relative_to(root))).returncode, 0)
        self.assertNotEqual(self.run_cli(root, "status", "--handoff", relative).returncode, 0)
        self.assertEqual(handoff.ownership_operation(root, "quiesce", relative, explicit=True)["ownership"]["status"], "quiescing")
        self.assertEqual(handoff.ownership_operation(root, "seal", relative, explicit=True, expected_generation=1)["ownership"]["status"], "sealed")
        self.assertNotEqual(self.run_cli(root, "status", "--handoff", relative).returncode, 0)
        self.assertEqual(handoff.ownership_operation(root, "retire", relative, explicit=True, expected_generation=2)["ownership"]["generation"], 3)
        self.assertEqual(self.run_cli(root, "status", "--handoff", relative).returncode, 0)

        os.environ["TRELLIS_CONTEXT_ID"] = "target"
        self.addCleanup(os.environ.pop, "TRELLIS_CONTEXT_ID", None)
        inspected = self.run_cli(root, "ownership", "status", "--handoff", relative, "--include-current")
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        calls = [json.loads(line) for line in (root / ".trellis/.runtime/ownership-args.jsonl").read_text().splitlines()]
        self.assertIn("--include-current", calls[-1])
        claim = self.run_cli(root, "ownership", "claim", "--handoff", relative, "--expected-generation", "3", "--expected-continuity-digest", "c" * 64, "--explicit-user-request")
        self.assertEqual(claim.returncode, 0, claim.stderr)
        claimed = json.loads(claim.stdout)
        self.assertEqual(claimed["ownership"]["status"], "claimed")
        calls = [json.loads(line) for line in (root / ".trellis/.runtime/ownership-args.jsonl").read_text().splitlines()]
        claim_args = next(args for args in calls if args[1] == "claim")
        self.assertEqual(claim_args[claim_args.index("--expected-continuity-digest") + 1], "c" * 64)
        self.assertEqual(claim_args[claim_args.index("--task-path") + 1], ".trellis/tasks/demo")
        with self.assertRaises(handoff.ContractError):
            handoff.ownership_operation(root, "claim", relative, explicit=True, expected_generation=2)
        self.assertEqual(handoff.ownership_operation(root, "consume", relative, explicit=True, expected_generation=4)["ownership"]["status"], "consumed")
        migrated = root / ".trellis/tasks/in_progress/demo"
        migrated.parent.mkdir()
        (root / ".trellis/tasks/demo").rename(migrated)
        self.assertEqual(handoff.ownership_operation(root, "status", relative, explicit=False)["ownership"]["status"], "consumed")
        self.assertEqual(handoff.lifecycle_status(root, relative)["status"], "ready")
        calls = [json.loads(line) for line in (root / ".trellis/.runtime/ownership-args.jsonl").read_text().splitlines()]
        self.assertEqual(calls[-1][calls[-1].index("--task-path") + 1], "demo")
        self.assertEqual((root / relative).read_bytes(), before)
        events = handoff._lifecycle_path(root, handoff_id).read_text(encoding="utf-8").splitlines()
        self.assertEqual(sum('"event_type": "ownership_claim"' in line for line in events), 1)


if __name__ == "__main__":
    unittest.main()
