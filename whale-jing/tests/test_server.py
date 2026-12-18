# -*- coding: utf-8 -*-
"""server/app.py 接口与安全校验测试（仅标准库）。"""

import http.client
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

import app  # noqa: E402


class ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_key = app.LLM_KEY
        app.LLM_KEY = ""
        cls.httpd = app.make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_port
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        app.LLM_KEY = cls._orig_key

    def setUp(self):
        app.LLM_KEY = ""

    def origin(self):
        return "http://127.0.0.1:%d" % self.port

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Origin": self.origin()}
        if body is not None:
            h["Content-Type"] = "application/json"
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
        if headers:
            h.update(headers)
        url = quote(path, safe="/%?=&")
        conn.request(method, url, body=body, headers=h)
        resp = conn.getresponse()
        data = resp.read()
        result = (resp.status, {k.lower(): v for k, v in resp.getheaders()}, data)
        conn.close()
        return result

    def json_body(self, data):
        return json.loads(data.decode("utf-8"))

    def chat_body(self, n=1, content="你好"):
        return {"messages": [{"role": "user", "content": content} for _ in range(n)]}

    # ---------------- 健康检查 ----------------
    def test_health_ok_without_key_and_hides_base(self):
        status, headers, data = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        body = self.json_body(data)
        self.assertTrue(body.get("ok"))
        self.assertFalse(body.get("llm"))
        self.assertNotIn("base", body)
        self.assertTrue(body.get("stream"))

    def test_health_reports_model_when_key_present(self):
        app.LLM_KEY = "test-key"
        app.LLM_MODEL = "test-model"
        try:
            status, _, data = self.request("GET", "/api/health")
            body = self.json_body(data)
            self.assertEqual(status, 200)
            self.assertTrue(body.get("llm"))
            self.assertEqual(body.get("model"), "test-model")
            self.assertNotIn("test-key", data.decode("utf-8"))
        finally:
            app.LLM_KEY = ""

    # ---------------- 静态白名单 ----------------
    def test_index_served(self):
        status, headers, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn("鲸灵", data.decode("utf-8"))

    def test_js_mime_is_javascript(self):
        status, headers, data = self.request("GET", "/js/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("content-type", ""))
        self.assertGreater(len(data), 1000)

    def test_vendor_and_css_served(self):
        for path in ("/styles.css", "/js/brain.js", "/js/vrm-avatar.js", "/vendor/three.module.js"):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 200, path)

    def test_static_whitelist_blocks_other_paths(self):
        blocked = [
            "/建模/index.html",
            "/鲸鱼娘模型文件，含工作台.rar",
            "/server/app.py",
            "/README.md",
            "/tests/test_server.py",
            "/.gitignore",
            "/../server/app.py",
        ]
        for path in blocked:
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 403, "应拒绝访问 %s，实际 %s" % (path, status))

    # ---------------- Origin / CORS ----------------
    def test_cross_origin_post_rejected(self):
        status, _, data = self.request(
            "POST", "/api/chat", body=self.chat_body(),
            headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)
        self.assertIn("forbidden origin", data.decode("utf-8"))

    def test_missing_origin_rejected(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps(self.chat_body())
        conn.request("POST", "/api/chat", body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)

    def test_options_origin_check(self):
        status, headers, _ = self.request("OPTIONS", "/api/chat", headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, headers, _ = self.request("OPTIONS", "/api/chat")
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("access-control-allow-origin"), self.origin())

    # ---------------- 参数校验 ----------------
    def test_chat_without_key_returns_503(self):
        status, _, data = self.request("POST", "/api/chat", body=self.chat_body())
        self.assertEqual(status, 503)
        self.assertIn("LLM_API_KEY", data.decode("utf-8"))

    def test_stream_without_key_returns_503(self):
        status, _, _ = self.request("POST", "/api/chat/stream", body=self.chat_body())
        self.assertEqual(status, 503)

    def test_body_too_large_returns_413(self):
        payload = json.dumps({"messages": [{"role": "user", "content": "x" * 40000}]}).encode("utf-8")
        status, _, _ = self.request("POST", "/api/chat", body=payload)
        self.assertEqual(status, 413)

    def test_too_many_messages_returns_400(self):
        status, _, data = self.request("POST", "/api/chat", body=self.chat_body(n=21))
        self.assertEqual(status, 400)
        self.assertIn("too many messages", data.decode("utf-8"))

    def test_message_too_long_returns_400(self):
        app.LLM_KEY = "test-key"
        app.LLM_BASE = "https://invalid.invalid/v1"
        try:
            status, _, data = self.request(
                "POST", "/api/chat",
                body={"messages": [{"role": "user", "content": "x" * 2001}]}
            )
            self.assertEqual(status, 400)
            self.assertIn("too long", data.decode("utf-8"))
        finally:
            app.LLM_KEY = ""

    def test_invalid_role_and_bad_json_return_400(self):
        status, _, _ = self.request(
            "POST", "/api/chat",
            body={"messages": [{"role": "tool", "content": "hi"}]}
        )
        self.assertEqual(status, 400)
        status, _, _ = self.request("POST", "/api/chat", body="not-json")
        self.assertEqual(status, 400)
        status, _, _ = self.request("POST", "/api/chat", body={"messages": []})
        self.assertEqual(status, 400)

    def test_unknown_api_post_returns_404(self):
        status, _, _ = self.request("POST", "/api/unknown", body=self.chat_body())
        self.assertEqual(status, 404)

    def test_upstream_error_is_generic_and_hides_key(self):
        app.LLM_KEY = "sk-secret-test-key"
        app.LLM_BASE = "http://127.0.0.1:1/v1"
        try:
            status, _, data = self.request("POST", "/api/chat", body=self.chat_body())
            text = data.decode("utf-8")
            self.assertEqual(status, 502)
            self.assertNotIn("sk-secret-test-key", text)
            self.assertNotIn("127.0.0.1:1", text)
        finally:
            app.LLM_KEY = ""


class MockUpstreamHandler(BaseHTTPRequestHandler):
    """最小 OpenAI 兼容 mock：支持 stream 与非 stream。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.close_connection = True
        try:
            if body.get("stream"):
                content = '{"intent":"greeting","emotion":"happy","reply":"你好呀"}'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                for i in range(0, len(content), 10):
                    chunk = content[i:i + 10]
                    payload = json.dumps(
                        {"model": "mock-model", "choices": [{"delta": {"content": chunk}}]},
                        ensure_ascii=False,
                    )
                    self.wfile.write(("data: " + payload + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                data = json.dumps(
                    {"model": "mock-model", "choices": [{"message": {"content": "mock-reply"}}]},
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


class UpstreamIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig = (app.LLM_KEY, app.LLM_BASE, app.LLM_MODEL)
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstreamHandler)
        cls.upstream.daemon_threads = True
        cls.upstream_port = cls.upstream.server_port
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()

        app.LLM_KEY = "test-key"
        app.LLM_BASE = "http://127.0.0.1:%d/v1" % cls.upstream_port
        app.LLM_MODEL = "mock-model"
        cls.httpd = app.make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.upstream.shutdown()
        cls.upstream.server_close()
        app.LLM_KEY, app.LLM_BASE, app.LLM_MODEL = cls._orig

    def post(self, path, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {
            "Origin": "http://127.0.0.1:%d" % self.port,
            "Content-Type": "application/json",
        }
        conn.request("POST", path, body=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=h)
        resp = conn.getresponse()
        data = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, headers, data

    def test_nonstream_proxy(self):
        status, headers, data = self.post("/api/chat", {"messages": [{"role": "user", "content": "你好"}]})
        self.assertEqual(status, 200)
        body = json.loads(data.decode("utf-8"))
        self.assertTrue(body.get("ok"))
        self.assertEqual(body.get("content"), "mock-reply")
        self.assertEqual(body.get("model"), "mock-model")
        self.assertNotIn("test-key", data.decode("utf-8"))

    def test_stream_proxy_reassembles_deltas(self):
        status, headers, data = self.post(
            "/api/chat/stream",
            {"messages": [{"role": "user", "content": "你好"}], "stream": True},
        )
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("content-type", ""))
        text = data.decode("utf-8")
        self.assertNotIn("test-key", text)
        events = []
        for line in text.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
        deltas = "".join(ev["delta"] for ev in events if "delta" in ev)
        self.assertEqual(deltas, '{"intent":"greeting","emotion":"happy","reply":"你好呀"}')
        self.assertGreaterEqual(sum(1 for ev in events if "delta" in ev), 2)
        done = [ev for ev in events if ev.get("done")]
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["content"], deltas)
        self.assertEqual(done[0]["model"], "mock-model")


if __name__ == "__main__":
    unittest.main()
