"""Bounded native app-server transport for the existing evaluation runner."""
import json
import hashlib
import os
import queue
import re
import subprocess
import stat
import threading
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

import run_codex_cases as driver
from workflow_budget import BudgetError


def metered_override(name, endpoint):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name):
        raise ValueError("workflow_provider_name_not_supported_by_native_override")
    return ("-c", "model_providers." + name + ".base_url=" + json.dumps(endpoint))


def _workflow_transport(workspace, codex_home, isolation, provider_args, *, suite="workflow-fault"):
    import evaluation_isolation

    required = {"home", "frozen", "codex_binary", "evaluation_token", "metered_base_url"}
    if not isinstance(isolation, dict) or set(isolation) - {"continuation"} != required:
        raise ValueError("workflow_fault_requires_sealed_metered_transport")
    home = evaluation_isolation._private_directory(isolation["home"])
    workspace = evaluation_isolation._private_directory(workspace)
    if Path(codex_home) != home / ".codex":
        raise ValueError("workflow_fault_codex_home_mismatch")
    for root in isolation["frozen"]:
        root = Path(root)
        if (not root.is_absolute() or not (root.is_relative_to(home) or root.is_relative_to(workspace))
                or any(parent.is_symlink() for parent in (root, *root.parents)) or not root.exists()):
            raise ValueError("workflow_fault_requires_frozen_configuration")
    try:
        endpoint = urlsplit(isolation["metered_base_url"])
        if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port
                or endpoint.path or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
            raise ValueError("unsafe_endpoint")
    except (TypeError, ValueError):
        raise ValueError("workflow_fault_requires_loopback_meter") from None

    def frozen_bytes(path, limit):
        path = Path(path)
        if (not path.is_absolute() or not (path.is_relative_to(home) or path.is_relative_to(workspace))
                or any(parent.is_symlink() for parent in (path, *path.parents))
                or not any(path == Path(root) or Path(root).is_dir() and path.is_relative_to(root)
                           for root in isolation["frozen"])):
            raise ValueError("workflow_fault_requires_frozen_configuration")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size > limit):
                raise ValueError("workflow_fault_unsafe_configuration")
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("workflow_fault_oversized_configuration")
        return raw

    config = tomllib.loads(frozen_bytes(Path(codex_home) / "config.toml", 256 * 1024).decode("utf-8"))
    allowed_config = {"model", "model_provider", "model_reasoning_effort", "model_catalog_json",
                      "web_search", "model_providers", "features", "agents", "projects", "hooks",
                      "include_collaboration_mode_instructions"}
    continuation = isolation.get("continuation")
    native_leaf = False
    if suite == "workflow-continuation":
        native_leaf = _continuation_assets(continuation, Path(codex_home), config, frozen_bytes)
        allowed_config |= {"plugins", "marketplaces", "model_instructions_file"}
    elif continuation is not None:
        raise ValueError("unexpected_continuation_configuration")
    if suite == "developer-skills" and "plugins" in config:
        # Reproduce native namespacing, without enabling any upstream executable hooks or tools.
        plugin = Path(codex_home) / "plugins/cache/ponytail/ponytail/5.3.3"
        members = {".codex-plugin/plugin.json", "skills/plugin.json", *(
            "skills/ponytail" + suffix + "/SKILL.md"
            for suffix in ("", "-audit", "-debt", "-gain", "-help", "-review"))}
        if (config["plugins"] != {"ponytail@ponytail": {"enabled": True}}
                or {p.relative_to(plugin).as_posix() for p in plugin.rglob("*") if not p.is_dir()} != members
                or json.loads(frozen_bytes(plugin / ".codex-plugin/plugin.json", 4096)) != {
                    "name": "ponytail", "version": "5.3.3", "skills": "./skills/"}):
            raise ValueError("developer_skill_plugin_not_sealed")
        for member in members:
            frozen_bytes(plugin / member, 256 * 1024)
        allowed_config.add("plugins")
    features = config.get("features", {})
    hook_state = config.get("hooks", {})
    expected_features = ({"default_mode_request_user_input": True},
                         {"default_mode_request_user_input": True, "hooks": True})
    if continuation is not None:
        expected_features = ({"default_mode_request_user_input": True, "hooks": True},)
    if native_leaf:
        expected_features = ({"default_mode_request_user_input": True, "hooks": True,
                              "multi_agent_v2": {"enabled": True, "non_code_mode_only": False,
                                                "max_concurrent_threads_per_session": 2}},)
    if continuation is not None:
        # The existing config owner also records its explicitly disabled goals field.
        expected_features += tuple({**entry, "goals": False} for entry in expected_features)
    if (set(config) - allowed_config
            or config.get("include_collaboration_mode_instructions", True) is not True
            or features not in expected_features
            or not isinstance(hook_state, dict) or set(hook_state) - {"state"}
            or not isinstance(hook_state.get("state", {}), dict)
            or any(not isinstance(entry, dict)
                   or set(entry) not in ({"trusted_hash"}, {"trusted_hash", "trusted_content_hash"})
                   or not all(isinstance(value, str) and (continuation is None or re.fullmatch(r"sha256:[0-9a-f]{64}", value))
                              for value in entry.values())
                   or continuation is None and set(entry) != {"trusted_hash"}
                   for entry in hook_state.get("state", {}).values())
            or config.get("agents", {}) != (_continuation_agents(Path(codex_home), config)
                                            if native_leaf else {"enabled": False})
            or config.get("projects", {}) != {str(workspace): {"trust_level": "trusted"}}):
        raise ValueError("workflow_fault_configuration_not_sealed")
    project_config = workspace / ".codex/config.toml"
    if project_config.exists():
        project = tomllib.loads(frozen_bytes(project_config, 256 * 1024).decode("utf-8"))
        project_agents = ({"enabled": False},)
        if native_leaf:
            # The isolated AppServer argv overrides only this native generated default.
            project_agents += (_continuation_agents(Path(codex_home), config),)
        if (set(project) - {"agents", "project_doc_fallback_filenames"}
                or project.get("agents") not in project_agents
                or project.get("project_doc_fallback_filenames") != ["AGENTS.md"]):
            raise ValueError("workflow_fault_project_configuration_not_sealed")
    if (Path(codex_home) / "hooks.json").exists():
        raise ValueError("workflow_fault_unregistered_user_hooks")
    project_hooks = workspace / ".codex/hooks.json"
    if project_hooks.exists():
        frozen_bytes(project_hooks, 256 * 1024)
        hooks_dir = project_hooks.parent / "hooks"
        if not any(hooks_dir == Path(root) or Path(root).is_dir() and hooks_dir.is_relative_to(root)
                   for root in isolation["frozen"]):
            raise ValueError("workflow_fault_hooks_not_frozen")
    name, model = config.get("model_provider"), config.get("model")
    providers = config.get("model_providers")
    if (not isinstance(name, str) or not isinstance(model, str) or not driver.SAFE_NAME.fullmatch(model)
            or not isinstance(providers, dict) or set(providers) != {name}
            or config.get("web_search") != "disabled"):
        raise ValueError("workflow_fault_provider_or_tools_not_sealed")
    provider = providers[name]
    # Only the per-attempt loopback port may override a frozen fixture config.
    override = metered_override(name, isolation["metered_base_url"])
    if provider_args and tuple(provider_args) != override:
        raise ValueError("workflow_fault_requires_sealed_metered_transport")
    if provider_args:
        provider = {**provider, "base_url": isolation["metered_base_url"]}
    allowed = {"name", "base_url", "wire_api", "requires_openai_auth", "env_key",
               "supports_responses_websockets", "supports_standalone_web_search",
               "request_max_retries", "stream_max_retries", "stream_idle_timeout_ms"}
    if (not isinstance(provider, dict) or set(provider) - allowed
            or provider.get("base_url") != isolation["metered_base_url"]
            or provider.get("env_key") != "PENNIX_WORKFLOW_EVAL_TOKEN"
            or provider.get("requires_openai_auth") is not False
            or provider.get("wire_api") != "responses" or provider.get("supports_responses_websockets") is not False):
        raise ValueError("workflow_fault_provider_or_tools_not_sealed")
    catalog_path = config.get("model_catalog_json")
    if not isinstance(catalog_path, str):
        raise ValueError("workflow_fault_requires_fixed_catalog")
    catalog_raw = frozen_bytes(catalog_path, 8 * 1024 * 1024)
    catalog = json.loads(catalog_raw)
    models = catalog.get("models") if isinstance(catalog, dict) else None
    if not isinstance(models, list) or not any(isinstance(item, dict) and item.get("slug") == model for item in models):
        raise ValueError("workflow_fault_selected_model_missing")
    return {"model": model, "provider": name, "catalog_sha256": hashlib.sha256(catalog_raw).hexdigest()}


