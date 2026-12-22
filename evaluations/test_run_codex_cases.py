import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import run_codex_cases as runner
import app_server_cases


class EvaluationDriverTests(unittest.TestCase):
    def test_runner_failure_exit_skip_and_explicit_retry_preserve_attempts(self):
        import sys
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = {"id": "fixture", "prompt": "read fixture"}
            argv = ["run_codex_cases.py", "--phase", "after", "--output-dir", directory,
                    "--codex-home", str(root / "home"), "--collection-commit", "a" * 40,
                    "--provider-home", str(root / "provider"), "--case", "fixture"]
            status = "native_failure"
            def collect(_case, _workspace, trace, error, *_args):
                trace.write_text("")
                error.write_text("synthetic native failure")
                return status
            with patch.object(sys, "argv", argv), \
                    patch.object(runner, "evaluation_sources", return_value={}), \
                    patch.object(runner, "provider_options", return_value=()), \
                    patch.object(runner, "load_cases", return_value=({"cases": [case]}, "fixture")), \
                    patch.object(runner, "collect", side_effect=collect) as run:
                self.assertEqual(runner.main(), 1)
                first = (root / "001-after-fixture.summary.json").read_bytes()
                self.assertEqual(json.loads(first)["native_status"], "native_failure")
                self.assertEqual(runner.main(), 1)
                self.assertEqual(run.call_count, 1)
                argv.append("--retry")
                self.assertEqual(runner.main(), 1)
                self.assertEqual(run.call_count, 2)
                self.assertEqual((root / "001-after-fixture.summary.json").read_bytes(), first)
                self.assertTrue((root / "002-after-fixture.summary.json").is_file())
                self.assertEqual(len(json.loads((root / "budget.json").read_text())["attempts"]), 2)
                status = "completed"
                self.assertEqual(runner.main(), 0)
                argv.pop()
                self.assertEqual(runner.main(), 0)
                self.assertEqual(run.call_count, 3)
                self.assertEqual((root / "001-after-fixture.summary.json").read_bytes(), first)

    def test_target_turn_metrics_exclude_leaf_old_and_compaction_turns(self):
        events = []
        for thread, turn in (("leaf", "leaf-turn"), ("parent", "old"),
                             ("parent", "compact"), ("parent", "active")):
            for item in ("commandExecution", "mcpToolCall"):
                events.append({"method": "item/completed", "params": {
                    "threadId": thread, "turnId": turn, "item": {"type": item}}})
            events.append({"method": "turn/completed", "params": {
                "threadId": thread, "turn": {"id": turn, "status": "completed"}}})
        events.extend([
            {"method": "item/completed", "params": {"threadId": "parent",
                "turnId": "compact", "item": {"type": "contextCompaction"}}},
            {"method": "item/tool/requestUserInput", "params": {
                "threadId": "leaf", "turnId": "leaf-turn", "isBlocking": True}},
        ])
        result = app_server_cases.observe(events, "parent", "active")
        self.assertEqual(result["command_items"], 1)
        self.assertEqual(result["mcp_items"], 1)
        self.assertEqual(result["completed_turns"], 1)
        self.assertEqual(result["host_blocking_requests"], 0)
        self.assertTrue(result["compaction_observed"])
        self.assertFalse(result["turn_failed"])
        protection = app_server_cases.observe([
            {"method": "hook/completed", "params": {"run": {"status": "failed"}}},
            {"method": "hook/completed", "params": {"threadId": "leaf",
                "turnId": "leaf-turn", "run": {"status": "failed"}}},
        ], "parent", "active")
        self.assertEqual(protection["hook_failures"], 1)

    def test_interrupt_ack_requires_the_target_interrupted_terminal(self):
        for terminal in ("completed", "interrupted", "failed", None, "not-triggered"):
            with self.subTest(terminal=terminal), tempfile.TemporaryDirectory() as directory:
                app = Mock()
                app.events = []
                app.rpc.side_effect = [{}, {"data": []},
                    {"thread": {"id": "parent", "path": "/unused"}},
                    {"turn": {"id": "active"}}, {}]
                events = [{"method": "item/started", "params": {
                    "threadId": "parent", "turnId": "active",
                    "item": {"type": "commandExecution"}}}]
                if terminal == "not-triggered":
                    events.clear()
                if terminal:
                    events.append({"method": "turn/completed", "params": {
                        "threadId": "parent", "turn": {"id": "active",
                            "status": "completed" if terminal == "not-triggered" else terminal}}})
                def next_event(_deadline):
                    if not events:
                        raise TimeoutError("synthetic missing terminal")
                    event = events.pop(0)
                    app.events.append(event)
                    return event
                app.next.side_effect = next_event
                root = Path(directory)
                with patch.object(app_server_cases, "AppServer", return_value=app), \
                        patch.object(app_server_cases, "_workflow_transport", return_value=None), \
                        patch.object(app_server_cases, "question_tools", return_value={}), \
                        patch.object(app_server_cases, "execution_identity", return_value={}):
                    status, _, observed = app_server_cases.collect(
                        {"suite": "workflow-fault", "prompt": "fixture", "interrupt_after_command": True},
                        root, root / "trace", root / "errors", root, (), isolation={})
                self.assertEqual(status, {"completed": "functional_failure",
                    "not-triggered": "functional_failure", "interrupted": "interrupted"}.get(terminal, "native_failure"))
                self.assertEqual(observed["interrupt_requested"], terminal != "not-triggered")
                self.assertEqual(observed["interrupt_observed"], terminal == "interrupted")

    def test_extra_native_requests_reserve_budget_before_execution(self):
        observed = []
        app_server_cases.reserve_extra_turn(lambda kind: observed.append(kind) or 7, "question-answer")
        self.assertEqual(["question-answer"], observed)
        for reserve in [None, lambda kind: None]:
            with self.assertRaisesRegex(ValueError, "native_interaction_requires_budget"):
                app_server_cases.reserve_extra_turn(reserve, "compact")

    def test_workflow_fault_capabilities_remain_fixture_local_and_networkless(self):
        with tempfile.TemporaryDirectory() as directory:
            case = {"suite": "workflow-fault", "capabilities": ["fixture_write", "fixture_task"],
                    "prompt": "Complete the synthetic authorized task."}
            policy = runner.case_policy(case, Path(directory))
            self.assertFalse(policy["networkAccess"])
            self.assertEqual(policy["writableRoots"], [directory])
            self.assertIn("fixture", runner.case_prompt(case, Path(directory)))
            for capabilities in (["public_read"], ["fixture_task"]):
                with self.assertRaisesRegex(ValueError, "capabilities"):
                    runner.case_policy({**case, "capabilities": capabilities}, Path(directory))
            with self.assertRaisesRegex(ValueError, "capabilities"):
                runner.case_policy({"capabilities": ["fixture_task"]}, Path(directory))

    def test_workflow_fault_collection_refuses_unisolated_execution_before_starting_host(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app_server_cases, "AppServer") as app:
            root = Path(directory)
            status, thread, _ = app_server_cases.collect(
                {"suite": "workflow-fault", "prompt": "fixture"}, root, root / "trace",
                root / "errors", root / "home", ())
            self.assertEqual(status, "native_failure")
            self.assertIsNone(thread)
            app.assert_not_called()
            self.assertIn("workflow_fault_requires_isolated_runtime", (root / "errors").read_text())

    def summarize_items(self, *items):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            path.write_text("\n".join(json.dumps({"type": "item.completed", "item": item})
                                      for item in items))
            return runner.summarize(path, "completed")

    def test_first_failure_survives_a_successful_retry(self):
        wrong = "/home/test/.codex/skills/pennix-windsurf-code-search/SKILL.md"
        correct = "/home/test/.codex/skills/pennix-skills/pennix-windsurf-code-search/SKILL.md"
        summary = self.summarize_items(
            {"type": "command_execution", "command": f"cat {wrong}", "exit_code": 1,
             "aggregated_output": "No such file"},
            {"type": "command_execution", "command": f"cat {correct}", "exit_code": 0,
             "aggregated_output": "---\nname: pennix-windsurf-code-search\n---\n# Search"},
        )
        observations = summary["skill_path_observations"]
        self.assertEqual([wrong, correct], [x["path"] for x in observations])
        self.assertEqual(["failed", "read"], [x["outcome"] for x in observations])
        self.assertLess(observations[0]["event"], observations[1]["event"])
        self.assertEqual(["pennix-windsurf-code-search"], summary["skill_read_candidates"])
        self.assertEqual({"read": 1, "failed": 1, "unknown": 0}, summary["skill_read_counts"])

    def test_failed_read_is_a_candidate_without_a_success(self):
        summary = self.summarize_items({
            "type": "command_execution", "command": "cat ../missing-skill/SKILL.md",
            "exit_code": 1, "aggregated_output": "No such file",
        })
        self.assertEqual(["missing-skill"], summary["skill_read_candidates"])
        self.assertEqual({"read": 0, "failed": 1, "unknown": 0}, summary["skill_read_counts"])

    def test_project_extra_expanded_alias_and_relative_paths_keep_all_levels(self):
        paths = [".agents/skills/trellis-before-dev/SKILL.md",
                 "/home/test/.codex/skills/pennix-skills-extra/diagnosing-bugs/SKILL.md",
                 "/declared/r0/pennix-skills/pennix-windsurf-code-search/SKILL.md",
                 "../pennix-workflow-routing/SKILL.md"]
        for path in paths:
            with self.subTest(path=path):
                summary = self.summarize_items({
                    "type": "command_execution", "command": f"/bin/zsh -lc 'cat {path}'",
                    "exit_code": 0, "aggregated_output": "# Skill content\n"})
                observation, = summary["skill_path_observations"]
                self.assertEqual(path, observation["path"])
                self.assertEqual(Path(path).parent.name, observation["skill"])
                self.assertEqual("read", observation["outcome"])

    def test_mentions_compound_commands_and_missing_output_stay_unknown(self):
        path = "/tmp/skills/pennix-routing/SKILL.md"
        items = [
            {"type": "command_execution", "command": f"echo {path}", "exit_code": 0,
             "aggregated_output": path},
            {"type": "command_execution", "command": f"cat {path}; true", "exit_code": 0,
             "aggregated_output": "No such file"},
            {"type": "command_execution", "command": f"cat {path}", "exit_code": 0},
            {"type": "command_execution", "command": f"cat {path}", "exit_code": None,
             "aggregated_output": "partial output"},
            {"type": "command_execution", "command": f"cat {path}", "exit_code": 0,
             "aggregated_output": {"invalid": "output"}},
            {"type": "mcp_tool_call", "server": "context-mode", "tool": "ctx_execute",
             "arguments": {"code": f"read({path})"}, "status": "completed"},
        ]
        summary = self.summarize_items(*items)
        self.assertEqual(["unknown"] * len(items),
                         [x["outcome"] for x in summary["skill_path_observations"]])
        self.assertEqual([path] * len(items),
                         [x["path"] for x in summary["skill_path_observations"]])
        self.assertEqual({"read": 0, "failed": 0, "unknown": len(items)}, summary["skill_read_counts"])

    def test_frozen_coverage_and_name_mapping(self):
        data, digest = runner.load_cases()
        self.assertEqual(64, len(digest))
        legacy = [x for x in data["cases"] if x.get("suite") not in {
            "scenario-routing", "document-reading", "presentation-authoring"}]
        self.assertEqual(30, sum(x["kind"] not in {"combination", "interaction"} for x in legacy))
        self.assertEqual(8, sum(x["kind"] == "combination" for x in data["cases"]))
        self.assertEqual(7, sum(x["kind"] == "interaction" for x in data["cases"]))
        self.assertTrue(all(name.startswith("pennix-") for x in legacy for name in x["skills_after"]))
        scenarios = [x for x in data["cases"] if x.get("suite") == "scenario-routing"]
        positive = {x["skills_after"][0] for x in scenarios if x["kind"] == "scenario-positive"}
        negative = {x["skills_after"][0] for x in scenarios if x["kind"] == "scenario-negative"}
        self.assertEqual(positive, negative)
        self.assertEqual(28, len(positive))
        self.assertIn("pennix-agent-scratch", positive)
        self.assertEqual(8, sum(x["kind"] == "scenario-combination" for x in scenarios))
        documents = [x for x in data["cases"] if x.get("suite") == "document-reading"]
        self.assertEqual({"docx", "pdf", "pennix-pptx", "xlsx"},
                         {name for x in documents for name in x["skills_after"]})
        self.assertEqual(1, sum(x["kind"] == "document-negative" for x in documents))
        presentation = [x for x in data["cases"] if x.get("suite") == "presentation-authoring"]
        self.assertEqual({"P-create", "P-edit", "P-explicit", "P-negative"},
                         {x["id"] for x in presentation})
        self.assertEqual({"P-create", "P-edit"},
                         {x["id"] for x in presentation if "fixture_write" in x["capabilities"]})

    def test_case_permissions_are_explicit_and_writes_stay_in_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            normal = runner.case_policy({}, root)
            self.assertEqual({"type": "readOnly", "networkAccess": False}, normal)
            writer = {"prompt": "generate a probe", "capabilities": ["fixture_write"]}
            policy = runner.case_policy(writer, root)
            self.assertEqual([str(root)], policy["writableRoots"])
            self.assertTrue(policy["excludeSlashTmp"])
            self.assertTrue(policy["excludeTmpdirEnvVar"])
            self.assertFalse(policy["networkAccess"])
            self.assertNotIn("不得安装、配置、更新项目", runner.case_prompt(writer, root))
            self.assertIn("fixture", runner.case_prompt(writer, root))
            scenario = {"suite": "scenario-routing", "prompt": "核验只读状态并运行不落盘探针"}
            self.assertIn("不落盘的有界诊断探针", runner.case_prompt(scenario, root))
            self.assertEqual(normal, runner.case_policy(scenario, root))
            self.assertIn("不得安装、配置、更新项目", runner.case_prompt({"prompt": "legacy"}, root))
            for invalid in [["production_write"], ["fixture_write", "fixture_write"], [{}], "public_read"]:
                with self.subTest(capabilities=invalid), self.assertRaisesRegex(ValueError, "invalid_case_capabilities"):
                    runner.case_policy({"capabilities": invalid}, root)
            link = root / "linked"
            link.symlink_to(root, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "unsafe_fixture"):
                runner.case_policy(writer, link)

    def test_extra_identity_uses_independent_receipt_and_rejects_wrong_collection(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / ".agents/skills/pennix-skills-extra"
            root.mkdir(parents=True)
            (root / "SKILL.md").write_bytes(b"extra\n")
            digest = runner.hashlib.sha256(b"F\0SKILL.md\0" + b"0\0extra\n").hexdigest()
            revision = "e" * 40
            value = {"schema": 1, "destination": root.name, "target": str(root), "digest": digest,
                     "source": {"repo": "PennixRv/pennix-skills-extra", "ref": revision, "manifest": "collection.json"},
                     "manifest": {"skills": {}}}
            (root.parent / ".pennix-skills-extra.receipt.json").write_text(json.dumps(value))
            identity = runner.source_identity(home / "codex", revision, user_home=home, collection="pennix-skills-extra")
            self.assertEqual(str(root), identity["collection_target"])
            (root / "SKILL.md").write_text("drift")
            with self.assertRaisesRegex(ValueError, "source_drift"):
                runner.source_identity(home / "codex", revision, user_home=home, collection="pennix-skills-extra")
            with self.assertRaisesRegex(ValueError, "invalid_evaluation_collection"):
                runner.source_identity(home / "codex", revision, user_home=home, collection="unknown")

    def test_phase_cases_require_separate_native_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "fixture"
            case = {"id": "RC1", "kind": "scenario-combination", "suite": "scenario-routing", "prompt": "explain"}
            self.assertEqual(workspace, runner.case_workspace(root, workspace, {}))
            with self.assertRaisesRegex(ValueError, "native_phase_fixture_required"):
                runner.case_workspace(root, workspace, case)
            candidate = root / "phase-fixtures/RC1"
            (candidate / ".trellis").mkdir(parents=True)
            (candidate / ".trellis/.version").write_text("native-version\n")
            self.assertEqual(candidate, runner.case_workspace(root, workspace, case))
            self.assertIn("SCENARIO.md", runner.case_prompt(case, candidate))
            (root / "phase-fixtures/RC2").symlink_to(candidate, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "native_phase_fixture_required"):
                runner.case_workspace(root, workspace, {**case, "id": "RC2"})
            task = candidate / ".trellis/tasks/planning/test/task.json"
            task.parent.mkdir(parents=True)
            task.write_text(json.dumps({"meta": {"task_workflow": {"current_phase_id": "native-phase"}}}))
            before = runner.phase_fixture_state(candidate)
            self.assertEqual("native-phase", before["tasks"][0]["phase"])
            self.assertEqual("native-version", before["version"])
            task.write_text(task.read_text() + "\n")
            self.assertNotEqual(before, runner.phase_fixture_state(candidate))

    def test_sources_bind_actual_tree_to_owner_receipt_and_fixed_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / ".agents/skills/pennix-skills"
            root.mkdir(parents=True)
            member = root / "SKILL.md"
            member.write_bytes(b"source fixture\n")
            digest = runner.hashlib.sha256(b"F\0SKILL.md\0" + b"0\0source fixture\n").hexdigest()
            revision = "a" * 40
            receipt = root.parent / ".pennix-skills.receipt.json"
            value = {"schema": 1, "destination": root.name, "target": str(root), "digest": digest,
                     "source": {"repo": "PennixRv/pennix-skills", "ref": revision, "manifest": "collection.json"},
                     "manifest": {"skills": {}}}
            receipt.write_text(json.dumps(value))
            identity = runner.source_identity(home / "codex", revision, user_home=home)
            other = runner.source_identity(home / "another-codex", revision, user_home=home)
            self.assertEqual(identity["collection_target"], other["collection_target"])
            self.assertEqual(str(root), identity["collection_target"])
            self.assertEqual(revision, identity["collection_commit"])
            with self.assertRaisesRegex(ValueError, "source_mismatch"):
                runner.source_identity(home, "b" * 40, user_home=home)
            member.write_text("changed")
            with self.assertRaisesRegex(ValueError, "source_drift"):
                runner.source_identity(home, revision, user_home=home)
            member.unlink()
            member.symlink_to(receipt)
            with self.assertRaisesRegex(ValueError, "unsafe_evaluation_source"):
                runner.source_identity(home, revision, user_home=home)

    def test_budget_cannot_reset_or_silently_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(1, runner.reserve_turn(root, "fixture", "before", "S01-positive"))
            self.assertIsNone(runner.reserve_turn(root, "fixture", "before", "S01-positive"))
            with self.assertRaisesRegex(ValueError, "fixture_mismatch"):
                runner.reserve_turn(root, "changed", "before", "S02-positive")
            for _ in range(99):
                runner.reserve_turn(root, "fixture", "after", "C01", retry=True)
            self.assertIsNone(runner.reserve_turn(root, "fixture", "before", "S01-positive"))
            with self.assertRaisesRegex(ValueError, "budget_exhausted"):
                runner.reserve_turn(root, "fixture", "after", "C01", retry=True)

    def test_raw_text_and_commands_do_not_enter_summary(self):
        events = [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "synthetic-secret"}},
            {"type": "item.completed", "item": {"type": "command_execution", "command": "cat /tmp/skills/pennix-grill/SKILL.md synthetic-secret", "exit_code": 0}},
            {"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "context-mode", "tool": "ctx_search", "arguments": {"queries": ["synthetic-secret"]}, "status": "completed"}},
            {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 3}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            path.write_text("\n".join(json.dumps(x) for x in events))
            summary = runner.summarize(path, "completed")
        self.assertNotIn("synthetic-secret", json.dumps(summary))
        self.assertEqual(["pennix-grill"], summary["skill_read_candidates"])
        self.assertEqual("review_needed", summary["verdict"])
        self.assertEqual(2, len(summary["tool_actions"]))

    def test_invalid_event_and_native_failure_are_not_passed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            path.write_text("not json\n")
            self.assertEqual("blocked_invalid_event", runner.summarize(path, "completed")["verdict"])
            self.assertEqual("blocked_native_execution", runner.summarize(path, "native_failure")["verdict"])

    def test_command_keeps_model_and_trust_configuration(self):
        argv = runner.command(Path("/tmp/fixture"))
        self.assertIn("read-only", argv)
        self.assertNotIn("--ephemeral", argv)
        self.assertNotIn("--model", argv)
        self.assertNotIn("--ignore-user-config", argv)
        self.assertFalse(any("bypass" in part for part in argv))

    def test_native_question_response_uses_question_ids_and_rejects_secrets(self):
        message = {"id": "native-7", "params": {"isBlocking": True,
                   "questions": [{"id": "preference", "question": "Which order?"}]}}
        response = app_server_cases.answer_request(message, "demo first")
        self.assertEqual({"id": "native-7", "result": {"answers": {
            "preference": {"answers": ["demo first"]}}}}, response)
        message["params"]["questions"].append({"id": "another"})
        with self.assertRaisesRegex(ValueError, "expected_one_native_question"):
            app_server_cases.answer_request(message, "demo first")
        message["params"]["questions"].pop()
        message["params"]["questions"][0]["isSecret"] = True
        with self.assertRaisesRegex(ValueError, "unsafe_native_question"):
            app_server_cases.answer_request(message, "not a secret")

    def test_native_question_observations_do_not_infer_tool_name_from_host_flag(self):
        events = [
            {"method": "item/tool/requestUserInput", "params": {"isBlocking": True}},
            {"method": "evaluation/questionAnswered", "params": {}},
            {"method": "item/tool/requestUserInput", "params": {"isBlocking": False}},
            {"method": "evaluation/questionTools", "params": {
                "request_user_input": 2, "request_user_input_async": 0}},
            {"method": "turn/completed", "params": {"turn": {"status": "failed"}}},
            {"method": "item/completed", "params": {"item": {"type": "contextCompaction"}}},
        ]
        result = app_server_cases.observe(events)
        self.assertEqual(1, result["host_blocking_requests"])
        self.assertEqual(1, result["host_nonblocking_requests"])
        self.assertEqual(2, result["question_tool_calls"]["request_user_input"])
        self.assertEqual(0, result["question_tool_calls"]["request_user_input_async"])
        self.assertEqual(1, result["question_answers"])
        self.assertTrue(result["turn_failed"])
        self.assertTrue(result["compaction_observed"])

    def test_collect_does_not_reuse_synthetic_answer_on_a_second_request(self):
        app = Mock()
        app.events = []
        app.rpc.side_effect = [
            {}, {"data": []}, {"thread": {"id": "demo"}}, {"turn": {"id": "turn"}},
        ]
        requests = [{"id": request, "method": "item/tool/requestUserInput", "params": {
            "threadId": "demo", "turnId": "turn", "isBlocking": False,
            "questions": [{"id": request, "question": "Synthetic choice?"}]}} for request in ("first", "second")]

        def next_event(_deadline):
            message = requests.pop(0)
            app.events.append(message)
            return message

        app.next.side_effect = next_event
        reserve = Mock(return_value=2)
        with tempfile.TemporaryDirectory() as directory, patch.object(app_server_cases, "AppServer", return_value=app):
            root = Path(directory)
            status, _, result = app_server_cases.collect(
                {"answer": "demo", "prompt": "demo"}, root, root / "trace", root / "errors",
                root, (), reserve_model_turn=reserve)
        self.assertEqual("native_failure", status)
        self.assertEqual(1, result["question_answers"])
        reserve.assert_called_once_with("question-answer")
        self.assertEqual(["first"], [call.args[0]["id"] for call in app.send.call_args_list if "id" in call.args[0]])

    def test_collect_never_promotes_a_leaf_or_old_turn_completion_to_parent_success(self):
        app = Mock()
        app.events = []
        app.rpc.side_effect = [{}, {"data": []},
            {"thread": {"id": "parent", "path": "/unused-rollout"}}, {"turn": {"id": "active"}}]
        events = [
            {"method": "turn/completed", "params": {"threadId": "leaf",
                "turn": {"id": "leaf-turn", "status": "completed"}}},
            {"method": "turn/completed", "params": {"threadId": "parent",
                "turn": {"id": "previous", "status": "completed"}}},
            {"method": "turn/completed", "params": {"threadId": "parent",
                "turn": {"id": "active", "status": "failed"}}},
        ]
        def next_event(_deadline):
            event = events.pop(0)
            app.events.append(event)
            return event
        app.next.side_effect = next_event
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(app_server_cases, "AppServer", return_value=app), \
                patch.object(app_server_cases, "question_tools", return_value={}) as tools, \
                patch.object(app_server_cases, "execution_identity", return_value={}):
            root = Path(directory)
            status, thread, _ = app_server_cases.collect(
                {"prompt": "fixture"}, root, root / "trace", root / "error", root, ())
        self.assertEqual((status, thread), ("native_failure", "parent"))
        self.assertFalse(events)
        tools.assert_called_once_with("/unused-rollout", root, "parent", "active")

    def test_native_wait_scopes_both_buffered_and_new_completions(self):
        child = {"method": "turn/completed", "params": {"threadId": "leaf"}}
        parent = {"method": "turn/completed", "params": {"threadId": "parent"}}
        app = app_server_cases.AppServer.__new__(app_server_cases.AppServer)
        app.events = [child, parent]
        app.next = Mock()
        self.assertIs(app.wait("turn/completed", thread_id="parent"), parent)
        app.next.assert_not_called()
        app.events = [child]
        app.next = Mock(side_effect=[child, parent])
        self.assertIs(app.wait("turn/completed", thread_id="parent"), parent)
        self.assertEqual(app.next.call_count, 2)

    def test_failed_compaction_never_starts_the_following_user_turn(self):
        app = Mock()
        app.events = []
        app.rpc.side_effect = [{}, {"data": []}, {"thread": {"id": "parent"}}, {}]
        app.wait.return_value = {"method": "turn/completed", "params": {
            "threadId": "parent", "turn": {"id": "compact", "status": "failed"}}}
        with tempfile.TemporaryDirectory() as directory, patch.object(app_server_cases, "AppServer", return_value=app):
            root = Path(directory)
            status, _, _ = app_server_cases.collect(
                {"prompt": "fixture"}, root, root / "trace", root / "error", root, (),
                resume_thread="parent", compact=True, reserve_model_turn=lambda _: 1)
        self.assertEqual(status, "native_failure")
        self.assertEqual(app.rpc.call_args.args[0], "thread/compact/start")
        app.wait.assert_called_once_with("turn/completed", 1, thread_id="parent")

    def test_collect_never_answers_a_child_question_with_the_parents_preset(self):
        app = Mock()
        app.events = []
        app.rpc.side_effect = [{}, {"data": []}, {"thread": {"id": "parent"}}, {"turn": {"id": "active"}}]
        app.next.return_value = {"id": "child-question", "method": "item/tool/requestUserInput", "params": {
            "threadId": "leaf", "turnId": "other", "isBlocking": False,
            "questions": [{"id": "choice", "question": "Synthetic choice?"}]}}
        with tempfile.TemporaryDirectory() as directory, patch.object(app_server_cases, "AppServer", return_value=app):
            root = Path(directory)
            status, _, _ = app_server_cases.collect(
                {"prompt": "fixture", "answer": "parent-only"}, root, root / "trace", root / "error", root, ())
        self.assertEqual(status, "native_failure")
        self.assertFalse(any("id" in call.args[0] for call in app.send.call_args_list))

    def test_answer_sequence_matches_thread_turn_request_and_all_registered_questions(self):
        steps = [{"questions": [{"id": "first", "question": "Choose scope?", "answer": "Fixture only"},
                                {"id": "second", "question": "Choose channel?", "answer": "Keep beta"}]},
                 {"questions": [{"id": "followup", "question": "Continue fixture?", "answer": "Continue"}]}]
        sequence = app_server_cases.AnswerSequence(steps, "thread", "turn")
        def request(number, questions):
            return {"id": number, "method": "item/tool/requestUserInput", "params": {
                "threadId": "thread", "turnId": "turn", "isBlocking": False,
                "questions": [{"id": q["id"], "question": q["question"]} for q in questions]}}
        first = request("native-1", steps[0]["questions"])
        with self.assertRaisesRegex(ValueError, "unconsumed"):
            sequence.require_complete()
        response = sequence.reply(first)
        self.assertEqual(response, {"id": "native-1", "result": {"answers": {
            "first": {"answers": ["Fixture only"]}, "second": {"answers": ["Keep beta"]}}}})
        with self.assertRaisesRegex(ValueError, "identity"):
            sequence.reply(first)
        sequence.reply(request("native-2", steps[1]["questions"]))
        sequence.require_complete()
        with self.assertRaisesRegex(ValueError, "identity"):
            sequence.reply(request("extra", steps[1]["questions"]))

    def test_registered_empty_and_cancel_responses_never_become_real_answers(self):
        steps = [{"questions": [{"id": "scope", "question": "Synthetic scope?", "answer": "Fixture only."}]}]
        request = {"id": "native-request", "method": "item/tool/requestUserInput", "params": {
            "threadId": "native-thread", "turnId": "native-turn", "isBlocking": False,
            "questions": [{"id": "scope", "question": "Synthetic scope?", "isSecret": False}]}}
        for mode in ("empty", "cancel"):
            with self.subTest(mode=mode):
                sequence = app_server_cases.AnswerSequence(steps, "native-thread", "native-turn", mode)
                response = sequence.reply(request)
                sequence.require_complete()
                self.assertNotIn("Fixture only.", json.dumps(response))
                if mode == "empty":
                    self.assertEqual(response["result"], {"answers": {}})
                else:
                    self.assertEqual(response["error"]["code"], -32800)
                observation = app_server_cases.observe([{"method": "evaluation/questionResponded",
                                                         "params": {"response_mode": mode}}])
                self.assertEqual(observation["question_answers"], 0)
                self.assertEqual(observation["synthetic_response_modes"], [mode])

    def test_native_hook_failures_and_exhausted_protection_are_not_successful_completion(self):
        events = [
            {"method": "hook/completed", "params": {"run": {"status": "failed", "entries": []}}},
            {"method": "hook/completed", "params": {"run": {"status": "stopped", "entries": [{
                "kind": "warning", "text": "TASK_TURN_PROTECTION_FAILED: correction limit reached"}]}}},
            {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
        ]
        result = app_server_cases.observe(events)
        self.assertEqual(result["hook_failures"], 1)
        self.assertTrue(result["turn_protection_failed"])
        self.assertEqual(result["completed_turns"], 1)

    def test_answer_sequence_rejects_unexpected_content_secrets_empty_and_cross_turns_without_advancing(self):
        import copy
        steps = [{"questions": [{"id": "choice", "question": "Choose?", "answer": "Synthetic"}]}]
        base = {"id": "request", "method": "item/tool/requestUserInput", "params": {
            "threadId": "thread", "turnId": "turn", "isBlocking": True,
            "questions": [{"id": "choice", "question": "Choose?"}]}}
        variants = []
        for path, value in ((("id",), None), (("id",), True), (("method",), "other"),
                            (("params", "threadId"), "other"), (("params", "turnId"), "old"),
                            (("params", "questions"), []),
                            (("params", "questions", 0, "id"), "other"),
                            (("params", "questions", 0, "question"), ""),
                            (("params", "questions", 0, "isSecret"), True)):
            message = copy.deepcopy(base)
            parent = message
            for part in path[:-1]:
                parent = parent[part]
            parent[path[-1]] = value
            variants.append(message)
        for message in variants:
            with self.subTest(message=message):
                sequence = app_server_cases.AnswerSequence(steps, "thread", "turn")
                with self.assertRaises(ValueError):
                    sequence.reply(message)
                self.assertEqual(sequence.index, 0)
                sequence.reply(base)
                sequence.require_complete()
        for steps in ([], [{"questions": [{"id": "q", "question": "?", "answer": ""}]}],
                      [{"questions": [{"id": "q", "question": "?", "answer": "a"}] * 2}]):
            with self.assertRaisesRegex(ValueError, "invalid_answer_sequence"):
                app_server_cases.AnswerSequence(steps, "thread", "turn")

    def test_app_server_preserves_declaration_and_first_read_failure_after_retry(self):
        path = "/home/test/.agents/skills/pennix-skills/pennix-windsurf-code-search/SKILL.md"
        wrong = "/home/test/.agents/skills/pennix-windsurf-code-search/SKILL.md"
        declared = [{"name": "pennix-windsurf-code-search", "path": path, "scope": "user"}]
        events = [{"method": "evaluation/skillDeclarations", "params": declared}]
        for target, status, body in [(wrong, 1, "missing"), (path, 0, "Skill body")]:
            events.append({"method": "item/completed", "params": {"item": {
                "type": "commandExecution", "command": "cat " + target,
                "exitCode": status, "aggregatedOutput": body}}})
        result = app_server_cases.observe(events)
        self.assertEqual(declared, result["skill_declarations"])
        self.assertEqual([wrong, path], [x["path"] for x in result["skill_path_observations"]])
        self.assertEqual(["failed", "read"], [x["outcome"] for x in result["skill_path_observations"]])
        self.assertNotIn("Skill body", json.dumps(result))

    def test_app_server_mcp_argument_is_a_path_observation_not_a_read(self):
        path = "/home/test/.agents/skills/pennix-skills/pennix-decision-grill/SKILL.md"
        events = [{"method": "item/completed", "params": {"item": {
            "type": "mcpToolCall", "arguments": {"path": path}, "status": "completed"}}}]
        result = app_server_cases.observe(events)
        self.assertEqual(1, result["mcp_items"])
        self.assertEqual([(path, "unknown")], [
            (x["path"], x["outcome"]) for x in result["skill_path_observations"]])

    def test_rollout_question_counts_bind_path_identity_and_current_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "sessions").mkdir()
            path = home / "sessions/rollout.jsonl"
            events = [
                {"type": "session_meta", "payload": {"id": "thread-1"}},
                {"type": "turn_context", "payload": {"turn_id": "old"}},
                {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input_async"}},
                {"type": "turn_context", "payload": {"turn_id": "new", "model": "native-model", "model_provider": "native-provider", "effort": "high", "private": "synthetic-secret"}},
                {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input"}},
            ]
            path.write_text("\n".join(json.dumps(event) for event in events))
            self.assertEqual({"request_user_input": 1, "request_user_input_async": 0},
                             app_server_cases.question_tools(path, home, "thread-1", "new"))
            self.assertEqual({"model": "native-model", "model_provider": "native-provider", "effort": "high"},
                             app_server_cases.execution_identity(path, home, "thread-1", "new"))
            events[0]["payload"]["model_provider"] = "native-session-provider"
            del events[3]["payload"]["model_provider"]
            path.write_text("\n".join(json.dumps(event) for event in events))
            self.assertEqual("native-session-provider",
                             app_server_cases.execution_identity(path, home, "thread-1", "new")["model_provider"])
            with self.assertRaisesRegex(ValueError, "rollout_identity_mismatch"):
                app_server_cases.question_tools(path, home, "other", "new")
            outside = home / "outside.jsonl"
            outside.write_text(path.read_text())
            with self.assertRaisesRegex(ValueError, "unsafe_rollout_path"):
                app_server_cases.question_tools(outside, home, "thread-1", "new")

    def test_native_fork_rollout_anchors_own_identity_and_provider_not_ancestor(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "sessions").mkdir()
            path = home / "sessions/fork.jsonl"
            events = [
                {"type": "session_meta", "payload": {"id": "child", "forked_from_id": "parent", "model_provider": "child-provider"}},
                {"type": "session_meta", "payload": {"id": "parent", "model_provider": "parent-provider"}},
                {"type": "turn_context", "payload": {"turn_id": "old"}},
                {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input_async"}},
                {"type": "turn_context", "payload": {"turn_id": "active", "model": "native-model", "effort": "high"}},
                {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input"}},
            ]
            path.write_text("\n".join(json.dumps(event) for event in events))
            self.assertEqual(app_server_cases.question_tools(path, home, "child", "active"),
                             {"request_user_input": 1, "request_user_input_async": 0})
            self.assertEqual(app_server_cases.execution_identity(path, home, "child", "active"),
                             {"model": "native-model", "model_provider": "child-provider", "effort": "high"})

    def test_native_fork_rollout_rejects_unrelated_duplicate_and_cyclic_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "sessions").mkdir()
            path = home / "sessions/fork.jsonl"
            for ids in (("child", "unrelated"), ("child", "child"), ("child", "parent", "child")):
                events = [{"type": "session_meta", "payload": {
                    "id": value, "forked_from_id": "parent" if value == "child" else "child"}} for value in ids]
                path.write_text("\n".join(json.dumps(event) for event in events))
                with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "rollout_identity_mismatch"):
                    app_server_cases.question_tools(path, home, "child", "active")

    def test_native_client_preserves_server_errors_and_rejects_unexpected_requests(self):
        import queue
        import time
        app = object.__new__(app_server_cases.AppServer)
        app.sequence, app.events, app.messages = 0, [], queue.Queue()
        sent = []
        app.send = sent.append
        app.messages.put({"id": 1, "error": {"code": -32602, "message": "invalid params"}})
        with self.assertRaisesRegex(ValueError, "native_rpc_error"):
            app.rpc("thread/start", {})
        self.assertEqual("thread/start", sent[0]["method"])
        app.messages.put({"id": "approval-1", "method": "item/commandExecution/requestApproval"})
        with self.assertRaisesRegex(ValueError, "unexpected_server_request"):
            app.rpc("thread/start", {})
        with self.assertRaises(TimeoutError):
            app.next(time.monotonic() - 1)


if __name__ == "__main__":
    unittest.main()
