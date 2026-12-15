import codecs
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import os
import py_compile
import subprocess
import sys
import threading
from tempfile import TemporaryDirectory
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "loop-engineering" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import rve_kernel as kernel


class KernelTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / "total.py"
        self.old = "def total():\n    value = 11\n    return value"
        self.fixed = self.old.replace("11", "12")
        self.target.write_bytes(self.old.encode())
        # A real check, outside the editable target. Avoid stale .pyc on rapid rewrites.
        self.check = [sys.executable, "-c",
                      "exec(open('total.py', encoding='utf-8-sig').read()); assert total() == 12"]
        self.calls = []

    def run_loop(self, *answers, limit=5, check=None, strong=None):
        def decide(model, snapshot):
            self.calls.append((model, snapshot))
            answer = answers[len(self.calls) - 1]
            return answer if isinstance(answer, str) else json.dumps(answer)

        return kernel.run_loop(self.root, "total.py", "Return twelve", check or self.check,
                               decide, fast="quick", strong=strong, limit=limit)

    def patch(self, old=None, new=None, file="total.py"):
        return {"action": "PATCH", "diagnosis": "Total returns the wrong value.",
                "edits": [{"file": file, "search": self.old if old is None else old,
                           "replace": self.fixed if new is None else new}]}

    def test_baseline_pass_makes_no_model_call(self):
        self.target.write_text(self.fixed, encoding="utf-8")
        self.assertEqual(self.run_loop(), {"action": "DONE"})
        self.assertEqual(self.calls, [])

    def test_final_patch_is_verified_and_preserves_bytes_around_it(self):
        self.target.write_bytes(codecs.BOM_UTF8 + (self.old + "\n").replace("\n", "\r\n").encode())
        self.assertEqual(self.run_loop(self.patch(), limit=1), {"action": "DONE"})
        self.assertEqual(self.target.read_bytes(),
                         codecs.BOM_UTF8 + (self.fixed + "\n").replace("\n", "\r\n").encode())

    def test_empty_target_can_be_populated_and_verified(self):
        for prefix in (b"", codecs.BOM_UTF8):
            with self.subTest(prefix=prefix):
                self.calls.clear()
                self.target.write_bytes(prefix)
                self.assertEqual(self.run_loop(self.patch(old="", new=self.fixed + "\n"), limit=1),
                                 {"action": "DONE"})
                view = self.calls[0][1]["TARGET_STATE"]
                self.assertEqual(view, {"file": "total.py", "start_line": 0, "end_line": 0, "text": ""})
                self.assertEqual(self.target.read_bytes(), prefix + (self.fixed + "\n").encode())

    def test_empty_target_requires_one_edit_with_empty_search(self):
        self.target.write_bytes(b"")
        seed = self.patch(old="")
        for patch in (self.patch(), self.patch(old="", new=""),
                      self.patch(old="", new="\n".join(["# line"] * 11)),
                      dict(seed, edits=seed["edits"] * 2)):
            with self.subTest(patch=patch):
                self.calls.clear()
                self.assertEqual(self.run_loop(patch, limit=1)["action"], "ESCALATE")
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.target.read_bytes(), b"")

    def test_target_resolves_unresolved_project_root(self):
        unresolved = self.root / ".." / self.root.name
        self.assertEqual(kernel._target(unresolved, "total.py"), self.target.resolve())

    def test_target_accepts_root_alias_and_rejects_symlink_within_it(self):
        alias = self.root / "root-alias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
            (self.root / "file-alias.py").symlink_to(self.target)
        except OSError as exc:
            self.skipTest(f"Symbolic links unavailable: {exc}")
        self.assertEqual(kernel._target(alias, "total.py"), self.target.resolve())
        with self.assertRaises(kernel.Stopped):
            kernel._target(alias, "file-alias.py")

    def test_verifier_reads_source_when_existing_bytecode_would_falsely_pass(self):
        self.target.write_bytes(self.fixed.encode())
        stamp = self.target.stat().st_mtime_ns
        py_compile.compile(str(self.target), doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        self.target.write_bytes(self.old.encode())
        os.utime(self.target, ns=(stamp, stamp))
        check = [sys.executable, "-c", "from total import total; assert total() == 12"]
        self.assertEqual(self.run_loop(self.patch(), check=check), {"action": "DONE"})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.target.read_text(), self.fixed)

    def test_existing_writer_lock_prevents_overwrite(self):
        lock = self.root / ".total.py.rveloop.lock"
        lock.write_bytes(b"")
        self.assertIn("locked", self.run_loop(self.patch())["diagnosis"])
        self.assertTrue(lock.is_file())
        self.assertEqual(self.target.read_text(), self.old)

    def test_invalid_decisions_never_write(self):
        cases = ['```json\n{"action":"DONE"}\n```', '{"action":"DONE","action":"PATCH"}',
                 {"action": "DONE"}, self.patch(file="../total.py"), self.patch(new=self.old),
                 self.patch(old="value = 11"), self.patch(old="x\ny\nz"),
                 dict(self.patch(), diagnosis="word " * 13),
                 dict(self.patch(), edits=self.patch()["edits"] * 2),
                 dict(self.patch(), undocumented=True)]
        for decision in cases:
            with self.subTest(decision=decision):
                self.calls.clear()
                self.assertEqual(self.run_loop(decision, limit=1)["action"], "ESCALATE")
                self.assertEqual(self.target.read_bytes(), self.old.encode())

    def test_invalid_second_edit_cannot_partially_write_first(self):
        patch = self.patch()
        patch["edits"].append(dict(patch["edits"][0], search="missing\nfrom\ntarget"))
        self.assertEqual(self.run_loop(patch, limit=1)["action"], "ESCALATE")
        self.assertEqual(self.target.read_text(), self.old)

    def test_ambiguous_search_rejected_even_when_one_copy_is_outside_window(self):
        self.target.write_text(self.old + "\n" + "# spacer\n" * 100 + self.old)
        before = self.target.read_bytes()
        self.assertEqual(self.run_loop(self.patch(), limit=1)["action"], "ESCALATE")
        self.assertEqual(self.target.read_bytes(), before)

    def test_window_tracks_target_and_bounds_trace_and_payload(self):
        self.target.write_text("# distant\n" + "# filler\n" * 100 + self.old)
        check = [sys.executable, "-c",
                 "exec(open('total.py').read()); print('noise\\n'*100); "
                 "print('total.py:103: incorrect value'); assert total() == 12"]
        self.assertEqual(self.run_loop(self.patch(), check=check), {"action": "DONE"})
        state = self.calls[0][1]
        self.assertGreater(state["TARGET_STATE"]["start_line"], 1)
        self.assertNotIn("# distant", state["TARGET_STATE"]["text"])
        self.assertLessEqual(len(state["ERROR_DELTA"].splitlines()), 20)
        self.assertEqual(state["verifier_status"], "FAIL")

    def test_rejected_decision_supplies_feedback_and_preserves_budget(self):
        self.assertEqual(self.run_loop({"action": "DONE"}, self.patch(), limit=2), {"action": "DONE"})
        self.assertIn("DONE", self.calls[1][1]["rejection"])

    def test_repeat_switches_tiers_and_stops_after_three_failed_mutations(self):
        answers = [self.patch(old=self.old.replace("11", str(i)), new=self.old.replace("11", str(i+1)))
                   for i in (11, 12, 13)]
        check = [sys.executable, "-c", "raise SystemExit('same failure')"]
        result = self.run_loop(*answers, check=check, strong="strong")
        self.assertEqual(result["action"], "ESCALATE")
        self.assertEqual([model for model, _ in self.calls], ["quick", "strong", "strong"])
        snapshot = self.calls[1][1]
        self.assertEqual(snapshot["last_error_hash"], snapshot["error_hash"])
        self.assertTrue(snapshot["repeated_error"])
        self.assertNotIn("messages", snapshot)

    def test_error_hash_ignores_test_runner_timing_but_keeps_assertion_values(self):
        for summary in ("Ran 2 tests in 0.002s", "=== 1 failed in 0.002s ==="):
            delta = "AssertionError: 11 != 12\n" + summary
            self.assertEqual(kernel._error_hash(delta), kernel._error_hash(delta.replace("0.002", "0.120")))
            self.assertNotEqual(kernel._error_hash(delta), kernel._error_hash(delta.replace("11", "13")))

    def test_stale_snapshot_preserves_concurrent_edit(self):
        def decide(model, snapshot):
            self.target.write_text("# changed independently")
            return json.dumps(self.patch())
        result = kernel.run_loop(self.root, "total.py", "Return twelve", self.check, decide, limit=1)
        self.assertEqual(result["action"], "ESCALATE")
        self.assertEqual(self.target.read_text(), "# changed independently")

    def test_cli_stdio_consumes_decision_and_verifies(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "rve_kernel.py"), "--stdio", "--target", "total.py",
             "--spec", "Return twelve", "--", *self.check], cwd=self.root, text=True,
            input=json.dumps(self.patch()) + "\n", capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        request, terminal = map(json.loads, result.stdout.splitlines())
        self.assertEqual([m["role"] for m in request["messages"]], ["system", "user"])
        self.assertEqual(terminal, {"action": "DONE"})

    def test_model_escalation_stops_without_mutation(self):
        decision = {"action": "ESCALATE", "diagnosis": "The expected total is unspecified."}
        self.assertEqual(self.run_loop(decision), decision)
        self.assertEqual(self.target.read_text(), self.old)

    def test_missing_and_timed_out_verifiers_never_call_model(self):
        self.assertEqual(self.run_loop(check=["rveloop-nonexistent-program"])["action"], "ESCALATE")
        result = kernel.run_loop(self.root, "total.py", "Return twelve",
                                 [sys.executable, "-c", "import time; time.sleep(10)"],
                                 lambda *_: self.fail("Unexpected call"), timeout=0.1)
        self.assertIn("timed out", result["diagnosis"])
        self.assertEqual(self.calls, [])

    def test_out_of_window_edit_is_rejected(self):
        self.target.write_text("# filler\n" * 120 + self.old)
        before = self.target.read_bytes()
        self.assertEqual(self.run_loop(self.patch(), limit=1)["action"], "ESCALATE")
        self.assertEqual(self.target.read_bytes(), before)

    def test_reverted_failing_state_is_rejected(self):
        bad = self.old.replace("11", "13")
        result = self.run_loop(self.patch(new=bad), self.patch(old=bad, new=self.old), limit=2)
        self.assertEqual(result["action"], "ESCALATE")
        self.assertIn("already failed", result["diagnosis"])
        self.assertEqual(self.target.read_text(), bad)

    def test_endpoint_driver_options_and_actual_patch(self):
        bodies = []
        response = json.dumps(self.patch())
        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                body = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
                bodies.append((body, handler.path))
                content = response[1:] if body["messages"][-1]["role"] == "assistant" else response
                handler.send_response(200)
                handler.end_headers()
                handler.wfile.write(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
            try:
                for prefill in (False, True):
                    self.target.write_bytes(self.old.encode())
                    options = ["--prefill", "--no-json-mode"] if prefill else []
                    proc = subprocess.run(
                        [sys.executable, str(SCRIPTS / "rve_kernel.py"), "--target", "total.py",
                         "--spec", "Return twelve", "--model", "local-model", "--endpoint", url,
                         *options, "--", *self.check], cwd=self.root, text=True,
                        capture_output=True, timeout=15)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(json.loads(proc.stdout), {"action": "DONE"})
                    body, path = bodies[-1]
                    self.assertEqual(path, "/v1/chat/completions")
                    self.assertEqual((body["model"], body["temperature"], body["max_tokens"]),
                                     ("local-model", 0, 800))
                    self.assertEqual(body.get("response_format"), None if prefill else {"type":"json_object"})
                    self.assertEqual(body["messages"][0]["content"], kernel.DIRECTIVE)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