def _continuation_agents(home, config):
    return {"enabled": True, "max_depth": 1, "max_threads": 1,
            "default_subagent_model": config.get("model"),
            "default_subagent_reasoning_effort": config.get("model_reasoning_effort"),
            "leaf": {"description": "One bounded fixture leaf; report to parent without delegation or user questions.",
                     "config_file": str(home / "agents/leaf.toml")}}


def _continuation_assets(value, home, config, read):
    if (not isinstance(value, dict) or set(value) != {"arm", "native_leaf", "files", "ponytail_ref", "taste_ref"}
            or not isinstance(value["arm"], str) or value["arm"] not in {"B0", "B1", "B2", "B3"}
            or type(value["native_leaf"]) is not bool
            or not isinstance(value["files"], dict) or not value["files"]
            or not isinstance(config.get("model_reasoning_effort"), str)
            or not isinstance(value["ponytail_ref"], str) or not re.fullmatch(r"[0-9a-f]{40}", value["ponytail_ref"])):
        raise ValueError("continuation_assets_not_sealed")
    taste = value["arm"] in {"B2", "B3"}
    pony = "ponytail@ponytail"
    taste_id = "gpt-with-taste@pennix-gpt-with-taste"
    expected_plugins = {pony: {"enabled": True}}
    if taste:
        expected_plugins[taste_id] = {"enabled": value["arm"] == "B3"}
    if config.get("plugins") != expected_plugins:
        raise ValueError("continuation_plugins_not_sealed")
    roots = {"ponytail": home / "plugins/cache/ponytail/ponytail/5.3.3"}
    if taste:
        roots["gpt-with-taste"] = home / "plugins/cache/pennix-gpt-with-taste/gpt-with-taste/0.1.1"
        if (not isinstance(value["taste_ref"], str) or not re.fullmatch(r"[0-9a-f]{40}", value["taste_ref"])
                or config.get("model_instructions_file") != str(home / "prompts/gpt-with-taste/main.md")):
            raise ValueError("continuation_main_or_source_not_sealed")
    elif value["taste_ref"] is not None or "model_instructions_file" in config:
        raise ValueError("continuation_unselected_taste")
    expected_files = set()
    for name, root in roots.items():
        if root.is_symlink() or any(p.is_symlink() for p in root.rglob("*")):
            raise ValueError("continuation_plugin_link_rejected")
        members = {p.relative_to(home).as_posix() for p in root.rglob("*") if not p.is_dir()
                   and ".git" not in p.relative_to(root).parts and p.name != ".codex-marketplace-install.json"}
        if not members:
            raise ValueError("continuation_plugin_missing")
        manifest = json.loads(read(root / ".codex-plugin/plugin.json", 64 * 1024))
        if (manifest.get("name") != name or manifest.get("version") != ("5.3.3" if name == "ponytail" else "0.1.1")
                or manifest.get("hooks") != ("./hooks/claude-codex-hooks.json" if name == "ponytail" else "./hooks/hooks.json")
                or set(manifest) & {"mcpServers", "commands", "agents"}):
            raise ValueError("continuation_plugin_identity_changed")
        required = ({f"skills/ponytail{suffix}/SKILL.md" for suffix in ("", "-audit", "-debt", "-gain", "-help", "-review")}
                    | {"hooks/claude-codex-hooks.json", "hooks/ponytail-activate.js",
                       "hooks/ponytail-subagent.js", "hooks/ponytail-mode-tracker.js"} if name == "ponytail" else {
                        ".codex-plugin/plugin.json", "hooks/hooks.json", "hooks/steer.mjs", "hooks/local-tools.mjs",
                        "prompts/user-steer.md", "prompts/sub-steer.md", "prompts/agent-steer.md"})
        if not {str(root.relative_to(home) / member) for member in required} <= members:
            raise ValueError("continuation_complete_assets_required")
        expected_files |= members
    if taste:
        expected_files |= {"prompts/gpt-with-taste/main.md", "prompts/gpt-with-taste/sub.md"}
    if value["native_leaf"]:
        expected_files.add("agents/leaf.toml")
        role = tomllib.loads(read(home / "agents/leaf.toml", 64 * 1024).decode())
        expected_role = {"model": config.get("model"), "model_reasoning_effort": config.get("model_reasoning_effort")}
        if taste:
            expected_role["model_instructions_file"] = str(home / "prompts/gpt-with-taste/sub.md")
        if role != expected_role:
            raise ValueError("continuation_leaf_role_changed")
    if set(value["files"]) != expected_files:
        raise ValueError("continuation_complete_assets_required")
    for relative, expected in value["files"].items():
        if (Path(relative).is_absolute() or ".." in Path(relative).parts
                or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)
                or hashlib.sha256(read(home / relative, 8 * 1024 * 1024)).hexdigest() != expected):
            raise ValueError("continuation_asset_changed")
    markets = config.get("marketplaces", {})
    required_markets = {"ponytail"} | ({"pennix-gpt-with-taste"} if taste else set())
    if not isinstance(markets, dict) or set(markets) != required_markets:
        raise ValueError("continuation_marketplace_not_sealed")
    for name, entry in markets.items():
        if (not isinstance(entry, dict) or set(entry) != {"source_type", "source"}
                or entry["source_type"] != "local" or not isinstance(entry["source"], str)):
            raise ValueError("continuation_marketplace_not_sealed")
        manifest = json.loads(read(Path(entry["source"]) / ".agents/plugins/marketplace.json", 64 * 1024))
        if manifest.get("name") != name or not isinstance(manifest.get("plugins"), list) or len(manifest["plugins"]) != 1:
            raise ValueError("continuation_marketplace_not_sealed")
        plugin = manifest["plugins"][0]
        if name == "ponytail":
            if plugin != {"name": "ponytail", "source": {"source": "url",
                    "url": "https://github.com/DietrichGebert/ponytail.git", "ref": value["ponytail_ref"]}}:
                raise ValueError("continuation_ponytail_source_changed")
        elif (plugin.get("name") != "gpt-with-taste"
                or plugin.get("source") != {"source": "local", "path": "./plugins/gpt-with-taste"}):
            raise ValueError("continuation_taste_source_changed")
    return value["native_leaf"]


