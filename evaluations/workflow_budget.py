"""Private request-before-send budget for the approved workflow evaluation."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid

SESSION_LIMIT = 16
REQUEST_LIMIT = 48
FINAL_ENTRIES = ("installed:codex", "installed:paseo")
MAX_REQUEST_LIMIT = 1024
MAX_STATE_BYTES = 256 * 1024


class BudgetError(RuntimeError):
    pass


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise BudgetError("duplicate_budget_key")
        value[key] = item
    return value


class WorkflowBudget:
    @staticmethod
    def request_limit(state):
        review = state["reviews"][-1] if state.get("reviews") else state.get("extension", {})
        return review.get("request_limit", REQUEST_LIMIT)

    def __init__(self, directory, suite_digest):
        self.directory = Path(directory)
        self.path = self.directory / "workflow-budget.json"
        if (not self.directory.is_absolute() or not self.directory.is_dir()
                or any(parent.is_symlink() for parent in (self.directory, *self.directory.parents))
                or self.directory.stat().st_uid != os.getuid() or self.directory.stat().st_mode & 0o077
                or not isinstance(suite_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", suite_digest)):
            raise BudgetError("unsafe_budget_directory_or_suite")
        self.suite_digest = suite_digest

    def _open(self, path, flags):
        if path.is_symlink():
            raise BudgetError("unsafe_budget_file")
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            os.close(fd)
            raise BudgetError("unsafe_budget_file")
        return fd

    @contextmanager
    def _locked(self):
        fd = self._open(self.directory / "workflow-budget.lock", os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            os.lseek(fd, 0, os.SEEK_SET)
            marker = os.read(fd, 66)
            if marker:
                state = self._read()
                if marker != (state["suite_digest"] + "\n").encode() or not self.path.exists():
                    raise BudgetError("missing_budget_or_suite_marker_mismatch")
            else:
                initial = self._read()
                if not self.path.exists():
                    self._save(initial)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, (self.suite_digest + "\n").encode())
                os.fsync(fd)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _read(self):
        try:
            fd = self._open(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return {"schema_version": 1, "suite_digest": self.suite_digest,
                    "sessions": [], "requests": []}
        with os.fdopen(fd, "rb") as stream:
            raw = stream.read(MAX_STATE_BYTES + 1)
        if len(raw) > MAX_STATE_BYTES:
            raise BudgetError("oversized_budget")
        try:
            state = json.loads(raw, object_pairs_hook=_unique)
        except (UnicodeError, ValueError) as error:
            raise BudgetError("invalid_budget") from error
        extension = state.get("extension") if isinstance(state, dict) else None
        fields = {"schema_version", "suite_digest", "sessions", "requests"}
        if isinstance(state, dict) and "native_threads" in state:
            fields.add("native_threads")
        if extension is not None:
            fields.add("extension")
            if (not isinstance(extension, dict) or set(extension) != {
                    "collector_digest", "request_limit", "approval_ref", "sessions_before", "requests_before"}
                    or not isinstance(extension["collector_digest"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", extension["collector_digest"])
                    or type(extension["request_limit"]) is not int
                    or not REQUEST_LIMIT < extension["request_limit"] <= MAX_REQUEST_LIMIT
                    or not isinstance(extension["approval_ref"], str)
                    or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,512}", extension["approval_ref"])
                    or type(extension["sessions_before"]) is not int
                    or not 0 <= extension["sessions_before"] <= SESSION_LIMIT
                    or type(extension["requests_before"]) is not int
                    or not 0 <= extension["requests_before"] <= REQUEST_LIMIT):
                raise BudgetError("invalid_budget_extension")
        reviews = state.get("reviews", []) if isinstance(state, dict) else []
        if isinstance(state, dict) and "reviews" in state:
            fields.add("reviews")
            if extension is None or not isinstance(reviews, list) or not 1 <= len(reviews) <= 8:
                raise BudgetError("invalid_budget_reviews")
            previous = extension
            for review in reviews:
                if (not isinstance(review, dict) or set(review) != set(extension)
                        or not isinstance(review["collector_digest"], str)
                        or not re.fullmatch(r"[0-9a-f]{64}", review["collector_digest"])
                        or review["collector_digest"] == previous["collector_digest"]
                        or type(review["request_limit"]) is not int
                        or not previous["request_limit"] <= review["request_limit"] <= MAX_REQUEST_LIMIT
                        or not isinstance(review["approval_ref"], str)
                        or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,512}", review["approval_ref"])
                        or type(review["sessions_before"]) is not int
                        or not previous["sessions_before"] <= review["sessions_before"] <= SESSION_LIMIT
                        or type(review["requests_before"]) is not int
                        or not previous["requests_before"] <= review["requests_before"] <= previous["request_limit"]):
                    raise BudgetError("invalid_budget_review")
                previous = review
        effective = reviews[-1] if reviews else extension
        if (not isinstance(state, dict) or set(state) != fields
                or type(state["schema_version"]) is not int
                or state["schema_version"] != (3 if reviews else 2 if extension is not None else 1)
                or not isinstance(state["suite_digest"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", state["suite_digest"])
                or self.suite_digest != (effective["collector_digest"] if effective else state["suite_digest"])
                or not isinstance(state["sessions"], list) or len(state["sessions"]) > SESSION_LIMIT
                or not isinstance(state["requests"], list)
                or len(state["requests"]) > self.request_limit(state)
                or effective and (len(state["sessions"]) < effective["sessions_before"]
                                  or len(state["requests"]) < effective["requests_before"])):
            raise BudgetError("invalid_budget_contract_or_collector_mismatch")
        ids = set()
        for session in state["sessions"]:
            if (not isinstance(session, dict) or set(session) != {"id", "label"}
                    or not isinstance(session["id"], str) or not re.fullmatch(r"[0-9a-f]{32}", session["id"])
                    or session["id"] in ids or not isinstance(session["label"], str)
                    or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", session["label"])):
                raise BudgetError("invalid_budget_session")
            ids.add(session["id"])
        for number, request in enumerate(state["requests"], 1):
            if (not isinstance(request, dict) or set(request) != {"number", "session", "kind"}
                    or type(request["number"]) is not int or request["number"] != number
                    or not isinstance(request["session"], str) or request["session"] not in ids
                    or not isinstance(request["kind"], str) or request["kind"] not in {"responses", "compact"}):
                raise BudgetError("invalid_budget_request")
        native = state.get("native_threads", [])
        if not isinstance(native, list) or len(native) > SESSION_LIMIT:
            raise BudgetError("invalid_native_thread_bindings")
        seen_threads, seen_sessions = set(), set()
        for binding in native:
            if (not isinstance(binding, dict) or set(binding) != {"thread", "session", "parent"}
                    or not self.native_id(binding["thread"]) or binding["thread"] in seen_threads
                    or not isinstance(binding["session"], str)
                    or binding["session"] not in ids or binding["session"] in seen_sessions
                    or binding["parent"] is not None and (
                        not isinstance(binding["parent"], str) or binding["parent"] not in seen_threads)):
                raise BudgetError("invalid_native_thread_bindings")
            seen_threads.add(binding["thread"])
            seen_sessions.add(binding["session"])
        roots = {row["thread"] for row in native if row["parent"] is None}
        children = [row["parent"] for row in native if row["parent"] is not None]
        if any(parent not in roots for parent in children) or len(children) != len(set(children)):
            raise BudgetError("native_leaf_depth_or_count_exceeded")
        return state

    def _save(self, state):
        fd, name = tempfile.mkstemp(prefix=".workflow-budget-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(state, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
            directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def reserve_session(self, label):
        if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", label):
            raise BudgetError("invalid_session_label")
        with self._locked():
            state = self._read()
            if len(state["sessions"]) >= SESSION_LIMIT:
                raise BudgetError("workflow_session_budget_exhausted")
            session_id = uuid.uuid4().hex
            state["sessions"].append({"id": session_id, "label": label})
            self._save(state)
            return session_id

    def reserve_missing_sessions(self, labels):
        if (len(set(labels)) != len(labels) or any(
                not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", label)
                for label in labels)):
            raise BudgetError("invalid_session_label")
        with self._locked():
            state = self._read()
            existing = {}
            for row in state["sessions"]:
                if row["label"] in labels:
                    if row["label"] in existing:
                        raise BudgetError("duplicate_reserved_session_label")
                    existing[row["label"]] = row["id"]
            missing = [label for label in labels if label not in existing]
            if len(state["sessions"]) + len(missing) > SESSION_LIMIT:
                raise BudgetError("workflow_session_budget_exhausted")
            for label in missing:
                session_id = uuid.uuid4().hex
                state["sessions"].append({"id": session_id, "label": label})
                existing[label] = session_id
            if missing:
                self._save(state)
            return existing

    @staticmethod
    def native_id(value):
        return isinstance(value, str) and re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value) is not None

    def bind_native(self, session_id, thread_id):
        if not self.native_id(thread_id):
            raise BudgetError("invalid_native_thread_id")
        with self._locked():
            state = self._read()
            if session_id not in {row["id"] for row in state["sessions"]}:
                raise BudgetError("unreserved_native_root")
            bindings = state.setdefault("native_threads", [])
            desired = {"thread": thread_id, "session": session_id, "parent": None}
            matches = [row for row in bindings if row["session"] == session_id or row["thread"] == thread_id]
            if matches:
                if matches != [desired]:
                    raise BudgetError("native_root_binding_changed")
                return
            if any(row["session"] == session_id for row in state["requests"]):
                raise BudgetError("native_binding_after_first_request")
            bindings.append(desired)
            self._save(state)

    def reserve_native_child(self, root_session, parent, thread_id):
        if not self.native_id(thread_id) or thread_id == parent:
            raise BudgetError("invalid_native_child")
        with self._locked():
            state = self._read()
            bindings = state.get("native_threads", [])
            if {"thread": parent, "session": root_session, "parent": None} not in bindings:
                raise BudgetError("unbound_native_parent")
            matches = [row for row in bindings if row["thread"] == thread_id]
            if matches:
                if matches[0]["parent"] != parent:
                    raise BudgetError("native_child_parent_changed")
                return matches[0]["session"]
            if any(row["parent"] == parent for row in bindings):
                raise BudgetError("native_leaf_count_exceeded")
            if len(state["sessions"]) >= SESSION_LIMIT:
                raise BudgetError("workflow_session_budget_exhausted")
            session_id = uuid.uuid4().hex
            state["sessions"].append({"id": session_id, "label": "native-leaf:" + thread_id})
            bindings.append({"thread": thread_id, "session": session_id, "parent": parent})
            self._save(state)
            return session_id

    def reserve_request(self, session_id, kind):
        if not isinstance(kind, str) or kind not in {"responses", "compact"} or not isinstance(session_id, str):
            raise BudgetError("invalid_request_kind_or_session")
        with self._locked():
            state = self._read()
            if session_id not in {entry["id"] for entry in state["sessions"]}:
                raise BudgetError("unreserved_session")
            if len(state["requests"]) >= self.request_limit(state):
                raise BudgetError("workflow_request_budget_exhausted")
            number = len(state["requests"]) + 1
            state["requests"].append({"number": number, "session": session_id, "kind": kind})
            self._save(state)
            return number

    def snapshot(self):
        with self._locked():
            return self._read()

    def extend(self, collector_digest, request_limit, approval_ref, *, expected_sessions, expected_requests):
        if (not isinstance(collector_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", collector_digest)
                or collector_digest == self.suite_digest
                or type(request_limit) is not int or not REQUEST_LIMIT < request_limit <= MAX_REQUEST_LIMIT
                or not isinstance(approval_ref, str) or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,512}", approval_ref)
                or type(expected_sessions) is not int or type(expected_requests) is not int):
            raise BudgetError("invalid_reviewed_budget_extension")
        with self._locked():
            state = self._read()
            if len(state["sessions"]) != expected_sessions or len(state["requests"]) != expected_requests:
                raise BudgetError("budget_extension_counts_changed")
            if request_limit < self.request_limit(state) or len(state.get("reviews", [])) >= 8:
                raise BudgetError("budget_review_decreases_limit_or_exceeds_history")
            review = {"collector_digest": collector_digest, "request_limit": request_limit,
                      "approval_ref": approval_ref, "sessions_before": expected_sessions,
                      "requests_before": expected_requests}
            if state["schema_version"] == 1:
                state["schema_version"] = 2
                state["extension"] = review
            else:
                state["schema_version"] = 3
                state.setdefault("reviews", []).append(review)
            # Keep the original marker and all reservations; one atomic commit is recoverable.
            self._save(state)
            return state
