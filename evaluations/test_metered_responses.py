from concurrent.futures import ThreadPoolExecutor
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from metered_responses import MeteredResponses
from workflow_budget import BudgetError, WorkflowBudget


class MeteredResponsesTests(unittest.TestCase):
    def test_reserved_final_entry_is_guarded_before_its_first_native_bind(self):
        parent = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        with self.meter() as meter:
            reserved = self.budget.reserve_session("installed:codex")
            session = meter.resume_session(reserved, "installed:codex", native_threads=True)
            self.assertEqual(self.send(session, headers={"thread-id": parent})[0], 403)
            self.assertEqual(self.budget.snapshot()["requests"], [])
            self.assertEqual(self.calls, [])
            meter.bind_native(reserved, parent)
            self.assertEqual(self.send(session, headers={"thread-id": parent})[0], 200)
        self.assertEqual(len(self.budget.snapshot()["sessions"]), 1)
        self.assertEqual(len(self.budget.snapshot()["requests"]), 1)

    def test_native_unknown_identities_never_reach_upstream_or_create_unmetered_leaf(self):
        parent = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        child = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        other = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        with self.meter() as meter:
            session = meter.session("B3:parent", native_threads=True)
            self.assertEqual(self.send(session)[0], 403)
            meter.bind_native(session["session_id"], parent)
            for headers in ({}, {"thread-id": child}, {"thread-id": parent, "x-openai-subagent": "unknown"},
                            {"thread-id": child, "x-codex-parent-thread-id": other, "x-openai-subagent": "collab_spawn"}):
                self.assertEqual(self.send(session, headers=headers)[0], 403)
            self.assertEqual(self.calls, [])
            self.assertEqual(self.budget.snapshot()["requests"], [])
            self.assertEqual(self.send(session, headers={"thread-id": parent})[0], 200)
            headers = {"thread-id": child, "x-codex-parent-thread-id": parent, "x-openai-subagent": "collab_spawn"}
            self.assertEqual(self.send(session, headers=headers)[0], 200)
            self.assertEqual(self.send(session, "/responses/compact", headers=headers)[0], 200)
            self.assertEqual(self.send(session, headers={**headers, "thread-id": other})[0], 429)
        state = self.budget.snapshot()
        self.assertEqual(len(state["sessions"]), 2)
        self.assertEqual(len(state["requests"]), 3)
        leaf = next(row["session"] for row in state["native_threads"] if row["parent"] == parent)
        self.assertEqual([row["session"] for row in state["requests"]], [session["session_id"], leaf, leaf])
        with self.meter() as meter:
            resumed = meter.resume_session(session["session_id"], "B3:parent")
            self.assertEqual(self.send(resumed)[0], 403)
            self.assertEqual(self.send(resumed, headers=headers)[0], 200)
        self.assertEqual(len(self.budget.snapshot()["sessions"]), 2)

    def test_resume_uses_exact_reserved_identity_without_refunding_or_adding_a_session(self):
        with self.meter() as meter:
            first = meter.session("fixture:resume")
            self.send(first)
        with self.meter() as meter:
            with self.assertRaisesRegex(BudgetError, "unreserved_recovery"):
                meter.resume_session(first["session_id"], "other-label")
            resumed = meter.resume_session(first["session_id"], "fixture:resume")
            self.assertNotEqual(first["token"], resumed["token"])
            with self.assertRaisesRegex(BudgetError, "already_bound"):
                meter.resume_session(first["session_id"], "fixture:resume")
            self.send(resumed)
        state = self.budget.snapshot()
        self.assertEqual(len(state["sessions"]), 1)
        self.assertEqual(len(state["requests"]), 2)
        self.assertEqual({row["session"] for row in state["requests"]}, {first["session_id"]})

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.budget = WorkflowBudget(self.temp.name, "c" * 64)
        self.calls = []
        self.status = 200
        self.stall = False
        self.started = threading.Event()
        self.release = threading.Event()
        owner = self
        class Upstream(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *_args):
                pass
            def do_POST(self):
                owner.calls.append((self.path, self.headers.get("Authorization")))
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(owner.status)
                self.send_header("Content-Type", "text/event-stream")
                body = b"data: {\"type\":\"response.completed\"}\n\n"
                if owner.status == 302:
                    self.send_header("Location", "http://127.0.0.1:1/forbidden")
                    body = b"authentication sentinel must not be forwarded"
                self.send_header("Content-Length", str(len(body) + int(owner.stall)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                owner.started.set()
                if owner.stall:
                    owner.release.wait(5)
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        self.thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_upstream)

    def close_upstream(self):
        self.release.set()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.thread.join()

    def meter(self):
        return MeteredResponses(self.budget, f"http://127.0.0.1:{self.upstream.server_port}/v1",
                                "outside-upstream-sentinel", "synthetic-model")

    def send(self, session, path="/responses", *, token=None, model="synthetic-model", raw=None, headers=None):
        request = urllib.request.Request(session["base_url"] + path,
            data=json.dumps({"model": model, "input": "synthetic fixture"}).encode() if raw is None else raw,
            headers={"Authorization": "Bearer " + (session["token"] if token is None else token),
                     "Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def test_request_49_is_not_forwarded_even_under_parallel_requests(self):
        with self.meter() as meter:
            session = meter.session("before:P1")
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(lambda _n: self.send(session), range(64)))
        self.assertEqual(sum(status == 200 for status, _ in results), 48)
        self.assertEqual(sum(status == 429 for status, _ in results), 16)
        self.assertEqual(len(self.calls), 48)
        self.assertEqual(len(self.budget.snapshot()["requests"]), 48)
        self.assertTrue(all(path == "/v1/responses" and auth == "Bearer outside-upstream-sentinel"
                            for path, auth in self.calls))
        self.assertNotIn(b"outside-upstream-sentinel", b"".join(body for _, body in results))

    def test_ambiguous_json_and_unsafe_authorization_are_rejected_before_any_request_is_charged(self):
        with self.meter() as meter:
            session = meter.session("fixture:strict-json")
            for raw in (
                b'{"model":"other-model","model":"synthetic-model","input":"fixture"}',
                b'{"model":"synthetic-model","input":{"duplicate":1,"duplicate":2}}',
                b'{"model":"synthetic-model","input":' + b'[' * 1100 + b'0' + b']' * 1100 + b'}',
                b'{"model":"synthetic-model","temperature":NaN}',
            ):
                with self.subTest(raw_length=len(raw)):
                    self.assertEqual(self.send(session, raw=raw)[0], 400)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.budget.snapshot()["requests"], [])
        for key in ("synthetic\nheader", "synthetic\rheader", "合成凭据", "embedded\x00value"):
            with self.subTest(key_length=len(key)), self.assertRaisesRegex(ValueError, "^invalid_metered_provider$"):
                probe = MeteredResponses(self.budget, "https://example.invalid/v1", key, "synthetic-model")
                probe.server.server_close()

    def test_streaming_compact_failures_and_new_meter_share_the_same_nonrefundable_budget(self):
        with self.meter() as meter:
            session = meter.session("candidate:P6")
            self.assertEqual(self.send(session, "/responses/compact")[0], 200)
            self.status = 503
            self.assertEqual(self.send(session)[0], 502)
            self.status = 302
            status, body = self.send(session)
            self.assertEqual((status, body), (502, b""))
        self.status = 200
        with self.meter() as restarted:
            session = restarted.session("candidate:P6-retry")
            self.assertEqual(self.send(session)[0], 200)
        state = self.budget.snapshot()
        self.assertEqual(len(state["sessions"]), 2)
        self.assertEqual(len(state["requests"]), 4)
        self.assertEqual(state["requests"][0]["kind"], "compact")
        self.assertEqual(len(self.calls), 4)

    def test_unknown_paths_tokens_models_and_websocket_upgrade_do_not_reach_upstream(self):
        with self.meter() as meter:
            session = meter.session("fixture")
            self.assertEqual(self.send(session, "/arbitrary")[0], 404)
            self.assertEqual(self.send(session, token="wrong")[0], 401)
            self.assertEqual(self.send(session, model="other")[0], 400)
            request = urllib.request.Request(session["base_url"] + "/responses", data=b"{}",
                headers={"Authorization": "Bearer " + session["token"], "Upgrade": "websocket"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request, timeout=10)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.budget.snapshot()["requests"], [])

    def test_cancellation_closes_active_streams_without_refunding_the_request(self):
        self.stall = True
        meter = self.meter()
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                with meter:
                    session = meter.session("fixture:cancel")
                    pending = pool.submit(self.send, session)
                    self.assertTrue(self.started.wait(3))
                try:
                    pending.result(timeout=3)
                except (OSError, http.client.HTTPException):
                    pass
                self.assertTrue(pending.done())
                self.assertFalse(meter.thread.is_alive())
                self.assertEqual(meter.connections, set())
                self.assertEqual(meter.api_key, "")
                self.assertEqual(len(self.budget.snapshot()["requests"]), 1)
            finally:
                self.release.set()


if __name__ == "__main__":
    unittest.main()
