"""Run the approved fixed-source workflow cases with one durable wire budget."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import time
import tomllib

import app_server_cases
import evaluation_isolation
from metered_responses import MeteredResponses
import run_codex_cases as driver
from workflow_budget import BudgetError, FINAL_ENTRIES, WorkflowBudget

CASES = {"P1", "P2", "P3", "P4", "P5", "P6"}
FIXTURES = CASES | {"handoff-source"}
COMPONENTS = {"pennix-skills", "pennix-lifecycle", "Trellis"}
ARMS = {"B0", "B1", "B2", "B3"}
SEQUENCES = {"T1", "T2"}
COLLECTOR_FILES = ("workflow_fault_cases.py", "run_codex_cases.py", "app_server_cases.py",
                   "evaluation_isolation.py", "metered_responses.py", "workflow_budget.py")
AUTH_TIMEOUT_SECONDS = 30


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_workflow_fixture_key")
        value[key] = item
    return value


def _json(path, limit=1024 * 1024):
    path = Path(path)
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("unsafe_workflow_fixture")
    if not path.is_file() or path.stat().st_size > limit or path.stat().st_mode & 0o077:
        raise ValueError("unsafe_workflow_fixture")
    return json.loads(path.read_bytes(), object_pairs_hook=_unique)


def asset_digest(path):
    """Hash the frozen fixture, including owner command links, without following them."""
    path = Path(path)
    digest = hashlib.sha256()
    entries = [path, *sorted(path.rglob("*"))] if path.is_dir() else [path]
    for entry in entries:
        relative = "." if entry == path else entry.relative_to(path).as_posix()
        if "__pycache__" in Path(relative).parts or entry.suffix == ".pyc":
            continue
        if entry.is_symlink():
            # Native collection command links must remain inside this private HOME.
            body = b"L\0" + str(entry.readlink()).encode()
        elif entry.is_dir():
            body = b"D"
        elif entry.is_file():
            body = b"F\0" + str(entry.stat().st_mode & 0o111).encode() + b"\0" + entry.read_bytes()
        else:
            raise ValueError("unsupported_frozen_asset")
        digest.update(relative.encode() + b"\0" + body + b"\0")
    return digest.hexdigest()


def load_manifest(path, *, collector_root=None):
    value = _json(path)
    continuation = isinstance(value, dict) and value.get("schema") == 2
    fields = {"schema", "provider", "binary", "profiles"} | ({"approval_ref"} if continuation else set())
    if (not isinstance(value, dict) or set(value) != fields
            or type(value["schema"]) is not int or value["schema"] not in {1, 2}
            or not isinstance(value["profiles"], dict)
            or set(value["profiles"]) != (ARMS if continuation else {"before", "after"})):
        raise ValueError("invalid_workflow_fixture_manifest")
    if continuation and (not isinstance(value["approval_ref"], str)
            or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,512}", value["approval_ref"])):
        raise ValueError("invalid_continuation_approval_reference")
    for profile in value["profiles"].values():
        if (not isinstance(profile, dict) or set(profile) != {"sources", "cases"}
                or not isinstance(profile["sources"], dict) or not isinstance(profile["cases"], dict)
                or set(profile["sources"]) != COMPONENTS | ({"gpt-with-taste"} if continuation else set())
                or set(profile["cases"]) != (SEQUENCES if continuation else FIXTURES)
                or any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha)
                       for sha in profile["sources"].values())):
            raise ValueError("unfrozen_workflow_sources_or_coverage")
    if continuation:
        if all(value["profiles"]["B0"]["sources"][key] == value["profiles"]["B1"]["sources"][key]
               for key in ("pennix-skills", "Trellis")):
            raise ValueError("continuation_baseline_is_not_distinct")
        for arm in ("B2", "B3"):
            if value["profiles"][arm]["sources"] != value["profiles"]["B1"]["sources"]:
                raise ValueError("continuation_workflow_or_taste_source_changed_between_arms")
        pony_refs = set()
        for arm, profile in value["profiles"].items():
            for case_id, fixture in profile["cases"].items():
                proof = fixture.get("continuation") if isinstance(fixture, dict) else None
                if (not isinstance(proof, dict) or proof.get("arm") != arm
                        or proof.get("native_leaf") is not (case_id == "T2")
                        or proof.get("taste_ref") != (profile["sources"]["gpt-with-taste"] if arm in {"B2", "B3"} else None)
                        or not isinstance(proof.get("ponytail_ref"), str)):
                    raise ValueError("continuation_arm_or_leaf_changed")
                pony_refs.add(proof["ponytail_ref"])
        if len(pony_refs) != 1:
            raise ValueError("continuation_ponytail_changed_between_arms")
    binary = value["binary"]
    if (not isinstance(binary, dict) or set(binary) != {"path", "sha256", "version"} | ({"companions"} if continuation else set())
            or binary["version"] != "0.172.0"):
        raise ValueError("unverified_workflow_binary")
    actual = Path(shutil.which("codex")).resolve(strict=True)
    with actual.open("rb") as stream:
        binary_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if str(actual) != binary["path"] or binary_digest != binary["sha256"]:
        raise ValueError("workflow_binary_changed")
    if continuation:
        companion = actual.with_name("codex-code-mode-host")
        if (companion.is_symlink() or not companion.is_file()
                or binary["companions"] != {"codex-code-mode-host": {"path": str(companion),
                    "sha256": hashlib.sha256(companion.read_bytes()).hexdigest()}}):
            raise ValueError("workflow_code_mode_host_changed")
    collector = hashlib.sha256(json.dumps(value, sort_keys=True).encode())
    for name in COLLECTOR_FILES:
        source = Path(__file__).with_name(name) if collector_root is None else Path(collector_root) / name
        if source.is_symlink() or not source.is_file() or source.stat().st_size > 1024 * 1024:
            raise ValueError("unsafe_collector_source")
        collector.update(name.encode() + b"\0" + source.read_bytes())
    return value, collector.hexdigest()


def profile_case(manifest, phase, case_id, *, suite="workflow-fault"):
    profile = manifest["profiles"][phase]
    value = profile["cases"][case_id]
    fields = {"home", "workspace", "frozen", "case"} | ({"continuation"} if suite == "workflow-continuation" else set())
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("invalid_workflow_case_fixture")
    home = evaluation_isolation._private_directory(value["home"])
    workspace = evaluation_isolation._private_directory(value["workspace"])
    if not isinstance(value["frozen"], dict) or not value["frozen"]:
        raise ValueError("missing_frozen_workflow_assets")
    for location, expected in value["frozen"].items():
        path = Path(location)
        if (not path.is_absolute() or path.is_symlink()
                or not (path.is_relative_to(home) or path.is_relative_to(workspace))
                or asset_digest(path) != expected):
            raise ValueError("workflow_frozen_asset_changed")
        if path.is_dir():
            for link in path.rglob("*"):
                if link.is_symlink() and not link.resolve(strict=True).is_relative_to(home):
                    raise ValueError("workflow_command_link_escapes_home")
    identity = driver.source_identity(home / ".codex", profile["sources"]["pennix-skills"], user_home=home)
    for required in (home / ".codex/config.toml", home / ".codex/AGENTS.md",
                     home / ".agents/skills/pennix-skills", workspace / "SCENARIO.md"):
        if not any(required == Path(root) or Path(root).is_dir() and required.is_relative_to(root)
                   for root in value["frozen"]):
            raise ValueError("workflow_required_asset_not_frozen")
    case = value["case"]
    if (not isinstance(case, dict) or case.get("id") != case_id or case.get("suite") != suite
            or not isinstance(case.get("prompt"), str) or not case["prompt"].strip()):
        raise ValueError("invalid_workflow_case")
    driver.case_policy(case, workspace)
    return value, identity


def provider_identity(home):
    # Reuse the existing owner discovery, but never forward its overrides to the client.
    driver.provider_options(home)
    config = tomllib.loads((Path(home) / ".codex/config.toml").read_text())
    name = config["model_provider"]
    provider = config["model_providers"][name]
    owner = Path(home) / ".local/bin/pennix"
    secrets = Path(home) / ".config/pennix/secrets.toml"
    expected_auth = {"command": str(owner), "args": ["secrets", "codex-token", "--secrets-file", str(secrets)]}
    if (provider.get("auth") != expected_auth or provider.get("wire_api") != "responses"
            or provider.get("requires_openai_auth") is not False):
        raise ValueError("workflow_provider_owner_mismatch")
    public = {"name": name, "model": config["model"], "base_url": provider["base_url"],
              "reasoning_effort": config.get("model_reasoning_effort")}
    return public, expected_auth


def owner_key(auth):
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "LANG": "C.UTF-8"}
    process = subprocess.Popen([auth["command"], *auth["args"]], env=environment,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        raw = bytearray()
        deadline = time.monotonic() + AUTH_TIMEOUT_SECONDS
        # The owner credential stays in a bounded pipe, never a temporary file.
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("workflow_provider_auth_timeout")
                chunk = os.read(process.stdout.fileno(), 4098 - len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > 4097:
                    raise ValueError("workflow_provider_auth_failed")
        code = process.wait(timeout=max(0, deadline - time.monotonic()))
        key = bytes(raw).removesuffix(b"\n").decode("ascii")
        if code or not key or any(char.isspace() or ord(char) < 33 or ord(char) == 127 for char in key):
            raise ValueError("workflow_provider_auth_failed")
        return key
    except BaseException:
        driver.stop_process(process)
        raise
    finally:
        process.stdout.close()


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="原生 owner 准备并冻结的六例私有输入")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--provider-home", required=True)
    parser.add_argument("--phase", choices=("before", "after", *sorted(ARMS)))
    parser.add_argument("--case", choices=sorted(FIXTURES | SEQUENCES))
    parser.add_argument("--initialize-request-limit", type=int)
    parser.add_argument("--extend-request-limit", type=int)
    parser.add_argument("--previous-collector-root")
    parser.add_argument("--approval-ref")
    parser.add_argument("--expected-sessions", type=int)
    parser.add_argument("--expected-requests", type=int)
    args = parser.parse_args(argv)
    os.umask(0o077)
    manifest, suite_digest = load_manifest(args.manifest)
    continuation = manifest["schema"] == 2
    suite = "workflow-continuation" if continuation else "workflow-fault"
    if args.initialize_request_limit is not None:
        if (not continuation or args.initialize_request_limit != 192 or args.phase or args.case
                or args.extend_request_limit is not None or args.previous_collector_root
                or args.approval_ref or args.expected_sessions is not None or args.expected_requests is not None):
            parser.error("only the approved new four-arm suite may initialize 16/192 without an attempt")
        output = driver.private_output(args.output_dir)
        original = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        lock_path = output / "workflow-run.lock"
        if lock_path.is_symlink():
            raise ValueError("unsafe_workflow_run_lock")
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            budget = WorkflowBudget(output, suite_digest)
            if budget.path.exists() or (output / "workflow-budget.lock").exists():
                try:
                    state = budget.snapshot()
                except BudgetError as error:
                    if str(error) != "invalid_budget_contract_or_collector_mismatch":
                        raise
                    initial = WorkflowBudget(output, original)
                    state = initial.snapshot()
                    if state["sessions"] or state["requests"] or state.get("extension"):
                        raise BudgetError("continuation_budget_requires_reviewed_extension")
                    initial.extend(suite_digest, 192, manifest["approval_ref"],
                                   expected_sessions=0, expected_requests=0)
                else:
                    if (state["suite_digest"] != original or not state.get("extension")
                            or state["extension"]["request_limit"] != 192
                            or state["extension"]["approval_ref"] != manifest["approval_ref"]):
                        raise BudgetError("continuation_budget_initialization_mismatch")
                    if all(any(row["label"] == name for row in state["sessions"]) for name in FINAL_ENTRIES):
                        raise BudgetError("continuation_budget_already_initialized_no_reset")
            else:
                WorkflowBudget(output, original).extend(
                    suite_digest, 192, manifest["approval_ref"], expected_sessions=0, expected_requests=0)
            reserved = budget.reserve_missing_sessions(FINAL_ENTRIES)
        print(json.dumps({"status": "initialized", "collector_digest": suite_digest,
                          "request_limit": 192, "session_limit": 16, "reserved_final_entries": reserved}))
        return
    if args.extend_request_limit is not None:
        if (args.phase is not None or args.case is not None or not args.previous_collector_root
                or not args.approval_ref or args.expected_sessions is None or args.expected_requests is None):
            parser.error("extension requires the previous collector, approval and exact counts, without a case")
        _, previous_digest = load_manifest(args.manifest, collector_root=args.previous_collector_root)
        output = driver.private_output(args.output_dir)
        budget = WorkflowBudget(output, previous_digest)
        budget.extend(suite_digest, args.extend_request_limit, args.approval_ref,
                      expected_sessions=args.expected_sessions, expected_requests=args.expected_requests)
        state = WorkflowBudget(output, suite_digest).snapshot()
        print(json.dumps({"status": "extended", "original_suite_digest": state["suite_digest"],
                          "collector_digest": suite_digest, "request_limit": budget.request_limit(state),
                          "sessions_consumed": len(state["sessions"]), "requests_consumed": len(state["requests"])}))
        return
    if (args.phase is None or args.case is None or args.previous_collector_root is not None
            or args.approval_ref is not None or args.expected_sessions is not None or args.expected_requests is not None):
        parser.error("normal runs require phase and case, without extension arguments")
    if args.phase not in manifest["profiles"] or args.case not in manifest["profiles"][args.phase]["cases"]:
        raise ValueError("workflow_phase_case_not_in_this_suite")
    fixture, identity = profile_case(manifest, args.phase, args.case, suite=suite)
    public, auth = provider_identity(args.provider_home)
    if public != manifest["provider"]:
        raise ValueError("workflow_provider_changed")
    case = fixture["case"]
    continuations = case.get("continuations", [])
    if (not isinstance(continuations, list)
            or len(continuations) != (3 if args.case == "T1" else 2 if args.case == "T2"
                                     else 2 if args.case == "P5" else 1 if args.case == "P6" else 0)
            or any(not isinstance(step, dict) or step.get("suite") != suite
                   or not isinstance(step.get("prompt"), str) or not step["prompt"].strip() for step in continuations)):
        raise ValueError("workflow_required_native_turns_missing")
    if args.case == "P5" and [step.get("response_mode") for step in continuations] != ["empty", "cancel"]:
        raise ValueError("workflow_stop_edge_cases_missing")
    if args.case == "P6" and case.get("interrupt_after_command") is not True:
        raise ValueError("workflow_real_interrupt_missing")
    preflight = {"home": fixture["home"], "frozen": list(fixture["frozen"]),
                 "codex_binary": manifest["binary"]["path"], "evaluation_token": "A" * 43,
                 "metered_base_url": "http://127.0.0.1:1"}
    if continuation:
        preflight["continuation"] = fixture["continuation"]
    override = app_server_cases.metered_override(public["name"], preflight["metered_base_url"])
    transport = app_server_cases._workflow_transport(Path(fixture["workspace"]),
        Path(fixture["home"]) / ".codex", preflight, override, suite=suite)
    config = tomllib.loads((Path(fixture["home"]) / ".codex/config.toml").read_text())
    if (transport["model"] != public["model"] or transport["provider"] != public["name"]
            or config.get("model_reasoning_effort") != public["reasoning_effort"]):
        raise ValueError("workflow_model_or_reasoning_changed")
    output = driver.private_output(args.output_dir)
    lock_path = output / "workflow-run.lock"
    if lock_path.is_symlink():
        raise ValueError("unsafe_workflow_run_lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        budget = WorkflowBudget(output, suite_digest)
        label = args.phase + ":" + args.case
        if continuation and not budget.path.exists():
            raise BudgetError("continuation_budget_not_initialized")
        state = budget.snapshot()
        if continuation and (
                budget.request_limit(state) < 192
                or any(sum(row["label"] == name for row in state["sessions"]) != 1 for name in FINAL_ENTRIES)):
            raise BudgetError("continuation_budget_not_initialized")
        if any(entry["label"] == label for entry in state["sessions"]):
            raise BudgetError("workflow_attempt_already_reserved_no_automatic_replay")
        request_limit = budget.request_limit(state)
        if len(state["requests"]) >= request_limit:
            raise BudgetError("workflow_request_budget_exhausted")
        with MeteredResponses(budget, public["base_url"], owner_key(auth), public["model"]) as meter:
            session = meter.session(label, native_threads=continuation)
            isolation = {"home": fixture["home"], "frozen": list(fixture["frozen"]),
                         "codex_binary": manifest["binary"]["path"], "evaluation_token": session["token"],
                         "metered_base_url": session["base_url"]}
            if continuation:
                isolation["continuation"] = fixture["continuation"]
            overrides = app_server_cases.metered_override(public["name"], session["base_url"])
            app_server_cases._workflow_transport(Path(fixture["workspace"]),
                Path(fixture["home"]) / ".codex", isolation, overrides, suite=suite)
            # Interaction callbacks only check remaining capacity; actual wire sends
            # alone consume the durable request budget in MeteredResponses.
            def capacity(_kind):
                if len(budget.snapshot()["requests"]) >= request_limit:
                    raise BudgetError("workflow_request_budget_exhausted")
                return True
            status, native_thread, observations = app_server_cases.collect(
                case, Path(fixture["workspace"]), output / (label + ".jsonl"),
                output / (label + ".stderr"), Path(fixture["home"]) / ".codex", overrides,
                isolation=isolation, reserve_model_turn=capacity,
                **({"bind_native_thread": lambda thread: meter.bind_native(session["session_id"], thread)}
                   if continuation else {}))
            turns = [{"status": status, "interaction": observations}]
            expected = "interrupted" if args.case == "P6" else "completed"
            if status == expected:
                for number, step in enumerate(continuations, 1):
                    status, resumed, observation = app_server_cases.collect(
                        step, Path(fixture["workspace"]), output / (label + f"-{number}.jsonl"),
                        output / (label + f"-{number}.stderr"), Path(fixture["home"]) / ".codex", overrides,
                        resume_thread=native_thread, compact=args.case in {"P6", "T2"} and number == len(continuations),
                        isolation=isolation, reserve_model_turn=capacity,
                        **({"bind_native_thread": lambda thread: meter.bind_native(session["session_id"], thread)}
                           if continuation else {}))
                    if resumed != native_thread:
                        status = "native_failure"
                    turns.append({"status": status, "interaction": observation})
                    if status != "completed":
                        break
            if meter.denied_budget:
                status = "budget_exhausted"
            if getattr(meter, "denied_identity", False):
                status = "protection_failure"
        after = budget.snapshot()
        verdict = {"completed": "needs_review", "functional_failure": "failed_behavior",
                   "budget_exhausted": "blocked_budget", "protection_failure": "blocked_protection"}.get(
                       status, "blocked_native_execution")
        result = {"case_id": args.case, "phase": args.phase, "status": status,
                  "verdict": verdict,
                  "native_thread_id": native_thread, "budget_session_id": session["session_id"],
                  "sessions_consumed": len(after["sessions"]), "requests_consumed": len(after["requests"]),
                  "source": identity, "component_sources": manifest["profiles"][args.phase]["sources"],
                  "fixture_sha256": suite_digest, "interaction": observations, "turns": turns}
        path = output / (label + ".summary.json")
        with path.open("x") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if status != "completed":
            raise SystemExit(1)
