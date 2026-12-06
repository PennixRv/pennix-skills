import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/pennix-siyuan-knowledge/scripts/connection.py"


class SiyuanLifecycleTests(unittest.TestCase):
    def test_record_owner_keeps_codex_configuration_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "codex"
            home.mkdir()
            config = home / "config.toml"
            config.write_text('custom = "keep"\n[mcp_servers.other]\ncommand = "keep"\n')
            env = {**os.environ, "HOME": str(root), "XDG_CONFIG_HOME": str(root / "config"), "CODEX_HOME": str(home)}
            payload = {"target": "siyuan", "values": {"url": "https://notes.example.test/mcp", "default_notebook": "20260101000000-abcdefg"},
                       "secrets": {"api_token": "test-secret-token"}}
            payload["desired_digest"] = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

            def run(action, value=payload):
                result = subprocess.run([sys.executable, str(SCRIPT), "lifecycle", action, "--json"],
                                        input=json.dumps(value), capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("test-secret-token", result.stdout + result.stderr)
                return json.loads(result.stdout)

            self.assertEqual(run("configure")["state"], "current")
            self.assertEqual(tomllib.loads(config.read_text())["mcp_servers"], {"other": {"command": "keep"}})
            self.assertEqual(run("inspect")["state"], "current")
            run("configure")
            run("unconfigure", {"target": "siyuan"})
            after = tomllib.loads(config.read_text())
            self.assertEqual(after["custom"], "keep")
            self.assertEqual(after["mcp_servers"], {"other": {"command": "keep"}})

    def test_explicit_adoption_requires_identical_connection_and_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / "config/pennix-siyuan"
            private.mkdir(parents=True, mode=0o700)
            record = {"schema": 1, "url": "https://notes.example.test/mcp", "api_token": "test-only-token", "default_notebook": "20260101000000-abcdefg"}
            connection = private / "connection.json"
            connection.write_text(json.dumps(record))
            connection.chmod(0o600)
            payload = {"target": "siyuan", "values": {key: record[key] for key in ("url", "default_notebook")}, "secrets": {"api_token": record["api_token"]}}
            payload["desired_digest"] = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            env = {**os.environ, "HOME": str(root), "XDG_CONFIG_HOME": str(root / "config"), "CODEX_HOME": str(root / "codex")}
            before = connection.read_bytes()
            for adopt, expected in [(False, 2), (True, 0)]:
                payload["adopt_existing"] = adopt
                result = subprocess.run([sys.executable, str(SCRIPT), "lifecycle", "configure", "--json"],
                                        input=json.dumps(payload), capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(connection.read_bytes(), before)


# Faults run in a separate process; every subsequent read uses the real CLI.
FAULT_RUNNER = """
import json, os, stat, sys
from pathlib import Path
script, action, fault = sys.argv[1:]
sys.path.insert(0, str(Path(script).parent))
import connection as owner
original = owner.replace_private
original_fsync = owner.os.fsync
original_sync_directory = owner.sync_directory
active_label = None
def fsync(descriptor):
    original_fsync(descriptor)
    if fault == 'file-sync:' + str(active_label) and stat.S_ISREG(os.fstat(descriptor).st_mode):
        os._exit(75)
def sync_directory(path=None):
    if fault == 'before-directory-sync:' + str(active_label):
        os._exit(75)
    original_sync_directory(path)
def replace(path, content, expected):
    global active_label
    if path == owner.operation_path():
        value = json.loads(content)
        label = 'journal-' + value['state']
        if value['direction'] == 'restore' and value['state'] == 'writing':
            label = 'journal-restore-writing'
        if 'before' not in value:
            label += '-clean'
    elif path == owner.connection_path():
        label = 'connection'
    elif path == owner.receipt_path():
        label = 'receipt'
    else:
        label = 'staging'
    active_label = label
    if fault == 'before:' + label:
        os._exit(75)
    if label == 'receipt' and fault in {'error:receipt', 'external:receipt', 'unrelated:receipt'}:
        if fault == 'external:receipt':
            connection = json.loads(owner.connection_path().read_bytes())
            connection['api_token'] = 'synthetic-external-secret'
            owner.connection_path().write_text(json.dumps(connection))
        elif fault == 'unrelated:receipt':
            receipt = json.loads(path.read_bytes())
            receipt['unrelated'] = 'concurrent'
            path.write_text(json.dumps(receipt))
        if fault != 'unrelated:receipt':
            raise OSError('synthetic-secret-in-error')
    if label == 'connection' and fault == 'external:connection':
        connection = json.loads(path.read_bytes())
        connection['api_token'] = 'synthetic-external-secret'
        path.write_text(json.dumps(connection))
    original(path, content, expected)
    if fault == 'external:' + label:
        connection = json.loads(owner.connection_path().read_bytes())
        connection['api_token'] = 'synthetic-external-secret'
        owner.connection_path().write_text(json.dumps(connection))
    if fault == 'after:' + label:
        os._exit(75)
owner.replace_private = replace
owner.os.fsync = fsync
owner.sync_directory = sync_directory
sys.argv = [script, 'lifecycle', action, '--json']
raise SystemExit(owner.main())
"""


class PairedRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.bind_home(self.temporary.name)

    def bind_home(self, directory):
        self.root = Path(directory)
        self.private = self.root / "config/pennix-siyuan"
        self.connection = self.private / "connection.json"
        self.receipt = self.private / ".pennix-lifecycle.json"
        self.journal = self.private / ".pennix-lifecycle-operation.json"
        self.lock = self.private / ".pennix-lifecycle.lock"
        self.env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root),
                    "XDG_CONFIG_HOME": str(self.root / "config"), "CODEX_HOME": str(self.root / "codex"),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def payload(self, operation="configure", identity="paired-probe", token="synthetic-new-secret"):
        value = {"target": "siyuan", "values": {"url": "https://notes.example.test/mcp",
                                             "default_notebook": "20260101000000-abcdefg"},
                 "secrets": {"api_token": token}}
        value["desired_digest"] = hashlib.sha256(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return {**value, "paired": True, "operation": operation, "operation_id": identity, "protocol_version": 1}

    def envelope(self, payload):
        return {key: payload[key] for key in
                ("target", "paired", "operation", "operation_id", "protocol_version", "desired_digest")
                if key in payload}

    def run_owner(self, action, payload, *, code=0, fault=None):
        command = [sys.executable, "-B", str(SCRIPT), "lifecycle", action, "--json"]
        if fault:
            command = [sys.executable, "-B", "-c", FAULT_RUNNER, str(SCRIPT), action, fault]
        process = subprocess.run(command, input=json.dumps(payload), capture_output=True, text=True,
                                 env=self.env, timeout=10)
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        for secret in ("synthetic-old-secret", "synthetic-new-secret", "synthetic-external-secret",
                       "synthetic-secret-in-error"):
            self.assertNotIn(secret, process.stdout + process.stderr)
        self.assertEqual(process.stderr, "")
        if code == 75:
            self.assertEqual(process.stdout, "")
            return None
        reply = json.loads(process.stdout)
        self.assertIn("paired-recovery", reply["capabilities"])
        if "transaction" in reply:
            self.assertEqual(set(reply["transaction"]), {"operation_id", "operation", "state", "effect"})
        self.assertFalse({"before", "after", "secrets", "api_token"}.intersection(reply))
        return reply

    def baseline(self):
        payload = self.payload(token="synthetic-old-secret")
        payload.pop("paired")
        self.run_owner("configure", payload)
        return payload

    def file_pair(self):
        return tuple(path.read_bytes() if path.exists() else None for path in (self.connection, self.receipt))

    def private_bytes(self):
        return {path.name: path.read_bytes() for path in self.private.iterdir()}

    def assert_terminal(self, state):
        value = json.loads(self.journal.read_bytes())
        self.assertEqual(value["state"], state)
        self.assertNotIn("before", value)
        self.assertNotIn("after", value)
        self.assertNotIn("synthetic-", self.journal.read_text())

    def test_validate_is_read_only_and_paired_success_is_explicitly_settled(self):
        payload = self.payload()
        reply = self.run_owner("validate", payload)
        self.assertEqual(reply["effect"], "none")
        self.assertEqual(list(self.root.iterdir()), [])
        reply = self.run_owner("configure", payload)
        self.assertEqual((reply["state"], reply["effect"]), ("current", "changed"))
        self.assertEqual(reply["transaction"]["state"], "pending")
        self.assertEqual(self.private.stat().st_mode & 0o777, 0o700)
        for path in self.private.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        journal = json.loads(self.journal.read_bytes())
        self.assertIn(b"synthetic-new-secret", base64.b64decode(journal["after"][0]))
        snapshot = self.private_bytes()
        self.assertEqual(self.run_owner("inspect", {"target": "siyuan"})["state"], "pending")
        self.assertEqual(self.run_owner("inspect", self.envelope(payload))["transaction"]["state"], "pending")
        self.assertEqual(self.run_owner("validate", payload)["transaction"]["state"], "pending")
        self.assertEqual(self.private_bytes(), snapshot)
        reply = self.run_owner("complete", self.envelope(payload))
        self.assertEqual((reply["state"], reply["transaction"]["state"]), ("current", "completed"))
        self.assert_terminal("completed")
        after = self.private_bytes()
        self.run_owner("complete", self.envelope(payload))
        self.assertEqual(self.private_bytes(), after)
        self.assertEqual(self.run_owner("inspect", {})["state"], "current")

    def test_noop_configure_and_absent_unconfigure_still_have_pending_identity(self):
        self.baseline()
        configure = self.payload(token="synthetic-old-secret")
        before = self.file_pair()
        reply = self.run_owner("configure", configure)
        self.assertEqual((reply["effect"], reply["transaction"]["state"]), ("none", "pending"))
        self.assertEqual(self.file_pair(), before)
        self.run_owner("complete", self.envelope(configure))
        remove = self.payload("unconfigure", identity="remove", token="synthetic-old-secret")
        self.assertEqual(self.run_owner("unconfigure", remove)["state"], "absent")
        self.run_owner("complete", self.envelope(remove))
        absent = {"target": "siyuan", "paired": True, "operation": "unconfigure", "operation_id": "absent"}
        reply = self.run_owner("unconfigure", absent)
        self.assertEqual((reply["state"], reply["effect"]), ("absent", "none"))
        self.assertEqual(self.run_owner("inspect", {})["state"], "pending")
        self.run_owner("restore", absent)
        self.assert_terminal("restored")

    def test_every_forward_checkpoint_can_restore_or_resume_after_process_exit(self):
        faults = ("after:journal-prepared", "after:journal-writing", "before:connection", "after:connection",
                  "before:receipt", "after:receipt", "after:journal-pending")
        for operation in ("configure", "unconfigure"):
            for fault in faults:
                for recovery in ("restore", "resume"):
                    with self.subTest(operation=operation, fault=fault, recovery=recovery):
                        with tempfile.TemporaryDirectory() as directory:
                            self.bind_home(directory)
                            self.baseline()
                            before = self.file_pair()
                            payload = self.payload(operation, token=(
                                "synthetic-old-secret" if operation == "unconfigure" else "synthetic-new-secret"))
                            self.run_owner(operation, payload, code=75, fault=fault)
                            reply = self.run_owner("inspect", self.envelope(payload))
                            self.assertEqual(reply["transaction"]["operation_id"], payload["operation_id"])
                            self.assertIn(reply["transaction"]["state"], {"prepared", "writing", "pending"})
                            self.assertEqual(self.run_owner("inspect", {})["state"], "pending")
                            if recovery == "restore":
                                reply = self.run_owner("restore", self.envelope(payload))
                                self.assertEqual(reply["effect"], "restored")
                                self.assertEqual(self.file_pair(), before)
                                self.assert_terminal("restored")
                                terminal = self.private_bytes()
                                self.run_owner("restore", self.envelope(payload))
                                self.run_owner(operation, payload)
                                self.assertEqual(self.private_bytes(), terminal)
                            else:
                                reply = self.run_owner(operation, payload)
                                self.assertEqual(reply["transaction"]["state"], "pending")
                                self.assertEqual(reply["effect"], "changed")
                                self.run_owner("complete", self.envelope(payload))
                                self.assert_terminal("completed")
                                self.assertEqual(self.run_owner("inspect", {})["state"],
                                                 "current" if operation == "configure" else "missing")

    def test_atomic_file_and_directory_sync_boundaries_recover_without_leaving_secret_staging(self):
        faults = ("file-sync:journal-prepared", "file-sync:journal-writing", "file-sync:connection",
                  "file-sync:receipt", "before-directory-sync:connection", "before-directory-sync:receipt",
                  "file-sync:journal-pending", "file-sync:journal-completed",
                  "file-sync:journal-completed-clean", "file-sync:journal-restored",
                  "file-sync:journal-restored-clean")
        scenarios = [("configure", fault) for fault in faults]
        scenarios.extend(("unconfigure", f"before-directory-sync:{name}") for name in ("connection", "receipt"))
        for operation, fault in scenarios:
            with self.subTest(operation=operation, fault=fault), tempfile.TemporaryDirectory() as directory:
                self.bind_home(directory)
                self.baseline()
                payload = self.payload(operation, token=(
                    "synthetic-old-secret" if operation == "unconfigure" else "synthetic-new-secret"))
                if "journal-completed" in fault or "journal-restored" in fault:
                    self.run_owner("configure", payload)
                    action = "complete" if "journal-completed" in fault else "restore"
                    self.run_owner(action, self.envelope(payload), code=75, fault=fault)
                else:
                    action = operation
                    self.run_owner(action, payload, code=75, fault=fault)
                reply = self.run_owner("inspect", self.envelope(payload))
                if fault == "file-sync:journal-prepared":
                    self.assertNotIn("transaction", reply)
                    self.run_owner("configure", payload)
                    self.run_owner("complete", self.envelope(payload))
                elif action in {"complete", "restore"}:
                    self.run_owner(action, self.envelope(payload))
                else:
                    self.run_owner(operation, payload)
                    self.run_owner("complete", self.envelope(payload))
                self.assert_terminal("restored" if action == "restore" else "completed")
                expected = {".pennix-lifecycle.lock", ".pennix-lifecycle-operation.json"}
                if operation == "configure" or action == "restore":
                    expected.update({"connection.json", ".pennix-lifecycle.json"})
                self.assertEqual(set(self.private_bytes()), expected)

    def test_every_restore_checkpoint_and_terminal_cleanup_can_restart(self):
        faults = ("after:journal-restore-writing", "before:connection", "after:connection", "before:receipt",
                  "after:receipt", "after:journal-restored", "after:journal-restored-clean")
        for operation in ("configure", "unconfigure"):
            for index, fault in enumerate(faults):
                with self.subTest(operation=operation, fault=fault):
                    self.baseline()
                    before = self.file_pair()
                    payload = self.payload(operation, identity=f"restore-{operation}-{index}", token=(
                        "synthetic-old-secret" if operation == "unconfigure" else "synthetic-new-secret"))
                    self.run_owner(operation, payload)
                    self.run_owner("restore", self.envelope(payload), code=75, fault=fault)
                    observed = self.run_owner("inspect", self.envelope(payload))
                    self.assertIn(observed["transaction"]["state"], {"writing", "restored"})
                    self.run_owner("restore", self.envelope(payload))
                    self.assertEqual(self.file_pair(), before)
                    self.assert_terminal("restored")

    def test_complete_receipt_loss_is_durable_before_secret_cleanup(self):
        for index, fault in enumerate(("before:journal-completed", "after:journal-completed",
                                       "before:journal-completed-clean", "after:journal-completed-clean")):
            with self.subTest(fault=fault):
                self.baseline()
                payload = self.payload(identity=f"complete-{index}")
                self.run_owner("configure", payload)
                after = self.file_pair()
                self.run_owner("complete", self.envelope(payload), code=75, fault=fault)
                reply = self.run_owner("inspect", self.envelope(payload))
                self.assertIn(reply["transaction"]["state"], {"pending", "completed"})
                self.run_owner("complete", self.envelope(payload))
                self.assertEqual(self.file_pair(), after)
                self.assert_terminal("completed")
                self.assertEqual(self.run_owner("restore", self.envelope(payload), code=2)["state"], "unknown")
                self.assertEqual(self.file_pair(), after)

    def test_external_change_during_terminal_commit_preserves_the_private_baseline(self):
        self.baseline()
        payload = self.payload()
        self.run_owner("configure", payload)
        after = self.connection.read_bytes()
        reply = self.run_owner("complete", self.envelope(payload), code=2, fault="external:journal-completed")
        self.assertEqual(reply["state"], "unknown")
        self.assertIn("before", json.loads(self.journal.read_bytes()))
        self.assertEqual(json.loads(self.connection.read_bytes())["api_token"], "synthetic-external-secret")
        self.run_owner("inspect", self.envelope(payload), code=2)
        self.connection.write_bytes(after)
        self.run_owner("complete", self.envelope(payload))
        self.assert_terminal("completed")

    def test_terminal_cleanup_preserves_unknown_staging_and_symlink_targets(self):
        payload = self.payload()
        self.run_owner("configure", payload)
        unknown = []
        for target in (self.connection, self.receipt, self.journal):
            path = target.with_name(f".{target.name}.external")
            path.write_bytes(b"unrelated private data")
            path.chmod(0o600)
            unknown.append(path)
        external = self.root / "external"
        external.write_bytes(b"preserve external data")
        link = self.private / ".connection.json.external-link"
        link.symlink_to(external)
        self.run_owner("complete", self.envelope(payload))
        for path in unknown:
            self.assertEqual(path.read_bytes(), b"unrelated private data")
        self.assertTrue(link.is_symlink())
        self.assertEqual(external.read_bytes(), b"preserve external data")
        self.assert_terminal("completed")

    def test_adoption_orphaned_removal_and_noncanonical_baselines_restore_exactly(self):
        self.private.mkdir(parents=True, mode=0o700)
        payload = self.payload()
        record = {"schema": 1, **payload["values"], **payload["secrets"]}
        self.connection.write_text(json.dumps(record, indent=4))
        self.connection.chmod(0o600)
        before = self.file_pair()
        self.run_owner("configure", payload, code=2)
        payload["adopt_existing"] = True
        self.run_owner("configure", payload)
        self.assertEqual(self.connection.read_bytes(), before[0])
        reply = self.run_owner("restore", self.envelope(payload))
        self.assertEqual(reply["state"], "adoptable")
        self.assertEqual(self.file_pair(), before)
        payload["operation_id"] = "adopt-again"
        self.run_owner("configure", payload)
        self.run_owner("complete", self.envelope(payload))
        receipt = json.loads(self.receipt.read_bytes())
        self.receipt.write_text(json.dumps(receipt, indent=4))
        before = self.file_pair()
        payload = self.payload(identity="change")
        self.run_owner("configure", payload)
        self.run_owner("restore", self.envelope(payload))
        self.assertEqual(self.file_pair(), before)
        self.connection.unlink()
        orphan = self.file_pair()
        removal = {"target": "siyuan", "paired": True, "operation": "unconfigure", "operation_id": "orphan"}
        self.run_owner("unconfigure", removal)
        self.assertEqual(self.run_owner("restore", removal)["state"], "orphaned")
        self.assertEqual(self.file_pair(), orphan)

    def test_invalid_removal_candidate_and_oversized_record_are_rejected_before_writes(self):
        payload = self.payload()
        payload["values"]["url"] = "https://" + "a" * 65536 + ".example/mcp"
        canonical = {key: payload[key] for key in ("target", "values", "secrets")}
        payload["desired_digest"] = hashlib.sha256(
            json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.run_owner("configure", payload, code=2)
        self.assertEqual(list(self.root.iterdir()), [])
        self.baseline()
        before = self.private_bytes()
        removal = self.payload("unconfigure")
        self.run_owner("validate", removal, code=2)
        self.run_owner("unconfigure", removal, code=2)
        self.assertEqual(self.private_bytes(), before)

    def test_wrong_identity_candidate_protocol_and_legacy_writes_are_rejected_without_mutation(self):
        payload = self.payload()
        self.run_owner("configure", payload)
        snapshot = self.private_bytes()
        cases = [
            ("inspect", {**self.envelope(payload), "operation_id": "other"}),
            ("restore", {**self.envelope(payload), "operation": "unconfigure"}),
            ("complete", {**self.envelope(payload), "desired_digest": "0" * 64}),
            ("configure", {**payload, "secrets": {"api_token": "synthetic-old-secret"}}),
            ("configure", {**payload, "operation": "unconfigure"}),
            ("validate", {**payload, "operation_id": ""}),
            ("validate", {**payload, "operation": []}),
            ("validate", {**payload, "protocol_version": 2}),
            ("validate", {**payload, "protocol_version": True}),
            ("configure", {**payload, "paired": "true"}),
            ("complete", {**self.envelope(payload), "paired": False}),
            ("configure", {**payload, "paired": False}),
            ("unconfigure", {"target": "siyuan"}),
            ("validate", {**payload, "paired": False}),
        ]
        for action, candidate in cases:
            with self.subTest(action=action, candidate=candidate):
                reply = self.run_owner(action, candidate, code=2)
                self.assertEqual(reply["effect"], "none")
                self.assertNotIn("transaction", reply)
                self.assertEqual(self.private_bytes(), snapshot)

    def test_unknown_operations_do_not_inherit_terminal_effect(self):
        payload = self.payload()
        self.run_owner("configure", payload)
        self.run_owner("complete", self.envelope(payload))
        other = {**self.envelope(payload), "operation_id": "not-executed"}
        reply = self.run_owner("inspect", other)
        self.assertEqual(reply["effect"], "none")
        self.assertNotIn("transaction", reply)
        self.run_owner("complete", other, code=2)
        self.run_owner("restore", other, code=2)
        self.run_owner("configure", {**payload, "operation": "unconfigure"}, code=2)
        self.assert_terminal("completed")

    def test_external_managed_fields_are_never_overwritten_and_can_be_reconciled(self):
        self.baseline()
        payload = self.payload()
        self.run_owner("configure", payload)
        after = self.file_pair()
        for path, value in (
                (self.connection, {**json.loads(after[0]), "api_token": "synthetic-external-secret"}),
                (self.receipt, {**json.loads(after[1]), "desired_digest": "f" * 64}),
                (self.receipt, {**json.loads(after[1]), "owner": "external"})):
            with self.subTest(path=path.name, value=value):
                path.write_text(json.dumps(value))
                changed = self.private_bytes()
                for action in ("inspect", "complete", "restore", "configure"):
                    candidate = payload if action == "configure" else self.envelope(payload)
                    reply = self.run_owner(action, candidate, code=2)
                    self.assertEqual((reply["state"], reply["effect"]), ("unknown", "unknown"))
                    self.assertEqual(self.private_bytes(), changed)
                for file, content in zip((self.connection, self.receipt), after):
                    file.write_bytes(content)
        self.run_owner("restore", self.envelope(payload))
        self.assertEqual(json.loads(self.connection.read_bytes())["api_token"], "synthetic-old-secret")

    def test_unrelated_receipt_fields_survive_configure_complete_remove_and_restore(self):
        self.baseline()
        receipt = json.loads(self.receipt.read_bytes())
        receipt["unrelated"] = {"keep": 1}
        self.receipt.write_text(json.dumps(receipt))
        payload = self.payload()
        self.run_owner("configure", payload)
        receipt = json.loads(self.receipt.read_bytes())
        self.assertEqual(receipt["unrelated"], {"keep": 1})
        receipt["unrelated"] = {"keep": 2}
        self.receipt.write_text(json.dumps(receipt))
        self.run_owner("restore", self.envelope(payload))
        self.assertEqual(json.loads(self.receipt.read_bytes())["unrelated"], {"keep": 2})
        remove = self.payload("unconfigure", identity="remove", token="synthetic-old-secret")
        self.run_owner("unconfigure", remove)
        self.assertEqual(json.loads(self.receipt.read_bytes()), {"unrelated": {"keep": 2}})
        receipt = {"unrelated": {"keep": 3}, "new_field": True}
        self.receipt.write_text(json.dumps(receipt))
        self.run_owner("restore", self.envelope(remove))
        self.assertEqual(json.loads(self.receipt.read_bytes())["unrelated"], {"keep": 3})
        self.assertTrue(json.loads(self.receipt.read_bytes())["new_field"])
        remove["operation_id"] = "remove-completely"
        self.run_owner("unconfigure", remove)
        self.run_owner("complete", self.envelope(remove))
        self.assertEqual(self.run_owner("inspect", {})["state"], "missing")
        self.assertEqual(json.loads(self.receipt.read_bytes()), receipt)

    def test_unrelated_concurrent_change_can_resume_without_replaying_the_first_file(self):
        self.baseline()
        payload = self.payload()
        reply = self.run_owner("configure", payload, code=2, fault="unrelated:receipt")
        self.assertEqual(reply["state"], "unknown")
        connection = self.connection.read_bytes()
        self.assertEqual(self.run_owner("inspect", self.envelope(payload))["state"], "pending")
        self.run_owner("configure", payload)
        self.assertEqual(self.connection.read_bytes(), connection)
        self.assertEqual(json.loads(self.receipt.read_bytes())["unrelated"], "concurrent")
        self.run_owner("complete", self.envelope(payload))

    def test_legacy_rollback_uses_the_same_conditional_file_boundary(self):
        self.baseline()
        before = self.file_pair()
        payload = self.payload()
        payload.pop("paired")
        reply = self.run_owner("configure", payload, code=2, fault="error:receipt")
        self.assertEqual(reply["effect"], "restored")
        self.assertEqual(self.file_pair(), before)
        reply = self.run_owner("configure", payload, code=2, fault="external:receipt")
        self.assertEqual((reply["state"], reply["effect"]), ("unknown", "unknown"))
        self.assertEqual(json.loads(self.connection.read_bytes())["api_token"], "synthetic-external-secret")
        self.assertEqual(self.receipt.read_bytes(), before[1])
        self.assertFalse(self.journal.exists())

    def test_external_change_before_atomic_replacement_is_not_overwritten(self):
        self.baseline()
        payload = self.payload()
        reply = self.run_owner("configure", payload, code=2, fault="external:connection")
        self.assertEqual(reply["state"], "unknown")
        self.assertEqual(json.loads(self.connection.read_bytes())["api_token"], "synthetic-external-secret")
        self.assertIn("before", json.loads(self.journal.read_bytes()))

    def test_all_owner_actions_obey_the_same_real_file_lock(self):
        self.baseline()
        payload = self.payload()
        self.run_owner("configure", payload)
        before = self.private_bytes()
        with self.lock.open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for action in ("inspect", "validate", "configure", "unconfigure", "complete", "restore"):
                with self.subTest(action=action):
                    candidate = payload if action in {"configure", "validate"} else self.envelope(payload)
                    if action == "unconfigure":
                        candidate = {"target": "siyuan"}
                    self.run_owner(action, candidate, code=2)
                    self.assertEqual(self.private_bytes(), before)
        self.run_owner("restore", self.envelope(payload))

    def test_unsafe_private_paths_block_recovery_without_following_symlinks(self):
        self.baseline()
        payload = self.payload()
        self.run_owner("configure", payload)
        for path in (self.connection, self.receipt, self.journal, self.lock):
            with self.subTest(path=path.name):
                content = path.read_bytes()
                other = self.root / "external-file"
                other.write_bytes(content)
                other.chmod(0o600)
                path.unlink()
                path.symlink_to(other)
                self.run_owner("restore", self.envelope(payload), code=2)
                self.assertTrue(path.is_symlink())
                self.assertEqual(other.read_bytes(), content)
                path.unlink()
                path.write_bytes(content)
                path.chmod(0o600)
                path.chmod(0o644)
                self.run_owner("restore", self.envelope(payload), code=2)
                self.assertEqual(path.read_bytes(), content)
                path.chmod(0o600)
                path.unlink()
                os.mkfifo(path, mode=0o600)
                self.run_owner("restore", self.envelope(payload), code=2)
                path.unlink()
                path.write_bytes(content)
                path.chmod(0o600)
        self.private.chmod(0o755)
        self.run_owner("restore", self.envelope(payload), code=2)
        self.private.chmod(0o700)
        moved = self.private.with_name("private-original")
        self.private.rename(moved)
        self.private.symlink_to(moved, target_is_directory=True)
        self.run_owner("restore", self.envelope(payload), code=2)
        self.assertTrue(self.private.is_symlink())
        self.private.unlink()
        moved.rename(self.private)
        self.run_owner("restore", self.envelope(payload))

    def test_malformed_recovery_records_fail_without_tracebacks_or_writes(self):
        payload = self.payload()
        self.run_owner("configure", payload)
        original = json.loads(self.journal.read_bytes())
        malformed = [
            {**original, "state": []},
            {**original, "effect": {}},
            {**original, "operation": []},
            {**original, "before": ["invalid base64", None]},
            {**original, "before_fingerprint": ["invalid", None]},
            {key: value for key, value in original.items() if key != "after"},
        ]
        before = self.file_pair()
        for value in malformed:
            with self.subTest(value=value):
                self.journal.write_text(json.dumps(value))
                frozen = self.journal.read_bytes()
                self.run_owner("restore", self.envelope(payload), code=2)
                self.assertEqual(self.file_pair(), before)
                self.assertEqual(self.journal.read_bytes(), frozen)
