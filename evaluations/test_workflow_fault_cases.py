import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import run_codex_cases as driver
import workflow_fault_cases as workflow
from workflow_budget import WorkflowBudget


class WorkflowFaultCasesTests(unittest.TestCase):
    def test_four_arm_run_rejects_legacy_limit_or_missing_final_slot_before_auth(self):
        from workflow_budget import BudgetError
        for missing in ("absent", "limit", "slot"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = root / "home"
                (home / ".codex").mkdir(parents=True)
                (home / ".codex/config.toml").write_text('model_reasoning_effort = "high"\n')
                output = root / "run"
                output.mkdir(mode=0o700)
                collector = "b" * 64
                budget = WorkflowBudget(output, collector if missing == "limit" else "a" * 64)
                if missing == "slot":
                    budget.extend(collector, 192, "fixture/approval.md",
                                  expected_sessions=0, expected_requests=0)
                    budget = WorkflowBudget(output, collector)
                if missing != "absent":
                    budget.reserve_session("installed:codex")
                if missing == "limit":
                    budget.reserve_session("installed:paseo")
                before = budget.path.read_bytes() if budget.path.exists() else None
                public = {"name": "fixture", "model": "fixture", "reasoning_effort": "high"}
                case = {"suite": "workflow-continuation", "prompt": "fixture",
                        "continuations": [{"suite": "workflow-continuation", "prompt": "next"}] * 3}
                manifest = {"schema": 2, "provider": public, "binary": {"path": "/unused"},
                            "profiles": {"B0": {"cases": {"T1": {}}}}}
                fixture = {"home": str(home), "workspace": str(root), "frozen": {},
                           "case": case, "continuation": {}}
                with patch.object(workflow, "load_manifest", return_value=(manifest, collector)), \
                        patch.object(workflow, "profile_case", return_value=(fixture, {})), \
                        patch.object(workflow, "provider_identity", return_value=(public, {})), \
                        patch.object(workflow.app_server_cases, "_workflow_transport",
                                     return_value={"model": "fixture", "provider": "fixture"}), \
                        patch.object(workflow, "owner_key") as auth:
                    with self.assertRaisesRegex(BudgetError, "continuation_budget_not_initialized"):
                        workflow.main(["--manifest", "/unused", "--output-dir", str(output),
                            "--provider-home", "/unused", "--phase", "B0", "--case", "T1"])
                auth.assert_not_called()
                self.assertEqual(budget.path.read_bytes() if budget.path.exists() else None, before)

    def test_continuation_initialization_repairs_only_missing_slots_after_interruption(self):
        from workflow_budget import BudgetError
        manifest = {"schema": 2, "approval_ref": "fixture/approval.md"}
        original = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        collector = "b" * 64
        for partial in ("empty-base", "extended", "one-slot", "no-capacity"):
            with self.subTest(partial=partial), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                budget = WorkflowBudget(root, original)
                budget.snapshot()
                if partial != "empty-base":
                    budget.extend(collector, 192, manifest["approval_ref"],
                                  expected_sessions=0, expected_requests=0)
                    budget = WorkflowBudget(root, collector)
                    used = budget.reserve_session("installed:codex" if partial == "one-slot" else "used:fixture")
                    budget.reserve_request(used, "responses")
                    if partial == "no-capacity":
                        for number in range(15):
                            budget.reserve_session("used:" + str(number))
                before = budget.snapshot()
                argv = ["--manifest", "/unused-manifest", "--output-dir", directory,
                        "--provider-home", "/unused-provider", "--initialize-request-limit", "192"]
                with patch.object(workflow, "load_manifest", return_value=(manifest, collector)), \
                        patch.object(workflow, "owner_key") as auth, \
                        patch.object(workflow, "provider_identity") as provider:
                    if partial == "no-capacity":
                        with self.assertRaisesRegex(BudgetError, "session_budget"):
                            workflow.main(argv)
                    else:
                        workflow.main(argv)
                auth.assert_not_called()
                provider.assert_not_called()
                after = WorkflowBudget(root, collector).snapshot()
                self.assertEqual(after["sessions"][:len(before["sessions"])], before["sessions"])
                self.assertEqual(after["requests"], before["requests"])
                self.assertEqual(WorkflowBudget.request_limit(after), 192)
                if partial == "no-capacity":
                    self.assertEqual(after, before)
                else:
                    for label in ("installed:codex", "installed:paseo"):
                        self.assertEqual(sum(row["label"] == label for row in after["sessions"]), 1)

    def continuation_manifest(self):
        binary = Path(shutil.which("codex")).resolve()
        profiles = {}
        for arm in sorted(workflow.ARMS):
            sources = {key: ("a" if arm == "B0" else "b") * 40
                       for key in workflow.COMPONENTS | {"gpt-with-taste"}}
            profiles[arm] = {"sources": sources, "cases": {
                name: {"continuation": {"arm": arm, "native_leaf": name == "T2",
                     "taste_ref": sources["gpt-with-taste"] if arm in {"B2", "B3"} else None,
                     "ponytail_ref": "c" * 40}} for name in workflow.SEQUENCES}}
        return {"schema": 2, "provider": {}, "approval_ref": "root/decisions.md@D13",
                "binary": {"path": str(binary), "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                           "version": "0.172.0", "companions": {"codex-code-mode-host": {
                               "path": str(binary.with_name("codex-code-mode-host")),
                               "sha256": hashlib.sha256(binary.with_name("codex-code-mode-host").read_bytes()).hexdigest()}}},
                "profiles": profiles}

    def test_continuation_manifest_fixes_four_arms_sources_pony_and_native_leaf_allocation(self):
        import copy
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            original = self.continuation_manifest()
            path.write_text(json.dumps(original))
            path.chmod(0o600)
            workflow.load_manifest(path)
            for field in ("workflow", "pony", "leaf", "taste", "coverage", "same-baseline"):
                value = copy.deepcopy(original)
                if field == "workflow":
                    value["profiles"]["B3"]["sources"]["Trellis"] = "d" * 40
                elif field == "pony":
                    value["profiles"]["B3"]["cases"]["T1"]["continuation"]["ponytail_ref"] = "d" * 40
                elif field == "leaf":
                    value["profiles"]["B2"]["cases"]["T2"]["continuation"]["native_leaf"] = False
                elif field == "taste":
                    value["profiles"]["B0"]["cases"]["T1"]["continuation"]["taste_ref"] = "d" * 40
                elif field == "coverage":
                    del value["profiles"]["B1"]["cases"]["T2"]
                else:
                    value["profiles"]["B0"]["sources"] = value["profiles"]["B1"]["sources"].copy()
                path.write_text(json.dumps(value))
                with self.subTest(field=field), self.assertRaises(ValueError):
                    workflow.load_manifest(path)

    def test_continuation_budget_initializes_real_192_limit_and_reserves_final_entries_without_auth(self):
        from workflow_budget import BudgetError
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "manifest.json"
            path.write_text(json.dumps(self.continuation_manifest()))
            path.chmod(0o600)
            argv = ["--manifest", str(path), "--output-dir", str(root / "run"),
                    "--provider-home", "/unused-provider", "--initialize-request-limit", "192"]
            with patch.object(workflow, "owner_key") as auth, patch.object(workflow, "provider_identity") as provider:
                workflow.main(argv)
            auth.assert_not_called()
            provider.assert_not_called()
            _, digest = workflow.load_manifest(path)
            budget = WorkflowBudget(root / "run", digest)
            state = budget.snapshot()
            self.assertEqual(budget.request_limit(state), 192)
            self.assertEqual([row["label"] for row in state["sessions"]], ["installed:codex", "installed:paseo"])
            self.assertEqual(state["requests"], [])
            for _ in range(192):
                budget.reserve_request(state["sessions"][0]["id"], "responses")
            with self.assertRaisesRegex(BudgetError, "request_budget_exhausted"):
                budget.reserve_request(state["sessions"][0]["id"], "compact")
            before = budget.path.read_bytes()
            with self.assertRaisesRegex(BudgetError, "already_initialized"):
                workflow.main(argv)
            self.assertEqual(budget.path.read_bytes(), before)

    def test_native_extension_checks_old_collector_and_counts_without_reading_provider_auth(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous = root / "previous"
            previous.mkdir()
            for name in workflow.COLLECTOR_FILES:
                shutil.copyfile(Path(workflow.__file__).with_name(name), previous / name)
            with (previous / "workflow_budget.py").open("a") as stream:
                stream.write("\n# Distinct immutable previous collector fixture.\n")
            binary = Path(shutil.which("codex")).resolve()
            profile = {"sources": {key: "a" * 40 for key in workflow.COMPONENTS},
                       "cases": {key: {} for key in workflow.FIXTURES}}
            manifest = {"schema": 1, "provider": {}, "binary": {
                "path": str(binary), "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(), "version": "0.172.0"},
                "profiles": {"before": profile, "after": profile}}
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest))
            path.chmod(0o600)
            _, original_digest = workflow.load_manifest(path, collector_root=previous)
            _, current_digest = workflow.load_manifest(path)
            output = root / "results"
            output.mkdir(mode=0o700)
            budget = WorkflowBudget(output, original_digest)
            session = budget.reserve_session("before:P1")
            budget.reserve_request(session, "responses")
            with patch.object(workflow, "provider_identity") as provider:
                workflow.main(["--manifest", str(path), "--output-dir", str(output),
                    "--provider-home", str(root / "no-provider-access"), "--extend-request-limit", "160",
                    "--previous-collector-root", str(previous), "--approval-ref", "execution.md",
                    "--expected-sessions", "1", "--expected-requests", "1"])
            provider.assert_not_called()
            state = WorkflowBudget(output, current_digest).snapshot()
            self.assertEqual(state["suite_digest"], original_digest)
            self.assertEqual(state["extension"]["request_limit"], 160)
            self.assertEqual(len(state["requests"]), 1)

    def test_suite_dispatch_never_loads_legacy_provider_overrides(self):
        with patch("sys.argv", ["run_codex_cases.py", "--suite", "workflow-fault", "--manifest", "fixture"]), \
                patch.object(workflow, "main", return_value=0) as main, \
                patch.object(driver, "provider_options") as provider:
            driver.main()
        main.assert_called_once_with(["--manifest", "fixture"])
        provider.assert_not_called()

    def test_manifest_binds_both_complete_profiles_collector_and_exact_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            binary = Path(shutil.which("codex")).resolve()
            with binary.open("rb") as stream:
                binary_sha = hashlib.file_digest(stream, "sha256").hexdigest()
            profile = {"sources": {key: "a" * 40 for key in workflow.COMPONENTS},
                       "cases": {key: {} for key in workflow.FIXTURES}}
            manifest = {"schema": 1, "provider": {}, "binary": {
                "path": str(binary), "sha256": binary_sha, "version": "0.172.0"},
                "profiles": {"before": profile, "after": profile}}
            path.write_text(json.dumps(manifest))
            path.chmod(0o600)
            _, first = workflow.load_manifest(path)
            path.write_text(json.dumps(manifest, indent=4))
            self.assertEqual(workflow.load_manifest(path)[1], first)
            manifest["profiles"]["after"]["sources"]["Trellis"] = "b" * 40
            path.write_text(json.dumps(manifest))
            self.assertNotEqual(workflow.load_manifest(path)[1], first)
            manifest["binary"]["sha256"] = "c" * 64
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "binary_changed"):
                workflow.load_manifest(path)

    def test_frozen_assets_bind_content_executable_bits_and_native_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "fixture"
            target.write_text("synthetic")
            digest = workflow.asset_digest(root)
            target.chmod(0o700)
            self.assertNotEqual(workflow.asset_digest(root), digest)
            digest = workflow.asset_digest(root)
            (root / "entry").symlink_to(target)
            self.assertNotEqual(workflow.asset_digest(root), digest)
            duplicate = root / "duplicate.json"
            duplicate.write_text('{"duplicate":1,"duplicate":2}')
            duplicate.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                workflow._json(duplicate)

    def test_external_owner_key_is_private_bounded_and_never_forwarded_as_a_client_override(self):
        with tempfile.TemporaryDirectory() as directory:
            owner = Path(directory) / "owner"
            owner.write_text("#!/bin/sh\nprintf '%s\\n' synthetic-outside-owner\n")
            owner.chmod(0o700)
            auth = {"command": str(owner), "args": []}
            self.assertEqual(workflow.owner_key(auth), "synthetic-outside-owner")
            for command in ("printf 'embedded\\nnewline\\n'", "head -c 5000 /dev/zero", "exit 4"):
                owner.write_text("#!/bin/sh\n" + command + "\n")
                with self.assertRaises(ValueError):
                    workflow.owner_key(auth)
            owner.write_text("#!/bin/sh\nsleep 10\n")
            with patch.object(workflow, "AUTH_TIMEOUT_SECONDS", 0.05), \
                    patch.object(driver, "stop_process", wraps=driver.stop_process) as stop:
                with self.assertRaisesRegex(TimeoutError, "auth_timeout"):
                    workflow.owner_key(auth)
                stop.assert_called_once()
                self.assertIsNotNone(stop.call_args.args[0].poll())


if __name__ == "__main__":
    unittest.main()
