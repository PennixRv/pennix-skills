from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from workflow_budget import MAX_REQUEST_LIMIT, BudgetError, WorkflowBudget

DIGEST = "a" * 64


def reserve(directory, session):
    try:
        return WorkflowBudget(directory, DIGEST).reserve_request(session, "responses")
    except BudgetError:
        return None


def reserve_child(arguments):
    directory, root, parent, child = arguments
    try:
        return WorkflowBudget(directory, DIGEST).reserve_native_child(root, parent, child)
    except BudgetError:
        return None


class WorkflowBudgetTests(unittest.TestCase):
    def test_missing_named_slots_are_atomic_and_keep_all_used_reservations(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            session = budget.reserve_session("installed:codex")
            budget.reserve_request(session, "responses")
            before = budget.snapshot()
            filled = budget.reserve_missing_sessions(("installed:codex", "installed:paseo"))
            state = budget.snapshot()
            self.assertEqual(filled["installed:codex"], session)
            self.assertEqual(state["requests"], before["requests"])
            self.assertEqual(state["sessions"][:1], before["sessions"])
            self.assertEqual(budget.reserve_missing_sessions(tuple(filled)), filled)
            self.assertEqual(budget.snapshot(), state)
            for number in range(14):
                budget.reserve_session("used:" + str(number))
            full = budget.path.read_bytes()
            with self.assertRaisesRegex(BudgetError, "session_budget"):
                budget.reserve_missing_sessions(("new:first", "new:second"))
            self.assertEqual(budget.path.read_bytes(), full)

    def test_native_binding_is_durable_exact_and_child_first_request_is_reserved_once(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            root = budget.reserve_session("B3:collaboration")
            parent, child = "a" * 8 + "-aaaa-aaaa-aaaa-" + "a" * 12, "b" * 8 + "-bbbb-bbbb-bbbb-" + "b" * 12
            budget.bind_native(root, parent)
            budget.bind_native(root, parent)
            with ProcessPoolExecutor(max_workers=4) as pool:
                ids = list(pool.map(reserve_child, [(directory, root, parent, child)] * 8))
            self.assertEqual(len(set(ids)), 1)
            self.assertNotIn(None, ids)
            self.assertEqual(len(budget.snapshot()["sessions"]), 2)
            reopened = WorkflowBudget(directory, DIGEST)
            self.assertEqual(reopened.reserve_native_child(root, parent, child), ids[0])
            reopened.reserve_request(ids[0], "responses")
            reopened.reserve_request(ids[0], "compact")
            with self.assertRaisesRegex(BudgetError, "binding_changed"):
                reopened.bind_native(root, child)
            with self.assertRaisesRegex(BudgetError, "leaf_count"):
                reopened.reserve_native_child(root, parent, "c" * 8 + "-cccc-cccc-cccc-" + "c" * 12)
            with self.assertRaisesRegex(BudgetError, "unbound"):
                reopened.reserve_native_child(ids[0], child, "d" * 8 + "-dddd-dddd-dddd-" + "d" * 12)
            self.assertEqual(len(reopened.snapshot()["requests"]), 2)

    def test_native_child_cannot_cross_sixteen_sessions_or_bind_after_first_send(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            root = budget.reserve_session("B1:root")
            parent = "a" * 8 + "-aaaa-aaaa-aaaa-" + "a" * 12
            child = "b" * 8 + "-bbbb-bbbb-bbbb-" + "b" * 12
            budget.bind_native(root, parent)
            for index in range(15):
                budget.reserve_session("other:" + str(index))
            before = budget.path.read_bytes()
            with self.assertRaisesRegex(BudgetError, "session_budget"):
                budget.reserve_native_child(root, parent, child)
            self.assertEqual(budget.path.read_bytes(), before)
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            root = budget.reserve_session("legacy")
            budget.reserve_request(root, "responses")
            with self.assertRaisesRegex(BudgetError, "after_first_request"):
                budget.bind_native(root, parent)

    def test_reviewed_extension_preserves_original_marker_and_every_reservation(self):
        with tempfile.TemporaryDirectory() as directory:
            original = WorkflowBudget(directory, DIGEST)
            session = original.reserve_session("before:P1")
            original.reserve_request(session, "responses")
            before = original.snapshot()
            marker = (Path(directory) / "workflow-budget.lock").read_bytes()
            with self.assertRaisesRegex(BudgetError, "counts_changed"):
                original.extend("b" * 64, 160, "execution.md", expected_sessions=1, expected_requests=0)
            self.assertEqual(original.snapshot(), before)
            state = original.extend("b" * 64, 160, "execution.md", expected_sessions=1, expected_requests=1)
            self.assertEqual(state["sessions"], before["sessions"])
            self.assertEqual(state["requests"], before["requests"])
            self.assertEqual((Path(directory) / "workflow-budget.lock").read_bytes(), marker)
            updated = WorkflowBudget(directory, "b" * 64)
            for number in range(2, 161):
                self.assertEqual(updated.reserve_request(session, "responses"), number)
            with self.assertRaisesRegex(BudgetError, "request_budget_exhausted"):
                updated.reserve_request(session, "compact")
            with self.assertRaisesRegex(BudgetError, "mismatch"):
                original.snapshot()
            self.assertEqual(len(updated.snapshot()["requests"]), 160)

    def test_extension_committed_before_directory_sync_failure_recovers_without_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            original = WorkflowBudget(directory, DIGEST)
            original.reserve_session("fixture")
            native_fsync = os.fsync
            def fsync(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    raise OSError("synthetic extension sync failure")
                native_fsync(fd)
            with mock.patch("workflow_budget.os.fsync", side_effect=fsync):
                with self.assertRaises(OSError):
                    original.extend("b" * 64, 160, "execution.md", expected_sessions=1, expected_requests=0)
            state = WorkflowBudget(directory, "b" * 64).snapshot()
            self.assertEqual(state["suite_digest"], DIGEST)
            self.assertEqual(state["extension"]["request_limit"], 160)
            self.assertEqual(len(state["sessions"]), 1)
            self.assertEqual(state["requests"], [])

    def test_bad_extensions_never_write_or_relax_the_original_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            budget.reserve_session("fixture")
            before = budget.path.read_bytes()
            for limit in (True, 48, MAX_REQUEST_LIMIT + 1, -1):
                with self.assertRaisesRegex(BudgetError, "invalid_reviewed"):
                    budget.extend("b" * 64, limit, "execution.md", expected_sessions=1, expected_requests=0)
                self.assertEqual(budget.path.read_bytes(), before)

    def test_second_review_preserves_first_extension_and_binds_the_new_collector(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            session = budget.reserve_session("fixture")
            budget.reserve_request(session, "responses")
            first = budget.extend("b" * 64, 160, "execution.md", expected_sessions=1, expected_requests=1)
            updated = WorkflowBudget(directory, "b" * 64)
            updated.reserve_request(session, "compact")
            reviewed = updated.extend("c" * 64, 256, "execution.md", expected_sessions=1, expected_requests=2)
            self.assertEqual(reviewed["extension"], first["extension"])
            self.assertEqual(reviewed["requests"][:1], first["requests"])
            current = WorkflowBudget(directory, "c" * 64)
            self.assertEqual(current.request_limit(current.snapshot()), 256)
            for number in range(3, 257):
                self.assertEqual(current.reserve_request(session, "responses"), number)
            with self.assertRaisesRegex(BudgetError, "request_budget_exhausted"):
                current.reserve_request(session, "responses")
            with self.assertRaisesRegex(BudgetError, "mismatch"):
                updated.snapshot()

    def test_authorized_large_review_preserves_history_and_reopens_at_exact_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            original = WorkflowBudget(directory, DIGEST)
            session = original.reserve_session("fixture")
            original.reserve_request(session, "responses")
            before = original.snapshot()
            marker = (Path(directory) / "workflow-budget.lock").read_bytes()
            original.extend("b" * 64, 1024, "decisions.md@D18",
                            expected_sessions=1, expected_requests=1)
            current = WorkflowBudget(directory, "b" * 64)
            for number in range(2, 1025):
                self.assertEqual(current.reserve_request(session, "responses"), number)
            reopened = WorkflowBudget(directory, "b" * 64)
            state = reopened.snapshot()
            self.assertEqual(state["sessions"], before["sessions"])
            self.assertEqual(state["requests"][:1], before["requests"])
            self.assertEqual(len(state["requests"]), 1024)
            self.assertEqual((Path(directory) / "workflow-budget.lock").read_bytes(), marker)
            with self.assertRaisesRegex(BudgetError, "request_budget_exhausted"):
                reopened.reserve_request(session, "compact")

    def test_request_49_and_session_17_are_rejected_across_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            sessions = [budget.reserve_session("fixture") for _ in range(16)]
            with self.assertRaisesRegex(BudgetError, "session_budget_exhausted"):
                WorkflowBudget(directory, DIGEST).reserve_session("smoke")
            for number in range(1, 49):
                kind = "compact" if number % 3 == 0 else "responses"
                self.assertEqual(WorkflowBudget(directory, DIGEST).reserve_request(sessions[0], kind), number)
            with self.assertRaisesRegex(BudgetError, "request_budget_exhausted"):
                budget.reserve_request(sessions[-1], "responses")
            state = budget.snapshot()
            self.assertEqual(len(state["sessions"]), 16)
            self.assertEqual(len(state["requests"]), 48)
            self.assertEqual(stat.S_IMODE(budget.path.stat().st_mode), 0o600)

    def test_parallel_processes_never_reserve_more_than_48(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            session = budget.reserve_session("before:P1")
            with ProcessPoolExecutor(max_workers=6) as pool:
                numbers = list(pool.map(reserve, [directory] * 64, [session] * 64))
            self.assertEqual(sorted(n for n in numbers if n is not None), list(range(1, 49)))
            self.assertEqual(len(budget.snapshot()["requests"]), 48)

    def test_failed_or_unknown_send_has_no_refund_or_reset_api(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            session = budget.reserve_session("candidate:P3")
            self.assertEqual(budget.reserve_request(session, "responses"), 1)
            # A send failure occurs after reservation; a new owner must retain it.
            self.assertEqual(WorkflowBudget(directory, DIGEST).reserve_request(session, "responses"), 2)
            self.assertEqual([r["number"] for r in budget.snapshot()["requests"]], [1, 2])
            before = budget.path.read_bytes()
            with self.assertRaisesRegex(BudgetError, "unreserved"):
                budget.reserve_request("b" * 32, "responses")
            self.assertEqual(budget.path.read_bytes(), before)
            with self.assertRaisesRegex(BudgetError, "mismatch"):
                WorkflowBudget(directory, "b" * 64).reserve_session("reset")
            self.assertEqual(budget.path.read_bytes(), before)

    def test_directory_sync_failure_preserves_the_charged_commit_for_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = WorkflowBudget(directory, DIGEST)
            session = budget.reserve_session("fixture")
            native_fsync = os.fsync
            def fsync(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    raise OSError("synthetic directory sync failure")
                native_fsync(fd)
            with mock.patch("workflow_budget.os.fsync", side_effect=fsync):
                with self.assertRaises(OSError):
                    budget.reserve_request(session, "responses")
            self.assertEqual(len(WorkflowBudget(directory, DIGEST).snapshot()["requests"]), 1)
            self.assertEqual(budget.reserve_request(session, "compact"), 2)

    def test_unknown_corrupt_duplicate_or_linked_state_is_preserved_and_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            budget = WorkflowBudget(root, DIGEST)
            budget.reserve_session("fixture")
            original = budget.path.read_bytes()
            state = json.loads(original)
            for raw in (b"broken", b'{"schema_version":1,"schema_version":1}',
                        json.dumps({**state, "unknown": True}).encode(),
                        json.dumps({**state, "schema_version": True}).encode()):
                budget.path.write_bytes(raw)
                with self.assertRaises(BudgetError):
                    budget.reserve_session("retry")
                self.assertEqual(budget.path.read_bytes(), raw)
            budget.path.write_bytes(original)
            external = root / "external.json"
            budget.path.rename(external)
            budget.path.symlink_to(external)
            with self.assertRaises(BudgetError):
                budget.reserve_session("retry")
            self.assertEqual(external.read_bytes(), original)
            budget.path.unlink()
            with self.assertRaisesRegex(BudgetError, "missing_budget"):
                WorkflowBudget(directory, DIGEST).reserve_session("reset")


if __name__ == "__main__":
    unittest.main()
