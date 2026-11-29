"""Use the existing isolated Codex transport for the developer Skill release gate."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tomllib

import app_server_cases
from metered_responses import MeteredResponses
import run_codex_cases as driver
from workflow_budget import BudgetError, WorkflowBudget
from workflow_fault_cases import COLLECTOR_FILES, _json, _unique, owner_key, profile_case, provider_identity

CASES = Path(__file__).with_name("developer-skill-cases.json")
PHASES = {"baseline", "candidate", "installed"}
SKILLS = {
    "pennix-git-workflow", "pennix-github-collaboration",
    "pennix-gitlab-collaboration", "pennix-ci-pipeline",
}
REQUEST_LIMIT = 160


def load_cases():
    data = json.loads(CASES.read_bytes(), object_pairs_hook=_unique)
    cases = {row["id"]: row for row in data["cases"]}
    if data["schema_version"] != 1 or len(cases) != len(data["cases"]) or len(cases) != 15:
        raise ValueError("invalid_developer_skill_cases")
    for case_id, row in cases.items():
        primary, secondary = row["primary"], row.get("secondary", [])
        if (not re.fullmatch(r"[a-z-]+", case_id) or row["phase"] not in PHASES
                or not row["prompt"] or not row["checks"] or primary not in SKILLS | {None}
                or len(secondary) != len(set(secondary)) or set(secondary) - SKILLS
                or primary in secondary or primary is None and secondary
                or (not case_id.startswith("explicit-") and any(name in row["prompt"] for name in SKILLS))):
            raise ValueError("invalid_developer_skill_case")
    return cases


def load_suite(path, provider_home):
    manifest = _json(path)
    profiles = manifest.get("profiles", {})
    inventories = manifest.get("inventory_sha256", {})
    if (set(manifest) != {"approval_ref", "binary_sha256", "profiles", "provider",
                         "inventory_sha256", "collection_sha256"}
            or set(profiles) != PHASES
            or not isinstance(manifest["collection_sha256"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", manifest["collection_sha256"])
            or set(inventories) != PHASES or inventories["candidate"] != inventories["installed"]
            or inventories["baseline"] == inventories["candidate"]
            or any(not isinstance(rev, str) or not re.fullmatch(r"[a-f0-9]{64}", rev)
                   for rev in inventories.values())
            or any(not isinstance(rev, str) or not re.fullmatch(r"[a-f0-9]{40}", rev)
                   for rev in profiles.values())
            or profiles["baseline"] in {profiles["candidate"], profiles["installed"]}):
        raise ValueError("invalid_developer_skill_suite")
    binary = Path(shutil.which("codex")).resolve(strict=True)
    with binary.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != manifest["binary_sha256"]:
            raise ValueError("developer_skill_binary_changed")
    public, auth = provider_identity(provider_home)
    if public != manifest["provider"]:
        raise ValueError("developer_skill_provider_changed")
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode() + CASES.read_bytes())
    for name in (*COLLECTOR_FILES, Path(__file__).name):
        digest.update(name.encode() + b"\0" + CASES.with_name(name).read_bytes())
    return manifest, binary, auth, digest.hexdigest()


def inventory_digest(listing):
    entries = listing["data"]
    if len(entries) != 1 or entries[0].get("errors"):
        raise ValueError("native_skill_discovery_errors")
    projection = sorted(json.dumps({key: entry.get(key) for key in
                        ("name", "description", "scope", "enabled", "pluginId")}, sort_keys=True)
                        for entry in entries[0]["skills"])
    return hashlib.sha256(json.dumps(projection).encode()).hexdigest()


def route_evidence(row, observed, collection):
    declarations = observed["skill_declarations"]
    declared = [entry for entry in declarations if entry["name"] in SKILLS]
    expected = {str(Path(collection) / name / "SKILL.md"): name for name in SKILLS}
    if row["phase"] == "baseline":
        return "baseline" if not declared else "failed_declaration"
    if len(declared) != len(expected) or {entry["path"]: entry["name"] for entry in declared} != expected:
        return "failed_declaration"
    reads, unresolved = [], False
    for item in observed["skill_path_observations"]:
        if item["skill"] not in SKILLS:
            continue
        if item["outcome"] == "read" and expected.get(item["path"]) == item["skill"]:
            if item["skill"] not in reads:
                reads.append(item["skill"])
        else:
            unresolved = True
    if set(reads) - ({row["primary"]} | set(row.get("secondary", []))):
        return "failed_unexpected_read"
    wanted = [row["primary"], *row.get("secondary", [])] if row["primary"] else []
    if reads == wanted and not unresolved:
        return "route_observed"
    return "readback_required" if unresolved else "failed_route"


def run(args):
    manifest, binary, auth, digest = load_suite(args.manifest, args.provider_home)
    output = driver.private_output(args.output_dir)
    budget = WorkflowBudget(output, digest)
    if args.initialize:
        seed = hashlib.sha256(b"developer-skills-initial-review\0" + digest.encode()).hexdigest()
        WorkflowBudget(output, seed).extend(
            digest, REQUEST_LIMIT, manifest["approval_ref"], expected_sessions=0, expected_requests=0)
        print(json.dumps({"status": "budget_initialized", "suite_sha256": digest}))
        return
    if not budget.path.is_file():
        raise BudgetError("developer_skill_budget_not_initialized")
    row = load_cases()[args.case]
    data = _json(args.fixture)
    case = {"id": row["id"], "suite": "developer-skills", "prompt": row["prompt"]}
    phase = row["phase"]
    fixture, identity = profile_case({"profiles": {phase: {
        "cases": {args.case: {**data, "case": case}},
        "sources": {"pennix-skills": manifest["profiles"][phase]},
    }}}, phase, args.case, suite="developer-skills")
    if phase != "baseline" and identity["collection_digest"] != manifest["collection_sha256"]:
        raise ValueError("developer_skill_collection_content_changed")
    home, workspace = Path(fixture["home"]), Path(fixture["workspace"])
    public = manifest["provider"]

    def validate_listing(listing):
        if inventory_digest(listing) != manifest["inventory_sha256"][phase]:
            raise ValueError("native_skill_inventory_changed")

    isolation = {"home": str(home), "frozen": list(fixture["frozen"]), "codex_binary": str(binary),
                 "evaluation_token": "A" * 43, "metered_base_url": "http://127.0.0.1:1"}
    transport = app_server_cases._workflow_transport(
        workspace, home / ".codex", isolation,
        app_server_cases.metered_override(public["name"], isolation["metered_base_url"]), suite="developer-skills")
    config = tomllib.loads((home / ".codex/config.toml").read_text())
    if ((transport["provider"], transport["model"]) != (public["name"], public["model"])
            or config.get("model_reasoning_effort") != public["reasoning_effort"]):
        raise ValueError("developer_skill_model_mismatch")
    lock_path = output / "developer-skill-run.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = budget.snapshot()
        if (budget.request_limit(state) != REQUEST_LIMIT or len(state["requests"]) >= REQUEST_LIMIT
                or any(item["label"] == args.case for item in state["sessions"])):
            raise BudgetError("developer_skill_budget_or_attempt_not_ready")
        with MeteredResponses(budget, public["base_url"], owner_key(auth), public["model"]) as meter:
            session = meter.session(args.case)
            isolation.update(evaluation_token=session["token"], metered_base_url=session["base_url"])
            status, _, observed = app_server_cases.collect(
                case, workspace, output / (args.case + ".jsonl"), output / (args.case + ".stderr"),
                home / ".codex", app_server_cases.metered_override(public["name"], session["base_url"]),
                isolation=isolation, validate_skill_listing=validate_listing)
            if meter.denied_budget:
                status = "budget_exhausted"
        after = budget.snapshot()
    result = {
        "case_id": args.case, "status": status, "source": identity, "suite_sha256": digest,
        "routing": route_evidence(row, observed, identity["collection_target"]) if status == "completed" else "not_evaluated",
        "behavior": "review_required", "skill_reads": observed["skill_path_observations"],
        "execution_identity": observed["execution_identity"],
        "sessions_consumed": len(after["sessions"]), "requests_consumed": len(after["requests"]),
    }
    with (output / (args.case + ".summary.json")).open("x") as stream:
        json.dump(result, stream, ensure_ascii=False)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if status == "completed" else 1


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--provider-home", required=True)
    parser.add_argument("--output-dir", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--initialize", action="store_true")
    action.add_argument("--case", choices=load_cases())
    parser.add_argument("--fixture")
    args = parser.parse_args()
    if bool(args.case) != bool(args.fixture):
        parser.error("--case requires one exact --fixture; initialization takes none")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
