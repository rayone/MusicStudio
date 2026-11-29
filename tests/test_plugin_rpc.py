"""Tests for Resources/plugins/sdk/plugin_rpc.py against a real plugin process.

Stdlib-only (``python3 -m unittest discover tests``).
"""
import json
import os
import queue
import subprocess
import sys
import threading
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_FIXTURE = os.path.join(_HERE, "fixtures", "rpc_fixture_plugin.py")


class PluginSession:
    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, _FIXTURE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1)
        self.lines: queue.Queue[str] = queue.Queue()
        self.stderr: list[str] = []
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines.put), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, self.stderr.append), daemon=True).start()

    @staticmethod
    def _pump(stream, sink):
        for line in stream:
            sink(line.rstrip("\n"))

    def send(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, request_id, method, params=None):
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})

    def next_message(self, timeout=10):
        """Next stdout line. Fails the test if it is not a JSON object."""
        line = self.lines.get(timeout=timeout)
        return json.loads(line)

    def until_response(self, request_id, timeout=10):
        seen = []
        while True:
            msg = self.next_message(timeout)
            if msg.get("id") == request_id and ("result" in msg or "error" in msg):
                return msg, seen
            seen.append(msg)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            stream.close()


class PluginRpcTests(unittest.TestCase):
    def setUp(self):
        self.session = PluginSession()
        self.addCleanup(self.session.close)

    def test_initialize_reports_protocol_and_identity(self):
        self.session.request(1, "initialize", {"protocol": 1})
        reply, _ = self.session.until_response(1)
        self.assertEqual(reply["result"]["protocol"], 1)
        self.assertEqual(reply["result"]["id"], "fixture")

    def test_stdout_noise_does_not_reach_protocol_stream(self):
        self.session.request(7, "test.echo", {"value": "hi"})
        reply, before = self.session.until_response(7)  # every stdout line parsed as JSON
        self.assertEqual(reply["result"], {"echo": "hi"})
        self.assertEqual([m["method"] for m in before], ["progress"])
        self.assertEqual(before[0]["params"]["request_id"], 7)
        self.session.request(8, "shutdown")
        self.session.until_response(8)
        self.session.proc.wait(timeout=10)
        self.assertIn("noise via print", self.session.stderr)
        self.assertIn("noise via fd 1", self.session.stderr)

    def test_cancel_stops_running_job_and_session_continues(self):
        self.session.request(9, "test.slow")
        self.session.send({"jsonrpc": "2.0", "method": "cancel", "params": {"request_id": 9}})
        reply, _ = self.session.until_response(9, timeout=5)
        self.assertEqual(reply["error"]["code"], -32800)
        self.session.request(10, "test.echo", {"value": "after"})
        reply, _ = self.session.until_response(10)
        self.assertEqual(reply["result"], {"echo": "after"})

    def test_errors_are_short_and_keep_the_session(self):
        self.session.proc.stdin.write("not json\n")
        self.session.proc.stdin.flush()
        self.assertEqual(self.session.next_message()["error"]["code"], -32700)
        self.session.request(11, "test.missing")
        reply, _ = self.session.until_response(11)
        self.assertEqual(reply["error"]["code"], -32601)
        self.session.request(12, "test.fail")
        reply, _ = self.session.until_response(12)
        self.assertEqual(reply["error"], {"code": -32004, "message": "with a second line"})

    def test_shutdown_exits_cleanly(self):
        self.session.request(13, "shutdown")
        reply, _ = self.session.until_response(13)
        self.assertEqual(reply["result"], {})
        self.assertEqual(self.session.proc.wait(timeout=10), 0)


class StandaloneCommandTests(unittest.TestCase):
    def test_stdout_holds_only_the_result(self):
        run = subprocess.run([sys.executable, _FIXTURE, "echo", "solo"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout.splitlines(), ['{"echo": "solo"}'])
        self.assertIn("noise via fd 1", run.stderr)


if __name__ == "__main__":
    unittest.main()
