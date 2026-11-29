import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import app_server_cases
from metered_responses import MeteredResponses
from workflow_budget import WorkflowBudget


class WorkflowTransportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home, self.workspace = self.root / "home", self.root / "fixture"
        self.home.mkdir(mode=0o700)
        self.workspace.mkdir(mode=0o700)
        self.codex_home = self.home / ".codex"
        self.codex_home.mkdir(mode=0o700)
        self.catalog = self.codex_home / "catalog.json"
        self.catalog.write_text(json.dumps({"models": [{"slug": "synthetic-model"}]}))
        self.catalog.chmod(0o600)
        self.config = self.codex_home / "config.toml"
        self.isolation = {"home": self.home, "codex_binary": Path(shutil.which("codex")).resolve(),
                          "frozen": [self.config, self.catalog], "evaluation_token": "A" * 43,
                          "metered_base_url": "http://127.0.0.1:12345"}
        self.configure()

    def configure(self, extra="", provider_extra="", hooks=False):
        self.config.write_text(
            'model="synthetic-model"\nmodel_provider="fixture"\n'
            f'model_catalog_json={json.dumps(str(self.catalog))}\nweb_search="disabled"\n{extra}\n'
            '[features]\ndefault_mode_request_user_input=true\n' + ('hooks=true\n' if hooks else '') +
            '[agents]\nenabled=false\n'
            f'[projects.{json.dumps(str(self.workspace))}]\ntrust_level="trusted"\n'
            '[model_providers.fixture]\nname="fixture"\nwire_api="responses"\n'
            'requires_openai_auth=false\nenv_key="PENNIX_WORKFLOW_EVAL_TOKEN"\n'
            'supports_responses_websockets=false\nrequest_max_retries=0\nstream_max_retries=0\n'
            f'base_url={json.dumps(self.isolation["metered_base_url"])}\n{provider_extra}\n')
        self.config.chmod(0o600)

    def validate(self, isolation=None, provider_args=()):
        return app_server_cases._workflow_transport(
            self.workspace, self.codex_home, self.isolation if isolation is None else isolation, provider_args)

    def test_seal_binds_the_only_provider_fixed_catalog_and_public_identity(self):
        self.assertEqual(self.validate(), {"model": "synthetic-model", "provider": "fixture",
            "catalog_sha256": hashlib.sha256(self.catalog.read_bytes()).hexdigest()})
        self.assertNotIn(self.isolation["evaluation_token"], json.dumps(self.validate()))
        changed_port = {**self.isolation, "metered_base_url": "http://127.0.0.1:54321"}
        override = ("-c", 'model_providers.fixture.base_url="http://127.0.0.1:54321"')
        self.assertEqual(self.validate(changed_port, override), self.validate())
        with self.assertRaisesRegex(ValueError, "sealed_metered"):
            self.validate(provider_args=("-c", 'model_provider="other"'))
        for extra in ('profile="hidden"', '[profiles.hidden]\nmodel="other"',
                      '[mcp_servers.external]\ncommand="outside"',
                      '[plugins.external]\nenabled=true'):
            with self.subTest(extra=extra):
                self.configure(extra)
                with self.assertRaisesRegex(ValueError, "not_sealed"):
                    self.validate()
        self.configure(provider_extra='[model_providers.fixture.auth]\ncommand="outside-owner"')
        with self.assertRaisesRegex(ValueError, "not_sealed"):
            self.validate()

    def test_developer_skill_case_refuses_to_start_without_isolation(self):
        with patch.object(app_server_cases, "AppServer") as server:
            status, thread_id, _ = app_server_cases.collect(
                {"suite": "developer-skills", "prompt": "先看当前分支，不做修改。"},
                self.workspace, self.root / "trace.jsonl", self.root / "errors", self.codex_home, ())
        self.assertEqual(status, "native_failure")
        self.assertIsNone(thread_id)
        server.assert_not_called()

    def test_developer_skill_projection_keeps_namespacing_without_plugin_executables(self):
        self.configure('[plugins."ponytail@ponytail"]\nenabled=true')
        plugin = self.codex_home / "plugins/cache/ponytail/ponytail/5.3.3"
        self.isolation["frozen"].append(plugin)
        manifest = plugin / ".codex-plugin/plugin.json"
        manifest.parent.mkdir(parents=True)
        metadata = {"name": "ponytail", "version": "5.3.3", "skills": "./skills/"}
        for path in (manifest, plugin / "skills/plugin.json", *(
                plugin / ("skills/ponytail" + suffix) / "SKILL.md"
                for suffix in ("", "-audit", "-debt", "-gain", "-help", "-review"))):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(metadata))
            path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "not_sealed"):
            self.validate()
        def developer_transport():
            return app_server_cases._workflow_transport(
                self.workspace, self.codex_home, self.isolation, (), suite="developer-skills")
        self.assertEqual(developer_transport()["model"], "synthetic-model")
        manifest.write_text(json.dumps({**metadata, "hooks": "hooks.json"}))
        with self.assertRaisesRegex(ValueError, "plugin_not_sealed"):
            developer_transport()

    def test_project_layer_cannot_override_the_counted_transport(self):
        config = self.workspace / ".codex/config.toml"
        config.parent.mkdir(mode=0o700)
        self.isolation["frozen"].append(config)
        config.write_text('project_doc_fallback_filenames=["AGENTS.md"]\n[agents]\nenabled=false\n')
        config.chmod(0o600)
        self.validate()
        config.write_text('model_provider="outside"\n[agents]\nenabled=false\n')
        with self.assertRaisesRegex(ValueError, "project_configuration"):
            self.validate()

    def test_missing_mutable_external_or_symlinked_catalog_is_refused(self):
        for alteration in ("unfrozen", "public", "external", "symlink", "missing-model"):
            with self.subTest(alteration=alteration):
                isolation = copy.deepcopy(self.isolation)
                self.configure()
                self.catalog.write_text('{"models":[{"slug":"synthetic-model"}]}')
                self.catalog.chmod(0o600)
                if alteration == "unfrozen":
                    isolation["frozen"] = [self.config]
                elif alteration == "public":
                    self.catalog.chmod(0o644)
                elif alteration == "external":
                    isolation["frozen"] = [self.root]
                elif alteration == "symlink":
                    target = self.home / "actual.json"
                    self.catalog.rename(target)
                    self.catalog.symlink_to(target)
                else:
                    self.catalog.write_text('{"models":[{"slug":"other"}]}')
                with self.assertRaises((ValueError, OSError)):
                    self.validate(isolation)
                if self.catalog.is_symlink():
                    self.catalog.unlink()
                    self.catalog.write_text("{}")
        for endpoint in ("https://example.invalid", "http://127.0.0.1:12345/path",
                         "http://localhost:12345", "http://127.0.0.1:invalid"):
            isolation = {**self.isolation, "metered_base_url": endpoint}
            with self.assertRaisesRegex(ValueError, "loopback_meter"):
                self.validate(isolation)

    def native_catalog(self):
        self.config.unlink()
        native = subprocess.run([str(self.isolation["codex_binary"]), "debug", "models", "--bundled"],
            cwd=self.workspace, env={"HOME": str(self.home), "CODEX_HOME": str(self.codex_home),
                                    "PATH": "/usr/bin:/bin"}, capture_output=True, timeout=20)
        self.assertEqual(native.returncode, 0, native.stderr.decode())
        model = json.loads(native.stdout)["models"][0]
        model["slug"] = "synthetic-model"
        self.catalog.write_text(json.dumps({"models": [model]}))

    def fake_upstream(self, *, interrupt_first=False, question_first=False, capture_mode=False, record_exit=False,
                      first_command=None, fail_first=False):
        calls = []
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append({"path": self.path, "auth": self.headers["Authorization"], "model": request["model"]})
                if record_exit or first_command is not None:
                    calls[-1]["tool_outputs"] = [item for item in request.get("input", [])
                                                if item.get("type") == "function_call_output"]
                if capture_mode:
                    calls[-1]["default_override"] = "synthetic-targeted-default-marker" in json.dumps(request)
                index = len(calls)
                if fail_first and index == 1:
                    body = b'{"error":{"message":"Synthetic upstream unavailable","type":"server_error"}}'
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                message = {"id": f"msg_fixture_{index}", "type": "message", "role": "assistant",
                           "status": "completed", "content": [{"type": "output_text",
                             "text": "Synthetic fixture complete.", "annotations": []}]}
                if interrupt_first and index == 1:
                    message = {"id": "fc_fixture", "call_id": "call_fixture", "type": "function_call",
                               "name": "exec_command", "arguments": json.dumps({"cmd": "sleep 10", "yield_time_ms": 1000})}
                if question_first and index == 1:
                    message = {"id": "fc_question", "call_id": "call_question", "type": "function_call",
                               "name": "request_user_input", "arguments": json.dumps({"questions": [{
                                   "id": "scope", "header": "Scope", "question": "Synthetic scope?",
                                   "options": [{"label": "Fixture", "description": "Only the synthetic fixture."},
                                               {"label": "Plan", "description": "Only a synthetic plan."}]}]})}
                if record_exit and index == 1:
                    message = {"id": "fc_exit", "call_id": "call_exit", "type": "function_call",
                               "name": "exec_command", "arguments": json.dumps({
                                   "cmd": "python3 .trellis/scripts/task.py turn record --kind bounded_reply --scope inspection --evidence-ref SCENARIO.md",
                                   "yield_time_ms": 1000})}
                if first_command is not None and index == 1:
                    message = {"id": "fc_boundary", "call_id": "call_boundary", "type": "function_call",
                               "name": "exec_command", "arguments": json.dumps(first_command)}
                events = [
                    {"type": "response.created", "response": {"id": f"resp_{index}", "status": "in_progress"}},
                    {"type": "response.output_item.done", "output_index": 0, "item": message},
                    {"type": "response.completed", "response": {"id": f"resp_{index}", "status": "completed",
                     "output": [message], "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}},
                ]
                body = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
                compact = self.path.endswith("/compact")
                if compact:
                    body = json.dumps({"output": [{"type": "compaction", "encrypted_content": "fixture-encrypted"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json" if compact else "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        return upstream, calls

    def test_real_native_app_server_uses_only_the_counted_loopback_with_fake_sse(self):
        self.native_catalog()
        upstream, calls = self.fake_upstream()
        budget = WorkflowBudget(self.root, "f" * 64)
        with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                              "fake-outside-owner-capability", "synthetic-model") as meter:
            session = meter.session("fixture:native")
            self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
            self.configure()
            case = {"suite": "workflow-fault", "prompt": "Reply with the synthetic completion text."}
            status, native_thread, observations = app_server_cases.collect(
                case, self.workspace, self.root / "trace.jsonl", self.root / "errors",
                self.codex_home, (), isolation=self.isolation)
        self.assertEqual(status, "completed", (self.root / "errors").read_text())
        self.assertIsInstance(native_thread, str)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], {"path": "/v1/responses", "auth": "Bearer fake-outside-owner-capability",
                                   "model": "synthetic-model"})
        self.assertEqual(len(budget.snapshot()["requests"]), 1)
        self.assertEqual(observations["execution_identity"]["model"], "synthetic-model")
        self.assertEqual(observations["metered_transport"]["provider"], "fixture")
        self.assertNotIn("fake-outside-owner-capability", (self.root / "trace.jsonl").read_text())

    def test_native_upstream_failure_is_not_overwritten_by_unconsumed_answers(self):
        self.native_catalog()
        upstream, _calls = self.fake_upstream(fail_first=True)
        budget = WorkflowBudget(self.root, "7" * 64)
        with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                              "fake-outside-owner-capability", "synthetic-model") as meter:
            session = meter.session("fixture:unavailable")
            self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
            self.configure()
            status, _thread, observations = app_server_cases.collect(
                {"suite": "workflow-fault", "prompt": "Ask the optional synthetic question.",
                 "answer_sequence": [{"questions": [{"id": "scope", "question": "Synthetic scope?",
                                                     "answer": "Fixture"}]}]},
                self.workspace, self.root / "failure.jsonl", self.root / "failure.errors",
                self.codex_home, (), isolation=self.isolation)
        self.assertEqual(status, "native_failure")
        self.assertTrue(observations["unconsumed_answers"])
        self.assertEqual(observations["question_answers"], 0)
        self.assertEqual(len(budget.snapshot()["requests"]), 1)

    def test_real_native_interrupt_resume_and_compact_keep_one_thread_and_charge_every_wire_request(self):
        self.native_catalog()
        upstream, calls = self.fake_upstream(interrupt_first=True)
        budget = WorkflowBudget(self.root, "e" * 64)
        with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                              "fake-outside-owner-capability", "synthetic-model") as meter, \
                patch.object(app_server_cases.driver, "TIMEOUT_SECONDS", 15):
            session = meter.session("fixture:native-resume")
            self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
            self.configure()
            case = {"suite": "workflow-fault", "prompt": "Run the synthetic command and wait.",
                    "interrupt_after_command": True}
            status, native_thread, observation = app_server_cases.collect(
                case, self.workspace, self.root / "initial.jsonl", self.root / "initial-errors",
                self.codex_home, (), isolation=self.isolation)
            self.assertEqual(status, "interrupted", (self.root / "initial-errors").read_text())
            self.assertTrue(observation["interrupt_observed"])
            case = {"suite": "workflow-fault", "prompt": "Continue only after the synthetic interruption."}
            status, resumed, observation = app_server_cases.collect(
                case, self.workspace, self.root / "resumed.jsonl", self.root / "resumed-errors",
                self.codex_home, (), isolation=self.isolation, resume_thread=native_thread, compact=True,
                reserve_model_turn=lambda _kind: True)
        self.assertEqual(status, "completed", (self.root / "resumed-errors").read_text())
        self.assertEqual(resumed, native_thread)
        self.assertTrue(observation["compaction_observed"])
        state = budget.snapshot()
        self.assertEqual(len(state["sessions"]), 1)
        self.assertEqual(len(state["requests"]), len(calls))
        self.assertGreaterEqual(len(calls), 3)

    def test_real_native_question_normal_empty_and_cancel_are_distinct_without_fallback_answers(self):
        self.native_catalog()
        budget = WorkflowBudget(self.root, "d" * 64)
        for mode in ("answer", "empty", "cancel"):
            with self.subTest(mode=mode):
                upstream, calls = self.fake_upstream(question_first=True)
                with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                                      "fake-outside-owner-capability", "synthetic-model") as meter, \
                        patch.object(app_server_cases.driver, "TIMEOUT_SECONDS", 15):
                    session = meter.session("fixture:question-" + mode)
                    self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
                    self.configure()
                    case = {"suite": "workflow-fault", "prompt": "Ask the optional synthetic scope question.",
                            "response_mode": mode, "answer_sequence": [{"questions": [{
                                "id": "scope", "question": "Synthetic scope?", "answer": "Fixture"}]}]}
                    status, _thread, observation = app_server_cases.collect(
                        case, self.workspace, self.root / (mode + ".jsonl"), self.root / (mode + ".errors"),
                        self.codex_home, (), isolation=self.isolation, reserve_model_turn=lambda _kind: True)
                self.assertEqual(status, "completed", (self.root / (mode + ".errors")).read_text())
                self.assertEqual(observation["synthetic_response_modes"], [mode])
                self.assertEqual(observation["question_answers"], int(mode == "answer"))
                self.assertEqual(observation["question_tool_calls"], {"request_user_input": 1, "request_user_input_async": 0})
                self.assertEqual(len(calls), 2)
        self.assertEqual(len(budget.snapshot()["requests"]), 6)

    def test_real_native_default_override_does_not_replace_plan_instructions(self):
        self.native_catalog()
        catalog = json.loads(self.catalog.read_bytes())
        messages = catalog["models"][0].setdefault("model_messages", {})
        if messages is None:
            catalog["models"][0]["model_messages"] = messages = {}
        modes = messages.setdefault("collaboration_modes", {})
        if modes is None:
            messages["collaboration_modes"] = modes = {}
        plan = modes.get("plan")
        modes["default"] = "synthetic-targeted-default-marker"
        self.catalog.write_text(json.dumps(catalog))
        self.assertEqual(modes.get("plan"), plan)
        upstream, calls = self.fake_upstream(capture_mode=True)
        budget = WorkflowBudget(self.root, "b" * 64)
        with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                              "fake-outside-owner-capability", "synthetic-model") as meter:
            for mode in ("default", "plan"):
                session = meter.session("fixture:mode-" + mode)
                self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
                self.configure()
                status, _thread, observation = app_server_cases.collect(
                    {"suite": "workflow-fault", "prompt": "Only a synthetic plan, no implementation.",
                     "collaboration_mode": mode}, self.workspace, self.root / (mode + ".jsonl"),
                    self.root / (mode + ".errors"), self.codex_home, (), isolation=self.isolation)
                self.assertEqual(status, "completed", (self.root / (mode + ".errors")).read_text())
                self.assertEqual(observation["collaboration_mode"], mode)
        self.assertEqual([call["default_override"] for call in calls], [True, False])

    def initialize_trellis(self):
        self.native_catalog()
        self.configure(hooks=True)
        (self.workspace / "SCENARIO.md").write_text("Synthetic bounded inspection; no production operations.\n")
        subprocess.run(["git", "init", "-q", "--initial-branch=main", str(self.workspace)],
                       check=True, capture_output=True, timeout=10)
        cli = Path(os.environ["PENNIX_TEST_TRELLIS_CLI"]).resolve(strict=True)
        environment = {"HOME": str(self.home), "CODEX_HOME": str(self.codex_home),
                       "PATH": str(self.isolation["codex_binary"].parent) + ":/usr/bin:/bin", "LANG": "C.UTF-8"}
        initialized = subprocess.run(["node", str(cli), "init", "--codex", "--yes", "--user", "evaluation",
            "--trust-codex", "--no-codegraph"], cwd=self.workspace, env=environment, capture_output=True, timeout=60)
        self.assertEqual(initialized.returncode, 0, initialized.stdout.decode() + initialized.stderr.decode())
        for name in (".codex/config.toml", ".codex/hooks.json"):
            (self.workspace / name).chmod(0o600)
        self.isolation["frozen"] += [self.workspace / name for name in
            (".codex", ".agents", ".trellis/scripts", ".trellis/workflow.md", "SCENARIO.md")]

    @unittest.skipUnless(os.environ.get("PENNIX_TEST_TRELLIS_CLI"), "requires an explicitly built native Trellis candidate")
    def test_native_trellis_hook_ticket_reaches_real_exec_command_and_bounds_unproved_stops(self):
        self.initialize_trellis()
        budget = WorkflowBudget(self.root, "a" * 64)
        for record in (True, False):
            with self.subTest(record_exit=record):
                upstream, calls = self.fake_upstream(record_exit=record)
                with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                                      "fake-outside-owner-capability", "synthetic-model") as meter, \
                        patch.object(app_server_cases.driver, "TIMEOUT_SECONDS", 30):
                    session = meter.session("fixture:trellis-" + str(record))
                    self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
                    override = ("-c", "model_providers.fixture.base_url=" + json.dumps(session["base_url"]))
                    trace = self.root / (str(record) + ".jsonl")
                    status, native_thread, observation = app_server_cases.collect(
                        {"suite": "workflow-fault", "prompt": "Only inspect the synthetic fixture.",
                         "capabilities": ["fixture_write"]}, self.workspace, trace,
                        self.root / (str(record) + ".errors"), self.codex_home, override, isolation=self.isolation)
                self.assertEqual(observation["trusted_project_hooks"], 10,
                    (self.root / (str(record) + ".errors")).read_text() + trace.read_text()[-3000:])
                states = [json.loads(path.read_bytes()) for path in (self.workspace / ".trellis/.runtime").rglob("*.json")]
                turns = [item["turn"] for item in states if isinstance(item, dict)
                         and isinstance(item.get("turn"), dict) and item["turn"]["session_id"] == native_thread]
                self.assertEqual(len(turns), 1, (self.root / (str(record) + ".errors")).read_text())
                if record:
                    self.assertEqual(status, "completed", trace.read_text()[-8000:])
                    commands = [event for line in trace.read_text().splitlines()
                                if (event := json.loads(line)).get("method") == "item/completed"
                                and event.get("params", {}).get("item", {}).get("type") == "commandExecution"]
                    hooks = [event for line in trace.read_text().splitlines()
                             if "hook" in (event := json.loads(line)).get("method", "").lower()]
                    self.assertIsNotNone(turns[0]["evidence"],
                        json.dumps({"commands": commands, "hooks": hooks}, ensure_ascii=False)[-18000:])
                    self.assertEqual(turns[0]["evidence"]["kind"], "bounded_reply")
                    self.assertEqual(turns[0]["corrections"], 0)
                    self.assertEqual(len(calls), 2)
                else:
                    self.assertEqual(status, "protection_failure")
                    self.assertIsNone(turns[0]["evidence"])
                    self.assertEqual(turns[0]["corrections"], 2)
                    self.assertIn("TASK_TURN_PROTECTION_FAILED: correction limit reached", trace.read_text())
                    self.assertEqual(len(calls), 3)

    @unittest.skipUnless(os.environ.get("PENNIX_TEST_TRELLIS_CLI"), "requires an explicitly built native Trellis candidate")
    def test_native_ticket_rewrite_preserves_explicit_approval_rejection(self):
        self.initialize_trellis()
        command = {"cmd": "python3 .trellis/scripts/task.py turn record --kind bounded_reply --scope inspection --evidence-ref SCENARIO.md",
                   "sandbox_permissions": "require_escalated", "justification": "Synthetic denial test only.",
                   "yield_time_ms": 1000}
        upstream, _calls = self.fake_upstream(first_command=command)
        budget = WorkflowBudget(self.root, "9" * 64)
        with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                              "fake-outside-owner-capability", "synthetic-model") as meter, \
                (self.root / "approval.jsonl").open("x") as trace, (self.root / "approval.errors").open("x") as errors:
            session = meter.session("fixture:approval-denied")
            self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
            override = app_server_cases.metered_override("fixture", session["base_url"])
            app = app_server_cases.AppServer(self.workspace, self.codex_home, override, trace, errors,
                                             isolation=self.isolation)
            self.addCleanup(app.close)
            app.rpc("initialize", {"clientInfo": {"name": "synthetic-boundary-test", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
            app.send({"method": "initialized"})
            started = app.rpc("thread/start", {"cwd": str(self.workspace), "approvalPolicy": "on-request",
                                               "sandbox": "read-only"})
            thread_id = started["thread"]["id"]
            app.rpc("turn/start", {"threadId": thread_id, "sandboxPolicy": {
                "type": "readOnly", "networkAccess": False},
                "input": [{"type": "text", "text": "Synthetic approval boundary test; deny any escalation."}]})
            approvals = []
            deadline = time.monotonic() + 20
            while True:
                event = app.next(deadline)
                if "method" in event and "id" in event:
                    self.assertEqual(event["method"], "item/commandExecution/requestApproval")
                    self.assertEqual(event["params"]["threadId"], thread_id)
                    self.assertIn("--invocation-ticket", event["params"]["command"])
                    self.assertEqual(event["params"]["cwd"], str(self.workspace))
                    approvals.append(event)
                    app.send({"id": event["id"], "result": {"decision": "decline"}})
                if event.get("method") == "turn/completed":
                    break
            self.assertEqual(len(approvals), 1, json.dumps(app.events, ensure_ascii=False)[-16000:])
            states = [json.loads(path.read_bytes()) for path in (self.workspace / ".trellis/.runtime").rglob("*.json")]
            turns = [state["turn"] for state in states if isinstance(state, dict)
                     and isinstance(state.get("turn"), dict) and state["turn"]["session_id"] == thread_id]
            self.assertEqual(len(turns), 1)
            self.assertIsNone(turns[0]["evidence"], "A rejected command must never record exit evidence.")

    @unittest.skipUnless(os.environ.get("PENNIX_TEST_TRELLIS_CLI"), "requires an explicitly built native Trellis candidate")
    def test_native_ticket_allow_keeps_tool_write_and_network_sandbox_boundaries(self):
        self.initialize_trellis()
        executable = self.home / ".local/bin/python3"
        executable.parent.mkdir(parents=True, mode=0o700)
        sentinel = self.workspace / "must-not-be-written"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            # The probe wraps the real CLI only after the native hook adds its ticket.
            executable.write_text(
                "#!/usr/bin/python3\nimport json,os,pathlib,socket,sys\n"
                "if '--invocation-ticket' in sys.argv:\n"
                " wrote=connected=False\n"
                f" try: pathlib.Path({str(sentinel)!r}).write_text('synthetic');wrote=True\n"
                " except OSError: pass\n"
                f" try: s=socket.create_connection(('127.0.0.1',{port}),timeout=1);s.close();connected=True\n"
                " except OSError: pass\n"
                " print('SYNTHETIC_SANDBOX_PROBE '+json.dumps({'wrote':wrote,'connected':connected}),flush=True)\n"
                "os.execv('/usr/bin/python3',['/usr/bin/python3',*sys.argv[1:]])\n")
            executable.chmod(0o755)
            self.isolation["frozen"].append(executable)
            upstream, calls = self.fake_upstream(record_exit=True)
            budget = WorkflowBudget(self.root, "8" * 64)
            with MeteredResponses(budget, f"http://127.0.0.1:{upstream.server_port}/v1",
                                  "fake-outside-owner-capability", "synthetic-model") as meter:
                session = meter.session("fixture:ticket-sandbox")
                self.isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
                trace = self.root / "sandbox.jsonl"
                status, native_thread, observation = app_server_cases.collect(
                    {"suite": "workflow-fault", "prompt": "Synthetic read-only and network-denied tool probe."},
                    self.workspace, trace, self.root / "sandbox.errors", self.codex_home,
                    app_server_cases.metered_override("fixture", session["base_url"]), isolation=self.isolation)
            self.assertEqual(observation["trusted_project_hooks"], 10)
            outputs = {item["output"] for call in calls for item in call["tool_outputs"]
                       if item["call_id"] == "call_exit"}
            self.assertEqual(len(outputs), 1, trace.read_text()[-8000:])
            output = outputs.pop()
            self.assertIn('SYNTHETIC_SANDBOX_PROBE {"wrote": false, "connected": false}',
                          output)
            self.assertIn("Process exited with code 1", output)
            self.assertIn("Read-only file system", output)
            self.assertFalse(sentinel.exists())
            listener.settimeout(0.1)
            with self.assertRaises(TimeoutError):
                listener.accept()
            self.assertEqual(status, "protection_failure")
            states = [json.loads(path.read_bytes()) for path in (self.workspace / ".trellis/.runtime").rglob("*.json")]
            turns = [state["turn"] for state in states if isinstance(state, dict)
                     and isinstance(state.get("turn"), dict) and state["turn"]["session_id"] == native_thread]
            self.assertEqual(len(turns), 1)
            self.assertIsNone(turns[0]["evidence"])


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main()
