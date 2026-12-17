"""Exercise the CLI with isolated fake workers, without loading anyone's settings."""

import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("coding", "research", "long_context")


class MockWorker(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def respond(self):
        server = self.server
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        server.requests.append(
            (
                self.path,
                json.loads(raw) if raw else None,
                self.headers.get("Authorization"),
            )
        )
        status, value = server.replies.pop(0) if server.replies else (500, {})
        if status == "delay":
            time.sleep(0.25)
            status = 200
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        try:
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "/untrusted")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


def reply(content="mock answer"):
    return 200, {"choices": [{"message": {"content": content}}]}


class RouterTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        for file in (
            "router.py",
            "setup_router.py",
            "run.sh",
            "config/router_config.example.json",
            "prompts/coding_worker.txt",
            "prompts/research_worker.txt",
            "prompts/long_context_worker.txt",
        ):
            dest = self.root / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / file, dest)
        self.env = {
            "HOME": str(self.root),
            "PATH": os.environ["PATH"],
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
        }
        self.config = self.root / "config/router_config.json"
        self.overrides = self.root / "config/.env"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockWorker)
        self.server.requests, self.server.replies = [], []
        thread = threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.command("setup")
        self.cfg = json.loads(self.config.read_text())
        for role in ROLES:
            self.cfg["endpoints"][role] = {
                "base_url": f"{self.base_url}/{role}/v1",
                "model": role,
            }
        self.cfg["max_retries_per_task"] = 0
        self.save()

    def save(self):
        self.config.write_text(json.dumps(self.cfg), encoding="utf-8")

    def command(self, *args, expected=0, stdin="", direct=False):
        run = [sys.executable, "router.py"] if direct else [str(self.root / "run.sh")]
        result = subprocess.run(
            [*run, *args],
            cwd=self.root,
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        self.assertEqual(result.returncode, expected)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_setup_is_private_offline_and_never_replaces_custom_files(self):
        before = self.config.read_bytes()
        self.command("setup")
        self.assertEqual(before, self.config.read_bytes())
        self.command("env")
        self.assertTrue(
            all(
                line.startswith("#") for line in self.overrides.read_text().splitlines()
            )
        )
        self.overrides.write_text("ROUTER_TEMP_CODING=0.1\n")
        self.command("env")
        self.assertEqual(self.overrides.read_text(), "ROUTER_TEMP_CODING=0.1\n")
        if os.name == "posix":
            for path in (self.config, self.overrides):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(self.server.requests, [])

    def test_automatic_roles_and_manual_override(self):
        for task, mode, role in [
            ("fix this bug", "auto", "coding"),
            ("compare these ideas", "auto", "research"),
            ("summarize my notes", "auto", "long_context"),
            ("Summarize the latest notes", "auto", "long_context"),
            ("Summarize the latest notes", "coding", "coding"),
            ("hello", "auto", "research"),
            ("write code", "research", "research"),
        ]:
            with self.subTest(task=task, role=role, mode=mode):
                self.server.replies = [reply()]
                result = self.command(task, mode)
                path, body, auth = self.server.requests[-1]
                self.assertEqual(path, f"/{role}/v1/chat/completions")
                self.assertEqual(body["model"], role)
                self.assertIn(task, body["messages"][1]["content"])
                self.assertIsNone(auth)
                self.assertEqual(result.stdout, "mock answer\n")
                self.assertNotIn(task, result.stderr)

    def test_stdin_unicode_and_single_pass_prompt_substitution(self):
        task = "لخّص النص {{criteria}}"
        self.server.replies = [reply("تم")]
        result = self.command(
            "--task",
            "-",
            "--mode",
            "long_context",
            "--constraints",
            "concise",
            "--criteria",
            "one",
            "two",
            direct=True,
            stdin=task,
        )
        self.assertEqual(result.stdout, "تم\n")
        prompt = self.server.requests[0][1]["messages"][1]["content"]
        self.assertIn(task, prompt)
        self.assertIn("concise", prompt)
        self.assertIn("one; two", prompt)

    def test_transient_failure_retries_then_uses_fallback(self):
        self.cfg["max_retries_per_task"] = 1
        self.save()
        self.server.replies = [(503, {}), (429, {}), reply()]
        result = self.command("fix a test")
        self.assertEqual(
            [req[1]["model"] for req in self.server.requests],
            ["coding", "coding", "research"],
        )
        self.assertIn("[worker=research]", result.stderr)

    def test_timeout_and_invalid_responses_use_fallback(self):
        self.cfg["request_timeout_seconds"]["coding"] = 0.08
        self.save()
        for failure in [
            ("delay", {}),
            (200, b"{"),
            (200, {"choices": []}),
            reply(""),
            (307, {}),
        ]:
            with self.subTest(status=failure[0]):
                self.server.requests.clear()
                self.server.replies = [failure, reply("recovered")]
                result = self.command("fix the bug")
                self.assertEqual(result.stdout, "recovered\n")
                self.assertEqual(
                    [r[0] for r in self.server.requests],
                    ["/coding/v1/chat/completions", "/research/v1/chat/completions"],
                )

    def test_keys_priorities_error_redaction_and_no_prompt_log(self):
        marker = secrets.token_hex(16)
        secret = secrets.token_hex(32)
        self.overrides.write_text(
            "ROUTER_MODEL_CODING=from-file\nROUTER_TEMP_CODING=0.5\n"
        )
        self.env.update(
            ROUTER_MODEL_CODING="from-process", ROUTER_API_KEY_CODING=secret
        )
        self.server.replies = [
            (401, {"error": marker + secret}),
            reply("accepted " + secret),
        ]
        result = self.command("-", "coding", stdin=marker)
        self.assertEqual(self.server.requests[0][1]["model"], "from-process")
        self.assertEqual(self.server.requests[0][1]["temperature"], 0.5)
        self.assertTrue(self.server.requests[0][2] == "Bearer " + secret)
        self.assertIsNone(self.server.requests[1][2])
        self.assertTrue(secret not in result.stdout + result.stderr)
        self.assertTrue(marker not in result.stdout + result.stderr)
        self.assertFalse((self.root / "logs").exists())
        self.assertFalse(
            any(
                marker.encode() in p.read_bytes()
                for p in self.root.rglob("*")
                if p.is_file()
            )
        )

    def test_health_reports_only_model_counts_and_detects_bad_shapes(self):
        models = 200, {"data": [{"id": "private-model-id"}]}
        self.server.replies = [models] * 3
        result = self.command("health")
        self.assertEqual(result.stdout.count("models=1"), 3)
        self.assertNotIn("private-model-id", result.stdout)
        self.assertTrue(
            all(
                path.endswith("/models") and body is None
                for path, body, _ in self.server.requests
            )
        )
        self.server.replies = [models, (200, {"data": {}}), (503, {})]
        result = self.command("health", expected=1)
        self.assertEqual(result.stderr.count("[fail]"), 2)

    def test_one_worker_policy_does_not_forward_the_task(self):
        self.cfg["fallbacks"]["coding"] = ["coding"]
        self.save()
        self.server.replies = [(503, {}), reply()]
        self.command("fix this bug", expected=2)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.requests[0][1]["model"], "coding")

    def test_env_endpoint_override_and_failed_redirect_never_forward_credentials(self):
        self.env.update(
            ROUTER_ENDPOINT_CODING=self.base_url + "/alternate/v1",
            ROUTER_API_KEY_CODING=secrets.token_hex(20),
        )
        self.server.replies = [(307, {}), reply()]
        self.command("fix this bug")
        self.assertEqual(self.server.requests[0][0], "/alternate/v1/chat/completions")
        self.assertEqual(self.server.requests[1][0], "/research/v1/chat/completions")
        self.assertIsNone(self.server.requests[1][2])
        self.assertEqual(len(self.server.requests), 2)

    def test_exhaustion_returns_nonzero_without_dumping_server_body(self):
        self.server.replies = [
            (500, b"untrusted reply"),
            (401, b"another untrusted reply"),
        ]
        result = self.command("fix the bug", expected=2)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("untrusted", result.stderr)
        self.assertEqual(len(self.server.requests), 2)

    def test_malformed_configuration_and_missing_task_stop_before_network(self):
        self.command("-", expected=2)
        for value in ["-1", "nan", "invalid"]:
            self.env["ROUTER_TIMEOUT_CODING"] = value
            self.command("health", expected=2)
        del self.env["ROUTER_TIMEOUT_CODING"]
        for value in [
            "https://endpoint.invalid/v1",
            self.base_url + "/v1?secret=example",
            self.base_url.replace("http://", "http://user@") + "/v1",
            "file:///invalid",
            self.base_url + "/../other",
        ]:
            self.env["ROUTER_ENDPOINT_CODING"] = value
            result = self.command("health", expected=2)
            self.assertNotIn(value, result.stderr + result.stdout)
        del self.env["ROUTER_ENDPOINT_CODING"]
        self.cfg["fallbacks"]["coding"] = ["coding", "coding"]
        self.save()
        self.command("fix the bug", expected=2)
        self.config.write_text("{")
        self.command("health", expected=2)
        self.config.unlink()
        self.command("health", expected=2)
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()