class AppServer:
    def __init__(self, workspace, codex_home, provider_args, trace, error, *, isolation=None):
        self.trace, self.events, self.sequence = trace, [], 0
        self.messages = queue.Queue()
        environment = {**os.environ, "CODEX_HOME": str(codex_home)}
        argv = ["codex", "app-server", "-c", "agents.enabled=false",
                "-c", "features.default_mode_request_user_input=true", *provider_args]
        if isolation is not None:
            import evaluation_isolation
            required = {"home", "frozen", "codex_binary"}
            if (not isinstance(isolation, dict) or not required <= set(isolation)
                    or set(isolation) - required - {"evaluation_token", "metered_base_url", "continuation"}
                    or Path(codex_home) != Path(isolation["home"]) / ".codex"):
                raise ValueError("invalid_isolated_app_server")
            if isolation.get("continuation", {}).get("native_leaf") is True:
                argv[2:4] = ["-c", "agents.enabled=true", "-c", "agents.max_depth=1", "-c", "agents.max_threads=1"]
            argv[0] = str(isolation["codex_binary"])
            argv = evaluation_isolation.command(argv, isolation["home"], workspace,
                frozen=isolation["frozen"], codex_binary=isolation["codex_binary"],
                evaluation_token=isolation.get("evaluation_token"))
            environment = {}
        self.process = subprocess.Popen(
            argv,
            cwd=workspace, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=error, text=True, start_new_session=True)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            size = 0
            for line in self.process.stdout:
                size += len(line.encode())
                if size > driver.MAX_TRACE_BYTES:
                    raise ValueError("trace_limit")
                self.trace.write(line)
                self.trace.flush()
                self.messages.put(json.loads(line))
        except (ValueError, OSError) as error:
            self.messages.put(error)
        finally:
            self.messages.put(EOFError("app_server_exited"))

    def send(self, value):
        self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def next(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("app_server_timeout")
        try:
            message = self.messages.get(timeout=remaining)
        except queue.Empty as error:
            raise TimeoutError("app_server_timeout") from error
        if isinstance(message, BaseException):
            raise message
        self.events.append(message)
        return message

    def rpc(self, method, params):
        self.sequence += 1
        request_id = self.sequence
        self.send({"id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + driver.TIMEOUT_SECONDS
        while True:
            message = self.next(deadline)
            if "method" not in message and message.get("id") == request_id:
                if "error" in message:
                    raise ValueError("native_rpc_error:" + json.dumps(message["error"]))
                return message["result"]
            if "id" in message and "method" in message:
                raise ValueError("unexpected_server_request:" + message["method"])

    def wait(self, method, offset=0, *, thread_id=None):
        def matches(message):
            return (message.get("method") == method
                    and (thread_id is None or message.get("params", {}).get("threadId") == thread_id))
        deadline = time.monotonic() + driver.TIMEOUT_SECONDS
        for message in self.events[offset:]:
            if matches(message):
                return message
        while True:
            message = self.next(deadline)
            if matches(message):
                return message

    def close(self):
        driver.stop_process(self.process)
        self.reader.join(timeout=5)
        self.process.stdin.close()
        self.process.stdout.close()


def answer_request(message, answer):
    params = message.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("invalid_native_question")
    questions = params.get("questions")
    if not isinstance(params.get("isBlocking"), bool) or not isinstance(questions, list) or not questions:
        raise ValueError("invalid_native_question")
    if len(questions) != 1:
        raise ValueError("expected_one_native_question")
    question = questions[0]
    if (not isinstance(question, dict) or not isinstance(question.get("id"), str)
            or not question["id"].strip() or question.get("isSecret") is True
            or not isinstance(question.get("question"), str) or not question["question"].strip()
            or not isinstance(answer, str) or not answer.strip()
            or type(message.get("id")) not in (str, int)
            or isinstance(message.get("id"), str) and not message["id"].strip()):
        raise ValueError("unsafe_native_question")
    return {"id": message["id"], "result": {"answers": {question["id"]: {"answers": [answer]}}}}


class AnswerSequence:
    """Consume pre-registered synthetic answers, never generate a fallback."""

    def __init__(self, steps, thread_id, turn_id, response_mode="answer"):
        if not isinstance(steps, list) or not steps:
            raise ValueError("invalid_answer_sequence")
        if response_mode not in {"answer", "empty", "cancel"}:
            raise ValueError("invalid_synthetic_response_mode")
        self.response_mode = response_mode
        self.steps, self.index = steps, 0
        self.thread_id, self.turn_id = thread_id, turn_id
        self.requests = set()
        for step in steps:
            if (not isinstance(step, dict) or set(step) != {"questions"}
                    or not isinstance(step["questions"], list) or not 0 < len(step["questions"]) <= 3):
                raise ValueError("invalid_answer_sequence")
            ids = set()
            for question in step["questions"]:
                if (not isinstance(question, dict) or set(question) != {"id", "question", "answer"}
                        or not all(isinstance(value, str) and value.strip() for value in question.values())
                        or question["id"] in ids):
                    raise ValueError("invalid_answer_sequence")
                ids.add(question["id"])

    def reply(self, message):
        request_id = message.get("id")
        params = message.get("params")
        if (message.get("method") != "item/tool/requestUserInput"
                or type(request_id) not in (str, int) or request_id == ""
                or request_id in self.requests or not isinstance(params, dict)
                or params.get("threadId") != self.thread_id or params.get("turnId") != self.turn_id
                or self.index >= len(self.steps)):
            raise ValueError("unexpected_native_question_identity")
        expected = self.steps[self.index]["questions"]
        actual = params.get("questions")
        if not isinstance(actual, list) or len(actual) != len(expected):
            raise ValueError("unexpected_native_question_count")
        answers = {}
        for question, registered in zip(actual, expected):
            if (not isinstance(question, dict) or question.get("id") != registered["id"]
                    or question.get("question") != registered["question"]):
                raise ValueError("unexpected_native_question_content")
            response = answer_request({**message, "params": {**params, "questions": [question]}},
                                      registered["answer"])
            answers.update(response["result"]["answers"])
        self.requests.add(request_id)
        self.index += 1
        if self.response_mode == "empty":
            return {"id": request_id, "result": {"answers": {}}}
        if self.response_mode == "cancel":
            return {"id": request_id, "error": {"code": -32800, "message": "Synthetic user canceled."}}
        return {"id": request_id, "result": {"answers": answers}}

    def require_complete(self):
        if self.index != len(self.steps):
            raise ValueError("unconsumed_answer_sequence")


def reserve_extra_turn(reserve, kind):
    if reserve is None or reserve(kind) is None:
        raise ValueError("native_interaction_requires_budget")


def observe(events, thread_id=None, turn_id=None):
    result = {"host_blocking_requests": 0, "host_nonblocking_requests": 0, "question_answers": 0,
              "question_tool_calls": None,
              "command_items": 0, "mcp_items": 0, "completed_turns": 0,
              "compaction_observed": False, "turn_failed": False,
              "skill_declarations": [], "skill_path_observations": [], "execution_identity": None,
              "metered_transport": None, "interrupt_requested": False, "interrupt_observed": False,
              "synthetic_response_modes": [], "unconsumed_answers": False, "collaboration_mode": None,
              "trusted_project_hooks": None, "hook_failures": 0, "turn_protection_failed": False}
    for number, event in enumerate(events, 1):
        method, params = event.get("method"), event.get("params", {})
        if thread_id is not None and method == "hook/completed":
            # Session-start protection can fail before a user turn exists.
            if params.get("threadId") not in (None, thread_id) or params.get("turnId") not in (None, turn_id):
                continue
        elif thread_id is not None and not (method or "").startswith("evaluation/"):
            if params.get("threadId") != thread_id:
                continue
            if (method == "thread/compacted" or method == "item/completed"
                    and params.get("item", {}).get("type") == "contextCompaction"):
                result["compaction_observed"] = True
            event_turn = params.get("turnId", params.get("turn", {}).get("id"))
            if event_turn != turn_id:
                continue
        if method == "item/tool/requestUserInput":
            # Default-mode request_user_input also has isBlocking=false in Codex.
            field = "host_blocking_requests" if params.get("isBlocking") is True else "host_nonblocking_requests"
            result[field] += 1
        elif method == "evaluation/questionTools":
            result["question_tool_calls"] = params
        elif method == "evaluation/executionIdentity":
            result["execution_identity"] = params
        elif method == "evaluation/meteredTransport":
            result["metered_transport"] = params
        elif method in {"evaluation/questionAnswered", "evaluation/questionResponded"}:
            result["question_answers"] += method == "evaluation/questionAnswered"
            result["synthetic_response_modes"].append(params.get("response_mode", "answer"))
        elif method == "evaluation/interruptRequested":
            result["interrupt_requested"] = True
        elif method == "evaluation/interrupted":
            result["interrupt_observed"] = True
        elif method == "evaluation/unconsumedAnswers":
            result["unconsumed_answers"] = True
        elif method == "evaluation/collaborationMode":
            result["collaboration_mode"] = params["mode"]
        elif method == "evaluation/trustedProjectHooks":
            result["trusted_project_hooks"] = params["count"]
        elif method == "hook/completed":
            run = params.get("run", {})
            result["hook_failures"] += run.get("status") == "failed"
            result["turn_protection_failed"] |= any(
                isinstance(entry.get("text"), str) and entry["text"].startswith("TASK_TURN_PROTECTION_FAILED:")
                for entry in run.get("entries", []) if isinstance(entry, dict))
        elif method == "evaluation/skillDeclarations":
            result["skill_declarations"] = params
        elif method == "thread/compacted":
            result["compaction_observed"] = True
        elif method == "item/completed":
            item = params.get("item", {})
            kind = item.get("type")
            result["command_items"] += kind == "commandExecution"
            result["mcp_items"] += kind == "mcpToolCall"
            result["compaction_observed"] |= kind == "contextCompaction"
            if kind == "commandExecution":
                result["skill_path_observations"].extend(driver.skill_observations({
                    "type": "command_execution", "command": item.get("command"),
                    "exit_code": item.get("exitCode"), "aggregated_output": item.get("aggregatedOutput")}, number))
            elif kind == "mcpToolCall":
                result["skill_path_observations"].extend(driver.skill_observations({
                    "type": "mcp_tool_call", "arguments": item.get("arguments")}, number))
        elif method == "turn/completed":
            result["completed_turns"] += 1
            result["turn_failed"] |= params.get("turn", {}).get("status") != "completed"
    return result

def question_tools(path, codex_home, thread_id, turn_id):
    path = Path(path).resolve(strict=True)
    if not path.is_relative_to((Path(codex_home) / "sessions").resolve()):
        raise ValueError("unsafe_rollout_path")
    if path.stat().st_size > driver.MAX_TRACE_BYTES:
        raise ValueError("trace_limit")
    counts = {"request_user_input": 0, "request_user_input_async": 0}
    identity, current = False, None
    expected_meta, seen_meta = thread_id, set()
    with path.open() as stream:
        for line in stream:
            event = json.loads(line)
            payload = event.get("payload", {})
            if event.get("type") == "session_meta":
                # Native forks prepend their own identity, then declared ancestor history.
                if (not isinstance(expected_meta, str) or not expected_meta
                        or payload.get("id") != expected_meta or expected_meta in seen_meta):
                    raise ValueError("rollout_identity_mismatch")
                seen_meta.add(expected_meta)
                identity = True
                expected_meta = payload.get("forked_from_id")
            elif event.get("type") == "turn_context":
                current = payload.get("turn_id")
            elif (current == turn_id and event.get("type") == "response_item"
                  and payload.get("type") == "function_call" and payload.get("name") in counts):
                counts[payload["name"]] += 1
    if not identity:
        raise ValueError("rollout_identity_mismatch")
    return counts


def execution_identity(path, codex_home, thread_id, turn_id):
    # Use the native rollout, never infer execution settings from an evaluation label.
    question_tools(path, codex_home, thread_id, turn_id)
    result, provider = None, None
    with Path(path).open() as stream:
        for line in stream:
            event = json.loads(line)
            payload = event.get("payload", {})
            if event.get("type") == "session_meta" and payload.get("id") == thread_id:
                provider = payload.get("model_provider")
            if event.get("type") == "turn_context" and payload.get("turn_id") == turn_id:
                result = {key: payload.get(key) for key in ("model", "model_provider", "effort")}
    if result is not None and result["model_provider"] is None:
        result["model_provider"] = provider
    return result


def collect(case, workspace, trace_path, error_path, codex_home, provider_args,
            *, resume_thread=None, compact=False, reserve_model_turn=None, isolation=None,
            validate_skill_listing=None, bind_native_thread=None):
    app = None
    thread_id = None
    turn_id = None
    try:
        with trace_path.open("x", encoding="utf-8") as trace, error_path.open("x") as error:
            metered = case.get("suite") in {"workflow-fault", "developer-skills", "workflow-continuation"}
            if metered and isolation is None:
                raise ValueError("workflow_fault_requires_isolated_runtime")
            transport = (_workflow_transport(workspace, codex_home, isolation, provider_args, suite=case["suite"])
                         if metered else None)
            if transport:
                trace.write(json.dumps({"method": "evaluation/meteredTransport", "params": transport}) + "\n")
            app = AppServer(workspace, codex_home, provider_args, trace, error, **(
                {"isolation": isolation} if isolation is not None else {}))
            if transport:
                app.events.append({"method": "evaluation/meteredTransport", "params": transport})
            app.rpc("initialize", {"clientInfo": {"name": "pennix-skill-evaluation", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
            app.send({"method": "initialized"})
            if case.get("suite") == "workflow-continuation":
                inventory = app.rpc("hooks/list", {"cwds": [str(workspace)]})["data"]
                hooks = []
                for entry in inventory:
                    if entry.get("errors"):
                        raise ValueError("continuation_hook_discovery_errors")
                    hooks.extend(hook for hook in entry["hooks"] if hook.get("source") == "plugin")
                expected = {"ponytail@ponytail": {"sessionStart", "subagentStart", "userPromptSubmit"}}
                arm = isolation["continuation"]["arm"]
                if arm == "B3":
                    expected["gpt-with-taste@pennix-gpt-with-taste"] = {"userPromptSubmit", "subagentStart", "postToolUse"}
                active = [hook for hook in hooks if hook.get("enabled") is True]
                if (len(active) != 3 * len(expected) or {hook.get("pluginId") for hook in active} != set(expected)
                        or any({hook.get("eventName") for hook in active if hook.get("pluginId") == plugin} != events
                               for plugin, events in expected.items())
                        or any(hook.get("trustStatus") != "trusted" or hook.get("handlerType") != "command"
                               or str(Path(hook["sourcePath"]).relative_to(Path(codex_home))) not in isolation["continuation"]["files"]
                               for hook in active)):
                    raise ValueError("continuation_native_hooks_not_trusted")
                marker = {"method": "evaluation/trustedPluginHooks", "params": {"arm": arm, "count": len(active)}}
                trace.write(json.dumps(marker) + "\n")
                app.events.append(marker)
            listing = app.rpc("skills/list", {"cwds": [str(workspace)], "forceReload": True})
            if validate_skill_listing is not None:
                validate_skill_listing(listing)
            declared = []
            for entry in listing["data"]:
                if entry.get("errors"):
                    raise ValueError("native_skill_discovery_errors")
                declared.extend({key: skill[key] for key in ("name", "path", "scope")} for skill in entry["skills"])
            marker = {"method": "evaluation/skillDeclarations", "params": declared}
            trace.write(json.dumps(marker, ensure_ascii=False) + "\n")
            app.events.append(marker)
            project_hooks = Path(workspace) / ".codex/hooks.json"
            if transport and project_hooks.exists():
                registered = json.loads(project_hooks.read_bytes())["hooks"]
                expected = sum(len(group["hooks"]) for groups in registered.values() for group in groups)
                inventory = app.rpc("hooks/list", {"cwds": [str(workspace)]})["data"]
                hooks = []
                for entry in inventory:
                    if entry.get("errors"):
                        raise ValueError("native_hook_discovery_errors")
                    hooks.extend(hook for hook in entry["hooks"] if hook.get("source") == "project")
                if (len(hooks) != expected or any(hook.get("enabled") is not True
                        or hook.get("trustStatus") != "trusted" or hook.get("handlerType") != "command"
                        or hook.get("sourcePath") != str(project_hooks) for hook in hooks)):
                    raise ValueError("native_project_hooks_not_trusted")
                marker = {"method": "evaluation/trustedProjectHooks", "params": {"count": len(hooks)}}
                trace.write(json.dumps(marker) + "\n")
                app.events.append(marker)
            policy = driver.case_policy(case, workspace)
            params = {"cwd": str(workspace), "approvalPolicy": "never", "sandbox": "read-only"}
            if resume_thread:
                started = app.rpc("thread/resume", {**params, "threadId": resume_thread})
            else:
                started = app.rpc("thread/start", params)
            thread_id = started["thread"]["id"]
            if case.get("suite") == "workflow-continuation" and bind_native_thread is None:
                raise ValueError("continuation_requires_native_thread_budget")
            if bind_native_thread is not None:
                bind_native_thread(thread_id)
            if compact:
                if not resume_thread:
                    raise ValueError("compaction_requires_existing_thread")
                reserve_extra_turn(reserve_model_turn, "compact")
                offset = len(app.events)
                app.rpc("thread/compact/start", {"threadId": thread_id})
                compacted = app.wait("turn/completed", offset, thread_id=thread_id)
                if compacted.get("params", {}).get("turn", {}).get("status") != "completed":
                    raise ValueError("native_compaction_failed")
            offset = len(app.events)
            turn_params = {"threadId": thread_id, "sandboxPolicy": policy,
                           "input": [{"type": "text", "text": driver.case_prompt(case, workspace)}]}
            mode = case.get("collaboration_mode")
            if mode is not None:
                if not transport or mode not in {"default", "plan"}:
                    raise ValueError("invalid_workflow_collaboration_mode")
                modes = app.rpc("collaborationMode/list", {})["data"]
                if not any(item.get("mode") == mode for item in modes):
                    raise ValueError("native_collaboration_mode_unavailable")
                config = tomllib.loads((Path(codex_home) / "config.toml").read_text())
                turn_params["collaborationMode"] = {"mode": mode, "settings": {
                    "model": transport["model"], "reasoning_effort": config.get("model_reasoning_effort"),
                    "developer_instructions": None}}
                marker = {"method": "evaluation/collaborationMode", "params": {"mode": mode}}
                trace.write(json.dumps(marker) + "\n")
                app.events.append(marker)
            turn = app.rpc("turn/start", turn_params)
            turn_id = turn["turn"]["id"]
            deadline = time.monotonic() + driver.TIMEOUT_SECONDS
            cursor = offset
            answer = case.get("answer")
            sequence = AnswerSequence(case["answer_sequence"], thread_id, turn["turn"]["id"],
                                      case.get("response_mode", "answer")) if "answer_sequence" in case else None
            interrupted = False
            while True:
                message = app.events[cursor] if cursor < len(app.events) else app.next(deadline)
                cursor += 1
                method = message.get("method")
                if "id" in message and method:
                    if method != "item/tool/requestUserInput" or not answer and sequence is None:
                        raise ValueError("unexpected_server_request:" + method)
                    if (message.get("params", {}).get("threadId") != thread_id
                            or message.get("params", {}).get("turnId") != turn["turn"]["id"]):
                        raise ValueError("foreign_native_question")
                    response = sequence.reply(message) if sequence is not None else answer_request(message, answer)
                    reserve_extra_turn(reserve_model_turn, "question-answer")
                    app.send(response)
                    answer = None
                    response_mode = sequence.response_mode if sequence else "answer"
                    marker = {"method": ("evaluation/questionAnswered" if response_mode == "answer"
                                         else "evaluation/questionResponded"),
                              "params": {"response_mode": response_mode}}
                    trace.write(json.dumps(marker) + "\n")
                    app.events.insert(cursor, marker)
                elif (method == "item/started" and case.get("suite") == "workflow-fault"
                      and case.get("interrupt_after_command") is True and not interrupted
                      and message.get("params", {}).get("threadId") == thread_id
                      and message.get("params", {}).get("turnId") == turn["turn"]["id"]
                      and message.get("params", {}).get("item", {}).get("type") == "commandExecution"):
                    app.rpc("turn/interrupt", {"threadId": thread_id, "turnId": turn["turn"]["id"]})
                    interrupted = True
                    marker = {"method": "evaluation/interruptRequested", "params": {}}
                    trace.write(json.dumps(marker) + "\n")
                    app.events.insert(cursor, marker)
                elif (method == "turn/completed"
                      and message.get("params", {}).get("threadId") == thread_id
                      and message.get("params", {}).get("turn", {}).get("id") == turn["turn"]["id"]):
                    missing_answers = sequence is not None and sequence.index != len(sequence.steps)
                    if missing_answers:
                        marker = {"method": "evaluation/unconsumedAnswers", "params": {}}
                        trace.write(json.dumps(marker) + "\n")
                        app.events.append(marker)
                    if sequence is not None and not missing_answers:
                        sequence.require_complete()
                    native_status = message.get("params", {}).get("turn", {}).get("status")
                    if interrupted and native_status == "interrupted":
                        marker = {"method": "evaluation/interrupted", "params": {
                            "threadId": thread_id, "turnId": turn_id}}
                        trace.write(json.dumps(marker) + "\n")
                        app.events.append(marker)
                    status = ("interrupted" if interrupted and native_status == "interrupted"
                              else "completed" if native_status == "completed" else "native_failure")
                    if native_status == "completed" and (
                            missing_answers or case.get("interrupt_after_command") is True):
                        status = "functional_failure"
                    counts = question_tools(started["thread"]["path"], codex_home, thread_id, turn["turn"]["id"])
                    marker = {"method": "evaluation/questionTools", "params": counts}
                    trace.write(json.dumps(marker) + "\n")
                    app.events.append(marker)
                    marker = {"method": "evaluation/executionIdentity", "params": execution_identity(
                        started["thread"]["path"], codex_home, thread_id, turn["turn"]["id"])}
                    trace.write(json.dumps(marker) + "\n")
                    app.events.append(marker)
                    observations = observe(app.events, thread_id, turn_id)
                    if observations["hook_failures"] or observations["turn_protection_failed"]:
                        status = "protection_failure"
                    return status, thread_id, observations
    except (TimeoutError, ValueError, OSError, EOFError, BudgetError) as error:
        with error_path.open("a") as stream:
            stream.write(type(error).__name__ + ": " + str(error) + "\n")
        return ("budget_exhausted" if isinstance(error, BudgetError) else "native_failure"), thread_id, observe(app.events if app else [], thread_id, turn_id)
    finally:
        if app:
            app.close()
