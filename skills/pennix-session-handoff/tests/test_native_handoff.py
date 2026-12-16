"""Formal consumer against a pinned native producer, in a private fixture."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import unittest

import test_handoff as fixtures

SKILL = Path(__file__).resolve().parents[1]
TRELLIS = SKILL.parents[1].parent / "Trellis"
TRELLIS_FIXTURE_COMMIT = "17d60801e001840f6a2b2451ece7c9dad40831ea"


@unittest.skipUnless((TRELLIS / ".git").exists(), "pinned native producer checkout is unavailable")
class NativeHandoffTests(unittest.TestCase):
    def test_formal_package_retire_admit_claim_consume_and_missing_owner_fence(self):
        helper = fixtures.HandoffTests()
        self.addCleanup(helper.doCleanups)
        root = helper.make_git_root()
        self.addCleanup(shutil.rmtree, root)
        source = "packages/cli/src/templates/trellis/scripts"
        archive = subprocess.run(["git", "-C", str(TRELLIS), "archive", TRELLIS_FIXTURE_COMMIT, source],
                                 check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            for member in bundle.getmembers():
                if member.isfile():
                    destination = root / ".trellis/scripts" / Path(member.name).relative_to(source)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(bundle.extractfile(member).read())
        (root / ".gitignore").write_text(".trellis/.runtime/\n.trellis/session-handoffs/\n__pycache__/\n")
        (root / ".trellis/.developer").write_text("username=fixture\n")
        task = root / ".trellis/tasks/in_progress/demo"
        task.mkdir(parents=True)
        (task / "prd.md").write_text("# Synthetic requirements\n")
        (task / "task.json").write_text(json.dumps({
            "id": "fixture-task", "name": "demo", "title": "Synthetic handoff",
            "status": "in_progress", "creator": "fixture", "assignee": "fixture",
            "createdAt": "2026-12-06", "meta": {}, "subtasks": [], "children": [],
        }))
        # Only child processes using this synthetic repository get fixture identities.
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith(("TRELLIS_", "PASEO_"))
                       and key not in {"CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID"}}
        environment.update(TRELLIS_CONTEXT_ID="s01-source", PYTHONDONTWRITEBYTECODE="1",
                           LANG="C", LC_ALL="C")

        def native(*args):
            return subprocess.run([sys.executable, ".trellis/scripts/task.py", *args],
                                  cwd=root, env=environment, text=True, capture_output=True)

        def handoff(*args, ok=True):
            result = subprocess.run([sys.executable, str(SKILL / "scripts/handoff.py"),
                "--project-root", str(root), *args], cwd=root, env=environment,
                text=True, capture_output=True)
            if ok:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            else:
                self.assertNotEqual(result.returncode, 0, result.stdout)
            return json.loads(result.stdout)

        started = native("start", str(task.relative_to(root)))
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "native fixture"], check=True)
        captured = native("continuity", "capture", "--expected-source-digest", "absent")
        self.assertEqual(captured.returncode, 0, captured.stdout + captured.stderr)
        request = helper.make_request(root)
        package = handoff("write", "--request", str(request), "--explicit-user-request")["handoff_path"]
        core_before = (root / package).read_bytes()
        handoff("validate", "--handoff", package)
        prompt = subprocess.run([sys.executable, str(SKILL / "scripts/render_handoff_prompt.py"),
            "--project-root", str(root), "--handoff", package], env=environment,
            cwd=root, text=True, capture_output=True)
        self.assertEqual(prompt.returncode, 2, prompt.stdout + prompt.stderr)
        self.assertEqual(prompt.stdout, "")
        self.assertIn("未就绪: absent", prompt.stderr)
        handoff("prepare", "--handoff", package, "--mode", "core_only")

        def ownership(operation, generation=None, ok=True):
            args = ["ownership", operation, "--handoff", package]
            if generation is not None:
                args.extend(["--expected-generation", str(generation)])
            if operation != "status":
                args.append("--explicit-user-request")
            return handoff(*args, ok=ok)

        self.assertEqual(ownership("quiesce")["ownership"]["generation"], 1)
        owner = next((root / ".trellis/.runtime/task-ownership").glob("*.json"))
        original_owner = owner.read_bytes()
        owner.unlink()
        held = ownership("status", ok=False)
        self.assertIn("TASK_TRANSFER_WITHHELD", held["reason"])
        self.assertTrue(list((root / ".trellis/.runtime/task-ownership-fences").glob("*.json")))
        handoff("status", "--handoff", package, ok=False)
        owner.write_bytes(original_owner)
        self.assertEqual(ownership("seal", 1)["ownership"]["generation"], 2)
        self.assertEqual(handoff("status", "--handoff", package, ok=False)["status"], "pending")

        environment["TRELLIS_CONTEXT_ID"] = "s01-target"
        current = json.loads(native("current", "--json").stdout)
        target_source = current["session_source"]
        attestation = root / ".trellis/.runtime/attestation.json"
        prompt_sha256 = handoff("read", "--handoff", package, "--view", "prompt")["prompt_sha256"]
        attestation.write_text(json.dumps({
            "target_source": target_source, "core_view_read": True, "prompt_read": True,
            "prompt_sha256": prompt_sha256,
            "trellis_started": True, "facts_reconciled": True, "history_read": "none",
            "history_refs": [], "action_authorized": False, "task_disposition": "incomplete",
            "task_path": ".trellis/tasks/in_progress/demo",
        }))
        admission = ["admit", "--handoff", package, "--attestation", str(attestation.relative_to(root))]
        self.assertEqual(handoff(*admission)["status"], "pending")
        ownership("claim", 2, ok=False)
        environment["TRELLIS_CONTEXT_ID"] = "s01-source"
        self.assertEqual(ownership("retire", 2)["ownership"]["generation"], 3)
        self.assertIsNone(json.loads(native("current", "--json").stdout)["current_task"])
        self.assertEqual(handoff("status", "--handoff", package)["status"], "ready")

        environment["TRELLIS_CONTEXT_ID"] = "s01-target"
        for view in ("core", "prompt"):
            offset, pages = 0, []
            while True:
                page = handoff("read", "--handoff", package, "--view", view,
                               "--offset", str(offset), "--length", "257")
                self.assertEqual(page["offset"], offset)
                if view == "prompt":
                    self.assertEqual(page["prompt_sha256"], prompt_sha256)
                pages.append(page["text"])
                offset = page["next_offset"]
                if page["complete"]:
                    self.assertEqual(len("".join(pages)), page["total_chars"])
                    break
            self.assertGreater(len(pages), 1)
        self.assertEqual(handoff(*admission)["status"], "recorded")
        claimed = ownership("claim", 3)["ownership"]
        self.assertEqual(claimed["generation"], 4)
        self.assertEqual("session:" + claimed["target_session_id"], target_source)
        consumed = ownership("consume", 4)["ownership"]
        self.assertEqual(consumed["generation"], 5)
        self.assertEqual(consumed["package_id"], Path(package).parent.name)
        self.assertEqual(consumed["continuity_digest"], json.loads(captured.stdout)["source_digest"])
        ownership("consume", 4, ok=False)
        self.assertEqual(json.loads(native("current", "--json").stdout)["current_task"]["id"], "fixture-task")
        self.assertEqual((root / package).read_bytes(), core_before)

        # A consumed target must be able to create a different package at generation 5.
        package = handoff("write", "--request", str(helper.make_request(root)),
                          "--explicit-user-request")["handoff_path"]
        handoff("prepare", "--handoff", package, "--mode", "core_only")
        ownership("quiesce", 4, ok=False)
        self.assertEqual(ownership("quiesce", 5)["ownership"]["generation"], 6)
        self.assertEqual(ownership("seal", 6)["ownership"]["generation"], 7)
        self.assertEqual(ownership("retire", 7)["ownership"]["generation"], 8)
        prompt = subprocess.run([sys.executable, str(SKILL / "scripts/render_handoff_prompt.py"),
            "--project-root", str(root), "--handoff", package], env=environment,
            cwd=root, text=True, capture_output=True)
        self.assertEqual(prompt.returncode, 0, prompt.stdout + prompt.stderr)
        environment["TRELLIS_CONTEXT_ID"] = "s01-next-target"
        current = json.loads(native("current", "--json").stdout)
        value = json.loads(attestation.read_text())
        value["target_source"] = current["session_source"]
        value["prompt_sha256"] = handoff("read", "--handoff", package, "--view", "prompt")["prompt_sha256"]
        attestation.write_text(json.dumps(value))
        admission = ["admit", "--handoff", package, "--attestation", str(attestation.relative_to(root))]
        handoff(*admission)
        self.assertEqual(ownership("claim", 8)["ownership"]["generation"], 9)
        self.assertEqual(ownership("consume", 9)["ownership"]["generation"], 10)

        # Reproduce both WSLs: native progressed, but the adapter has no quiesce receipt.
        package = handoff("write", "--request", str(helper.make_request(root)),
                          "--explicit-user-request")["handoff_path"]
        handoff("prepare", "--handoff", package, "--mode", "core_only")
        immutable = (root / package).read_bytes()
        core = json.loads(immutable)
        package_id = core["handoff_id"]
        package_digest = fixtures.handoff._ownership_core_digest(root / package).removeprefix("sha256:")
        binding = ["--task-id", "fixture-task", "--task-path", str(task.relative_to(root)),
                   "--package-id", package_id, "--package-digest", package_digest]
        for operation, generation in (("quiesce", 10), ("seal", 11)):
            result = native("transfer", operation, *binding, "--expected-generation",
                            str(generation), "--explicit-user-request")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(handoff("status", "--handoff", package, ok=False)["status"], "pending")
        receipt = root / ".trellis/session-handoffs" / package_id / "lifecycle.jsonl"
        before_receipt = receipt.read_bytes()
        ownership("reconcile", 11, ok=False)
        self.assertEqual(receipt.read_bytes(), before_receipt)
        requirements = task / "prd.md"
        before_requirements = requirements.read_bytes()
        requirements.write_text("# Changed source\n")
        ownership("reconcile", 12, ok=False)
        self.assertEqual(receipt.read_bytes(), before_receipt)
        requirements.write_bytes(before_requirements)
        reconciled = ownership("reconcile", 12)
        self.assertEqual(reconciled["ownership"]["status"], "sealed")
        self.assertEqual(reconciled["ownership"]["generation"], 12)
        after_receipt = receipt.read_bytes()
        self.assertEqual(ownership("reconcile", 12)["lifecycle"]["status"], "idempotent")
        self.assertEqual(receipt.read_bytes(), after_receipt)
        self.assertEqual(handoff("status", "--handoff", package, ok=False)["status"], "pending")
        self.assertEqual(ownership("retire", 12)["ownership"]["generation"], 13)
        self.assertEqual(ownership("reconcile", 13)["ownership"]["status"], "ready")
        self.assertEqual(handoff("status", "--handoff", package)["status"], "ready")
        events = [json.loads(line) for line in receipt.read_text().splitlines()]
        self.assertNotIn("ownership_quiesce", [event["event_type"] for event in events])
        self.assertIn("ownership_reconciled", [event["event_type"] for event in events])
        self.assertEqual((root / package).read_bytes(), immutable)
        self.assertIsNone(json.loads(native("current", "--json").stdout)["current_task"])


if __name__ == "__main__":
    unittest.main()
