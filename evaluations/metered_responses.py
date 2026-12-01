"""Temporary loopback-only HTTP transport for synthetic workflow evaluations."""

import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import socket
import threading
from urllib.parse import urlsplit

from workflow_budget import BudgetError

MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_JSON_DEPTH = 128


class NativeIdentityError(BudgetError):
    pass


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_request_key")
        result[key] = value
    return result


def _request_body(raw):
    def invalid_constant(_value):
        raise ValueError("non_finite_request_value")

    body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=invalid_constant)
    # Python's JSON decoder does not enforce the same nesting bound across runtimes.
    pending = [(body, 0)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, (dict, list)):
            if depth >= MAX_JSON_DEPTH:
                raise ValueError("oversized_request_nesting")
            pending.extend((item, depth + 1) for item in (value.values() if isinstance(value, dict) else value))
    return body


class MeteredResponses:
    def __init__(self, budget, upstream, api_key, model):
        if not isinstance(upstream, str):
            raise ValueError("invalid_metered_provider")
        try:
            parsed = urlsplit(upstream)
            parsed.port
        except ValueError:
            raise ValueError("invalid_metered_provider") from None
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or not isinstance(api_key, str) or not api_key or not api_key.isascii()
                or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in api_key)
                or not isinstance(model, str) or not model.strip()):
            raise ValueError("invalid_metered_provider")
        self.budget, self.upstream, self.api_key, self.model = budget, parsed, api_key, model
        self.tokens, self.connections = {}, set()
        self.native_sessions = set()
        self.denied_budget = False
        self.denied_identity = False
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                self.connection.settimeout(15)
                with owner.lock:
                    owner.connections.add(self.connection)

            def finish(self):
                try:
                    super().finish()
                finally:
                    with owner.lock:
                        owner.connections.discard(self.connection)

            def log_message(self, *_args):
                pass

            def fail(self, status):
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

            def do_GET(self):
                self.fail(405)

            def do_CONNECT(self):
                self.fail(405)

            def do_POST(self):
                if self.path not in {"/responses", "/responses/compact"}:
                    return self.fail(404)
                if self.headers.get("Upgrade") or self.headers.get("Transfer-Encoding"):
                    return self.fail(400)
                if (len(self.headers.get_all("Content-Length", [])) != 1
                        or len(self.headers.get_all("Content-Type", [])) != 1
                        or self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json"):
                    return self.fail(400)
                auth = self.headers.get("Authorization", "")
                with owner.lock:
                    session = next((session for token, session in owner.tokens.items()
                                    if hmac.compare_digest(auth, "Bearer " + token)), None)
                if session is None or len(self.headers.get_all("Authorization", [])) != 1:
                    return self.fail(401)
                length = self.headers.get("Content-Length", "")
                if not length.isascii() or not length.isdecimal() or len(length) > 8 or not 0 < int(length) <= MAX_REQUEST_BYTES:
                    return self.fail(413)
                raw = self.rfile.read(int(length))
                if len(raw) != int(length):
                    return self.fail(400)
                try:
                    body = _request_body(raw)
                except (ValueError, UnicodeError, RecursionError):
                    return self.fail(400)
                if not isinstance(body, dict) or body.get("model") != owner.model:
                    return self.fail(400)
                kind = "compact" if self.path.endswith("/compact") else "responses"
                try:
                    session = owner.wire_session(session, self.headers)
                    owner.budget.reserve_request(session, kind)
                except NativeIdentityError:
                    with owner.lock:
                        owner.denied_identity = True
                    return self.fail(403)
                except BudgetError:
                    with owner.lock:
                        owner.denied_budget = True
                    return self.fail(429)
                except OSError:
                    return self.fail(503)
                # Every retry/compact request is charged durably before any upstream socket.
                connection_type = http.client.HTTPSConnection if owner.upstream.scheme == "https" else http.client.HTTPConnection
                connection = connection_type(owner.upstream.hostname, owner.upstream.port, timeout=900)
                with owner.lock:
                    owner.connections.add(connection)
                started = False
                response = None
                try:
                    connection.request("POST", owner.upstream.path.rstrip("/") + self.path, body=raw,
                                       headers={"Authorization": "Bearer " + owner.api_key,
                                                "Content-Type": "application/json",
                                                "Accept": "text/event-stream, application/json"})
                    response = connection.getresponse()
                    # Do not follow redirects or expose authentication error bodies.
                    if response.status < 200 or response.status >= 300:
                        return self.fail(502)
                    self.send_response(response.status)
                    content_type = response.getheader("Content-Type", "application/json")
                    self.send_header("Content-Type", "text/event-stream" if content_type.startswith("text/event-stream") else "application/json")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    started = True
                    while chunk := response.read1(65536):
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (OSError, http.client.HTTPException):
                    if not started:
                        self.fail(502)
                finally:
                    if response is not None:
                        response.close()
                    connection.close()
                    with owner.lock:
                        owner.connections.discard(connection)

        class Server(ThreadingHTTPServer):
            daemon_threads = False
            block_on_close = True

            def handle_error(self, *_args):
                pass  # Never dump request/transport details, headers or credentials.

        self.server = Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def session(self, label, *, native_threads=False):
        session_id = self.budget.reserve_session(label)
        if native_threads:
            self.native_sessions.add(session_id)
        return self._capability(session_id)

    def bind_native(self, session_id, thread_id):
        self.budget.bind_native(session_id, thread_id)
        self.native_sessions.add(session_id)

    def wire_session(self, root_session, headers):
        bindings = self.budget.snapshot().get("native_threads", [])
        root = next((row for row in bindings if row["session"] == root_session), None)
        if root is None and root_session not in self.native_sessions:
            return root_session  # Historical suites retain their original accounting contract.
        if root is None or root["parent"] is not None:
            raise NativeIdentityError("unbound_native_root")
        for name in ("thread-id", "session-id", "x-codex-parent-thread-id", "x-openai-subagent"):
            if len(headers.get_all(name, [])) > 1:
                raise NativeIdentityError("ambiguous_native_identity")
        thread = headers.get("thread-id")
        parent = headers.get("x-codex-parent-thread-id")
        subagent = headers.get("x-openai-subagent")
        if thread == root["thread"] and parent is None and subagent is None:
            return root_session
        if parent != root["thread"] or subagent != "collab_spawn" or not self.budget.native_id(thread):
            raise NativeIdentityError("unknown_native_identity")
        return self.budget.reserve_native_child(root_session, parent, thread)

    def resume_session(self, session_id, label, *, native_threads=False):
        if {"id": session_id, "label": label} not in self.budget.snapshot()["sessions"]:
            raise BudgetError("unreserved_recovery_session")
        if native_threads:
            self.native_sessions.add(session_id)
        return self._capability(session_id, recovering=True)

    def _capability(self, session_id, *, recovering=False):
        token = secrets.token_urlsafe(32)
        with self.lock:
            if recovering and session_id in self.tokens.values():
                raise BudgetError("recovery_session_already_bound")
            self.tokens[token] = session_id
        return {"base_url": "http://127.0.0.1:" + str(self.server.server_port),
                "token": token, "session_id": session_id}

    def __exit__(self, *_args):
        self.server.shutdown()
        with self.lock:
            connections = list(self.connections)
            self.tokens.clear()
        for connection in connections:
            sock = connection.sock if isinstance(connection, http.client.HTTPConnection) else connection
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                connection.close()
            except OSError:
                pass
        self.server.server_close()
        self.thread.join()
        self.api_key = ""
