#!/usr/bin/env python3
"""Manage the private SiYuan connection record without contacting SiYuan."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

from mcp_headers import ConnectionError, connection_path, read_connection, validate


OWNER = "pennix-siyuan-knowledge"
RECEIPT_KEYS = {"schema", "owner", "digest", "desired_digest"}
TERMINAL_STATES = {"completed", "restored"}


def receipt_path() -> Path:
    return connection_path().with_name(".pennix-lifecycle.json")


def operation_path() -> Path:
    return connection_path().with_name(".pennix-lifecycle-operation.json")


def check_directory(path: Path | None = None, *, create: bool = False) -> None:
    parent = (path or connection_path()).parent
    missing = []
    for current in (parent, *parent.parents):
        if current.is_symlink() or current.exists() and not current.is_dir():
            raise ConnectionError("unsafe connection directory")
        if not current.exists():
            missing.append(current)
    if create:
        for current in reversed(missing):
            current.mkdir(mode=0o700, exist_ok=True)
            sync_directory(current.parent)
    if parent.exists():
        info = parent.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ConnectionError("unsafe connection directory")


def read_private(path: Path) -> bytes | None:
    check_directory(path)
    if path.is_symlink():
        raise ConnectionError("unsafe private file")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid()):
            raise ConnectionError("unsafe private file")
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            content = handle.read()
        return content
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def sync_directory(path: Path | None = None) -> None:
    descriptor = os.open(path or connection_path().parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def owner_lock(*, write: bool):
    check_directory(create=write)
    path = connection_path().with_name(".pennix-lifecycle.lock")
    flags = (os.O_RDWR | os.O_CREAT) if write else os.O_RDONLY
    try:
        descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except FileNotFoundError:
        if write:
            raise
        yield
        return
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid()):
            raise ConnectionError("unsafe lifecycle lock")
        fcntl.flock(descriptor, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def digest(path: Path) -> str | None:
    content = read_private(path)
    return hashlib.sha256(content).hexdigest() if content is not None else None


def receipt_value(content: bytes | None) -> dict | None:
    if content is None:
        return None
    value = json.loads(content)
    if not isinstance(value, dict):
        raise ConnectionError("invalid lifecycle receipt")
    if not RECEIPT_KEYS.intersection(value):
        return None
    if (value.get("schema") != 2 or value.get("owner") != OWNER
            or not isinstance(value.get("digest"), str) or not isinstance(value.get("desired_digest"), str)):
        raise ConnectionError("invalid lifecycle receipt")
    return value


def read_receipt() -> dict | None:
    return receipt_value(read_private(receipt_path()))


def encode(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode()


def replace_private(path: Path, content: bytes | None, expected: bytes | None) -> None:
    check_directory(path, create=True)
    if content is None:
        if read_private(path) != expected:
            raise ConnectionError("private file changed concurrently")
        path.unlink(missing_ok=True)
        sync_directory(path.parent)
        return
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if read_private(path) != expected:
            raise ConnectionError("private file changed concurrently")
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_private(path: Path, value: dict) -> None:
    replace_private(path, encode(value), read_private(path))


def inspect(input_value: dict | None = None) -> dict:
    input_value = input_value or {}
    path = connection_path()
    if not path.exists() and not path.is_symlink():
        receipt = read_receipt()
        return {"state": "orphaned" if receipt else "missing", "owned": bool(receipt), "detail": "SiYuan connection is absent"}
    try:
        value = read_connection(path)
    except FileNotFoundError:
        return {"state": "missing", "owned": False, "detail": "SiYuan connection is absent"}
    except (OSError, ValueError, UnicodeError, ConnectionError):
        return {"state": "invalid", "owned": False, "detail": "SiYuan connection is invalid"}
    receipt = read_receipt()
    if receipt is None:
        canonical = json.dumps({"target": "siyuan", "values": {"url": value["url"], "default_notebook": value["default_notebook"]},
                                "secrets": {"api_token": value["api_token"]}}, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        same = input_value.get("desired_digest") == hashlib.sha256(canonical).hexdigest()
        return {"state": "adoptable" if same else "external", "owned": False,
                "detail": "SiYuan connection exists without lifecycle ownership"}
    if receipt["digest"] != digest(path):
        return {"state": "invalid", "owned": True, "detail": "SiYuan connection changed outside lifecycle ownership"}
    current = receipt["digest"] == digest(path) and (
        not input_value.get("desired_digest") or receipt["desired_digest"] == input_value["desired_digest"]
    )
    return {"state": "current" if current else "drifted", "owned": True, "detail": "SiYuan connection matches lifecycle receipt" if current else "SiYuan connection drifted"}


def validate_lifecycle(input_value: dict, operation: str) -> tuple[dict, dict | None]:
    if input_value.get("target") != "siyuan" or not isinstance(operation, str) or operation not in {"configure", "unconfigure"}:
        raise ConnectionError("SiYuan lifecycle operation is invalid")
    check_directory()
    if operation == "unconfigure":
        before = inspect()
        if before["state"] != "missing" and (not before["owned"] or before["state"] not in {"current", "orphaned"}):
            raise ConnectionError("SiYuan lifecycle ownership is missing or drifted")
        receipt = read_receipt()
        if (input_value.get("paired") is True and input_value.get("desired_digest") is not None
                and receipt is not None and receipt["desired_digest"] != input_value["desired_digest"]):
            raise ConnectionError("SiYuan lifecycle removal candidate changed")
        return before, None
    record = configure_record(input_value)
    before = inspect(input_value)
    if before["state"] in {"external", "invalid", "orphaned"} or before["state"] == "adoptable" and input_value.get("adopt_existing") is not True:
        raise ConnectionError(f"SiYuan owner state {before['state']} cannot be taken over")
    return before, record


def configure_record(input_value: dict) -> dict:
    if input_value.get("target") != "siyuan" or not isinstance(input_value.get("values"), dict) or not isinstance(input_value.get("secrets"), dict):
        raise ConnectionError("SiYuan lifecycle input is invalid")
    if not isinstance(input_value.get("desired_digest"), str):
        raise ConnectionError("SiYuan lifecycle input is incomplete")
    canonical = json.dumps({key: input_value[key] for key in ("target", "values", "secrets")},
                           ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(canonical).hexdigest() != input_value["desired_digest"]:
        raise ConnectionError("SiYuan lifecycle desired digest is invalid")
    values, secrets = input_value["values"], input_value["secrets"]
    record = {"schema": 1, "url": values.get("url"), "api_token": secrets.get("api_token"), "default_notebook": values.get("default_notebook")}
    if any(not isinstance(record[key], str) or not record[key].strip() for key in ("url", "api_token", "default_notebook")):
        raise ConnectionError("SiYuan lifecycle fields are incomplete")
    validate(record)
    if len(encode(record)) > 65536:
        raise ConnectionError("oversized connection record")
    return record


def files() -> list[bytes | None]:
    return [read_private(connection_path()), read_private(receipt_path())]


def fingerprint(contents: list[bytes | None]) -> list:
    connection, receipt = contents
    value = receipt_value(receipt)
    return [hashlib.sha256(connection).hexdigest() if connection is not None else None,
            {key: value[key] for key in RECEIPT_KEYS} if value is not None else None]


def merge_receipt(current: bytes | None, target: bytes | None) -> bytes | None:
    value = json.loads(current) if current is not None else {}
    target_value = json.loads(target) if target is not None else {}
    for key in RECEIPT_KEYS:
        value.pop(key, None)
        target_value.pop(key, None)
    if value == target_value:
        return target
    owned = receipt_value(target)
    if owned is not None:
        value.update({key: owned[key] for key in RECEIPT_KEYS})
    return encode(value) if value else None


def checkpoints(before: list, after: list) -> list:
    return [before, [after[0], before[1]], after]


def apply_files(target: list[bytes | None], allowed: list) -> None:
    expected = fingerprint(target)
    for index, path in enumerate((connection_path(), receipt_path())):
        current = files()
        actual = fingerprint(current)
        if actual not in allowed:
            raise ConnectionError("private managed fields changed")
        if actual[index] == expected[index]:
            continue
        content = target[index] if index == 0 else merge_receipt(current[1], target[1])
        if current[index] != content:
            replace_private(path, content, current[index])
    if fingerprint(files()) != expected:
        raise ConnectionError("private managed fields changed")


def plan(input_value: dict, operation: str) -> tuple[dict, list, list]:
    before_state, record = validate_lifecycle(input_value, operation)
    before = files()
    after = list(before)
    if operation == "configure":
        if before_state["state"] != "current":
            if before_state["state"] != "adoptable":
                after[0] = encode(record)
            receipt = {"schema": 2, "owner": OWNER, "digest": hashlib.sha256(after[0]).hexdigest(),
                       "desired_digest": input_value["desired_digest"]}
            after[1] = merge_receipt(before[1], encode(receipt))
    else:
        after = [None, merge_receipt(before[1], None)]
    return before_state, before, after


def transaction(value: dict, effect: str, state: str | None = None) -> dict:
    return {"operation_id": value["operation_id"], "operation": value["operation"],
            "state": state or value["state"], "effect": effect}


def valid_digest(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def validate_request(input_value: dict, action: str) -> str:
    if action not in {"inspect", "validate", "configure", "unconfigure", "complete", "restore"}:
        raise ConnectionError("invalid lifecycle action")
    if "protocol_version" in input_value and (type(input_value["protocol_version"]) is not int
                                              or input_value["protocol_version"] != 1):
        raise ConnectionError("unsupported lifecycle protocol")
    if "paired" in input_value and type(input_value["paired"]) is not bool:
        raise ConnectionError("invalid paired mode")
    operation = input_value.get("operation") if action in {"validate", "inspect", "complete", "restore"} else action
    if input_value.get("paired") is True:
        if (input_value.get("target") != "siyuan"
                or not isinstance(input_value.get("operation_id"), str)
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", input_value["operation_id"]) is None
                or not isinstance(input_value.get("operation"), str)
                or input_value["operation"] not in {"configure", "unconfigure"}
                or input_value["operation"] != operation):
            raise ConnectionError("invalid paired identity")
        desired = input_value.get("desired_digest")
        if (operation == "configure" or desired is not None) and not valid_digest(desired):
            raise ConnectionError("invalid paired candidate")
        if action != "configure" and operation == "configure" and (
                "values" in input_value or "secrets" in input_value):
            configure_record(input_value)
    elif action in {"complete", "restore"}:
        raise ConnectionError("paired mode is required")
    if action == "configure":
        configure_record(input_value)
    return operation


def read_operation(path: Path | None = None) -> dict | None:
    content = read_private(path or operation_path())
    if content is None:
        return None
    value = json.loads(content)
    if not isinstance(value, dict):
        raise ConnectionError("invalid lifecycle operation")
    validate_request({**value, "target": "siyuan", "paired": True}, "inspect")
    if (type(value.get("schema")) is not int or value["schema"] != 1 or value.get("owner") != OWNER
            or not isinstance(value.get("state"), str)
            or value["state"] not in {"prepared", "writing", "pending", *TERMINAL_STATES}
            or not isinstance(value.get("effect"), str) or value["effect"] not in {"none", "changed"}
            or not isinstance(value.get("direction"), str) or value["direction"] not in {"forward", "restore"}):
        raise ConnectionError("invalid lifecycle operation")
    for key in ("before_fingerprint", "after_fingerprint"):
        mark = value.get(key)
        if (not isinstance(mark, list) or len(mark) != 2
                or mark[0] is not None and not valid_digest(mark[0])):
            raise ConnectionError("invalid lifecycle fingerprint")
        if mark[1] is not None:
            if not isinstance(mark[1], dict) or set(mark[1]) != RECEIPT_KEYS:
                raise ConnectionError("invalid lifecycle fingerprint")
            receipt_value(encode(mark[1]))
    if "before" in value or "after" in value:
        if "before" not in value or "after" not in value:
            raise ConnectionError("missing lifecycle recovery material")
        for key in ("before", "after"):
            contents = unpack(value[key])
            if fingerprint(contents) != value[f"{key}_fingerprint"]:
                raise ConnectionError("invalid lifecycle recovery material")
    elif value["state"] not in TERMINAL_STATES:
        raise ConnectionError("missing lifecycle recovery material")
    if value["direction"] == "restore" and value.get("restore_from") not in checkpoints(
            value["before_fingerprint"], value["after_fingerprint"]):
        raise ConnectionError("invalid lifecycle restore checkpoint")
    return value


def pack(contents: list[bytes | None]) -> list:
    return [base64.b64encode(content).decode("ascii") if content is not None else None for content in contents]


def unpack(contents: list) -> list[bytes | None]:
    if not isinstance(contents, list) or len(contents) != 2:
        raise ConnectionError("invalid lifecycle recovery material")
    if any(content is not None and not isinstance(content, str) for content in contents):
        raise ConnectionError("invalid lifecycle recovery material")
    return [base64.b64decode(content, validate=True) if content is not None else None for content in contents]


def same_identity(value: dict, input_value: dict) -> bool:
    return all(value.get(key) == input_value.get(key)
               for key in ("operation_id", "operation", "desired_digest"))


def allowed_states(value: dict) -> list:
    if value["direction"] == "restore":
        return checkpoints(value["restore_from"], value["before_fingerprint"])
    return checkpoints(value["before_fingerprint"], value["after_fingerprint"])


def operation_result(value: dict, input_value: dict) -> dict:
    try:
        current = fingerprint(files())
        if value["state"] in TERMINAL_STATES:
            expected = value["before_fingerprint"] if value["state"] == "restored" else value["after_fingerprint"]
            known = current == expected
        else:
            known = current in allowed_states(value)
    except (ConnectionError, OSError, ValueError, UnicodeError):
        known = False
    if not known:
        return {"state": "unknown", "owned": False, "effect": "unknown",
                "detail": "SiYuan managed fields conflict; recovery material retained",
                "transaction": transaction(value, "unknown")}
    if value["state"] == "restored":
        effect = "restored"
    elif current == value["after_fingerprint"]:
        effect = value["effect"]
    elif current == value["before_fingerprint"]:
        effect = "none"
    else:
        effect = "unknown"
    state = value["state"]
    if state == "writing" and value["direction"] == "forward" and current == value["after_fingerprint"]:
        state = "pending"
    result = inspect(input_value)
    if result["state"] == "missing":
        result["state"] = "absent"
    if value["state"] not in TERMINAL_STATES and current not in (
            value["before_fingerprint"], value["after_fingerprint"]):
        result = {"state": "pending", "owned": True, "detail": "SiYuan paired write is incomplete"}
    return {**result, "effect": effect, "transaction": transaction(value, effect, state)}


def clean_staging(value: dict) -> None:
    # A process can exit after fsync but before rename, leaving a private temp.
    for target in (connection_path(), receipt_path(), operation_path()):
        for path in target.parent.glob(f".{target.name}.*"):
            try:
                content = read_private(path)
                if content is None:
                    continue
                if target == operation_path():
                    staged = read_operation(path)
                    owned = (staged is not None and same_identity(staged, value)
                             and all(staged[key] == value[key]
                                     for key in ("before_fingerprint", "after_fingerprint")))
                elif target == connection_path():
                    owned = hashlib.sha256(content).hexdigest() in (
                        value["before_fingerprint"][0], value["after_fingerprint"][0])
                else:
                    saved = [unpack(value[key])[1] for key in ("before", "after") if key in value]
                    owned = content in saved
            except (ConnectionError, OSError, ValueError, UnicodeError):
                continue
            if owned:
                replace_private(path, None, content)


def settle(value: dict, state: str) -> None:
    expected = value["before_fingerprint"] if state == "restored" else value["after_fingerprint"]
    if fingerprint(files()) != expected:
        raise ConnectionError("private managed fields changed before settlement")
    value["state"] = state
    write_private(operation_path(), value)
    # Keep terminal identity durable before discarding the only private baseline.
    if fingerprint(files()) != expected:
        raise ConnectionError("private managed fields changed before cleanup")
    clean_staging(value)
    value.pop("before", None)
    value.pop("after", None)
    write_private(operation_path(), value)


def paired_request(action: str, input_value: dict, value: dict | None) -> dict:
    try:
        return execute_paired(action, input_value, value)
    except (ConnectionError, OSError, ValueError, UnicodeError):
        try:
            durable = read_operation()
        except (ConnectionError, OSError, ValueError, UnicodeError):
            return {"state": "unknown", "owned": False, "effect": "unknown",
                    "detail": "SiYuan recovery record is unreadable; preserve private files"}
        if durable is None or not same_identity(durable, input_value):
            raise
        return {"state": "unknown", "owned": False, "effect": "unknown",
                "detail": "SiYuan paired operation is unresolved; inspect the same operation",
                "transaction": transaction(durable, "unknown")}


def execute_paired(action: str, input_value: dict, value: dict | None) -> dict:
    if value is not None:
        result = operation_result(value, input_value)
        if result["state"] == "unknown" or action in {"inspect", "validate"}:
            return result
        if value["state"] in TERMINAL_STATES:
            if action in {"complete", "restore"} and value["state"] != (
                    "completed" if action == "complete" else "restored"):
                raise ConnectionError("paired operation already settled differently")
            if "before" in value:
                settle(value, value["state"])
            return result
    elif action == "inspect":
        return {**inspect(input_value), "effect": "none"}
    elif action == "validate":
        before, _ = validate_lifecycle(input_value, input_value["operation"])
        return {**before, "effect": "none"}
    elif action in {"complete", "restore"}:
        raise ConnectionError("paired operation is unknown")
    else:
        _, before, after = plan(input_value, input_value["operation"])
        value = {"schema": 1, "owner": OWNER, "operation_id": input_value["operation_id"],
                 "operation": input_value["operation"], "desired_digest": input_value.get("desired_digest"),
                 "state": "prepared", "direction": "forward",
                 "effect": "none" if fingerprint(before) == fingerprint(after) else "changed",
                 "before": pack(before), "after": pack(after),
                 "before_fingerprint": fingerprint(before), "after_fingerprint": fingerprint(after)}
        write_private(operation_path(), value)
    if action == "complete":
        if value["direction"] != "forward" or fingerprint(files()) != value["after_fingerprint"]:
            raise ConnectionError("paired write is not complete")
        settle(value, "completed")
    elif action == "restore":
        if value["direction"] != "restore":
            value["restore_from"] = fingerprint(files())
            value["direction"] = "restore"
            value["state"] = "writing"
            write_private(operation_path(), value)
        apply_files(unpack(value["before"]), allowed_states(value))
        settle(value, "restored")
    else:
        if value["direction"] != "forward":
            raise ConnectionError("paired restore must be resumed")
        value["state"] = "writing"
        write_private(operation_path(), value)
        apply_files(unpack(value["after"]), allowed_states(value))
        value["state"] = "pending"
        write_private(operation_path(), value)
    return operation_result(value, input_value)


def lifecycle(action: str, input_value: dict) -> dict:
    operation = validate_request(input_value, action)
    with owner_lock(write=action not in {"inspect", "validate"}):
        pending = read_operation()
        paired = input_value.get("paired") is True
        if pending is not None and pending["state"] not in TERMINAL_STATES:
            if not paired and action == "inspect":
                return {"state": "pending", "owned": True, "effect": "none",
                        "detail": "SiYuan has an unsettled paired operation"}
            if not paired or not same_identity(pending, input_value):
                raise ConnectionError("another paired operation is pending")
        if paired:
            if pending is not None and not same_identity(pending, input_value):
                if pending["operation_id"] == input_value["operation_id"]:
                    raise ConnectionError("paired operation identity changed")
                pending = None
            return paired_request(action, input_value, pending)
        if action == "inspect":
            return {**inspect(input_value), "effect": "none"}
        if action == "validate":
            before, _ = validate_lifecycle(input_value, operation)
            return {**before, "effect": "none"}
        _, before, after = plan(input_value, action)
        start, end = fingerprint(before), fingerprint(after)
        effect = "none" if start == end else "changed"
        try:
            apply_files(after, checkpoints(start, end))
        except (ConnectionError, OSError, ValueError, UnicodeError):
            try:
                current = fingerprint(files())
                if current not in checkpoints(start, end):
                    raise ConnectionError("private managed fields changed")
                apply_files(before, checkpoints(current, start))
                return {"state": "blocked", "owned": False, "effect": "restored",
                        "detail": "SiYuan operation failed and was restored"}
            except (ConnectionError, OSError, ValueError, UnicodeError):
                return {"state": "unknown", "owned": False, "effect": "unknown",
                        "detail": "SiYuan operation failed with external changes"}
        result = inspect(input_value if action == "configure" else None)
        if result["state"] == "missing":
            result["state"] = "absent"
        return {**result, "effect": effect}


def main() -> int:
    protocol = {"protocol_version": 1, "capabilities": ["validate", "execution-effect", "paired-recovery"],
                "operation_id": None}
    try:
        input_value = json.load(sys.stdin)
        if not isinstance(input_value, dict):
            raise ConnectionError("invalid lifecycle input")
        identity = input_value.get("operation_id")
        if identity is not None and (not isinstance(identity, str) or not identity.strip() or len(identity) > 200):
            raise ConnectionError("invalid lifecycle operation identity")
        protocol["operation_id"] = identity
        if len(sys.argv) != 4 or sys.argv[1] != "lifecycle" or sys.argv[3] != "--json":
            raise ConnectionError("invalid lifecycle command")
        action = sys.argv[2]
        result = lifecycle(action, input_value)
        print(json.dumps({**result, **protocol}, ensure_ascii=False))
        return 2 if result["state"] in {"blocked", "unknown"} else 0
    except (ConnectionError, OSError, ValueError, UnicodeError):
        print(json.dumps({**protocol, "effect": "none", "state": "blocked", "owned": False,
                          "detail": "SiYuan lifecycle operation failed"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
