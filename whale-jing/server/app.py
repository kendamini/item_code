#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
鲸灵 · 本地服务
---------------
1. 按白名单提供前端静态资源（语音识别需要 localhost 安全上下文）。
2. /api/chat 代理 OpenAI 兼容接口（非流式）；/api/chat/stream 提供 SSE 流式。
3. API Key 只来自服务端环境变量，不写入文件、日志或响应。

用法（PowerShell）：
    $env:LLM_API_KEY="sk-..."
    $env:LLM_BASE_URL="https://api.deepseek.com/v1"
    $env:LLM_MODEL="deepseek-chat"
    python server/app.py

不配置 Key 也能启动，只是 /api/chat 会返回 503，前端自动使用本地意图引擎。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("PORT", "8787"))
LLM_KEY = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
LLM_BASE = (os.environ.get("LLM_BASE_URL") or "https://api.deepseek.com/v1").rstrip("/")
LLM_MODEL = os.environ.get("LLM_MODEL") or "deepseek-chat"

MAX_BODY_BYTES = 32 * 1024
MAX_MESSAGES = 20
MAX_MESSAGE_CHARS = 2000
ALLOWED_ROLES = {"system", "user", "assistant"}

SERVER_VERSION = "WhaleJing/0.2"

# URL 路径 -> 项目内相对路径（只允许这些静态资源，其余一律 403）
STATIC_MAP = {
    "/": "web/index.html",
    "/index.html": "web/index.html",
    "/styles.css": "web/styles.css",
    "/js/app.js": "web/js/app.js",
    "/js/brain.js": "web/js/brain.js",
    "/js/vrm-avatar.js": "web/js/vrm-avatar.js",
    "/preview.png": "preview.png",
    "/preview-talk.png": "preview-talk.png",
    "/models/whale-girl.vrm": "models/whale-girl.vrm",
    "/vendor/three.module.js": "vendor/three.module.js",
    "/vendor/three-vrm.module.js": "vendor/three-vrm.module.js",
    "/vendor/GLTFLoader.js": "vendor/GLTFLoader.js",
    "/vendor/BufferGeometryUtils.js": "vendor/BufferGeometryUtils.js",
    "/vendor/THREE-LICENSE.txt": "vendor/THREE-LICENSE.txt",
    "/vendor/three-vrm-LICENSE.txt": "vendor/three-vrm-LICENSE.txt",
}

MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".vrm": "application/octet-stream",
}


def upstream_url():
    if LLM_BASE.endswith("/chat/completions"):
        return LLM_BASE
    return LLM_BASE + "/chat/completions"


def validate_messages(messages):
    """返回 (ok, error_message)。"""
    if not isinstance(messages, list) or not messages:
        return False, "messages is required"
    if len(messages) > MAX_MESSAGES:
        return False, "too many messages (max %d)" % MAX_MESSAGES
    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            return False, "messages[%d] must be an object" % i
        role = msg.get("role")
        content = msg.get("content")
        if role not in ALLOWED_ROLES:
            return False, "messages[%d].role is invalid" % i
        if not isinstance(content, str):
            return False, "messages[%d].content must be a string" % i
        if len(content) > MAX_MESSAGE_CHARS:
            return False, "messages[%d].content too long (max %d)" % (i, MAX_MESSAGE_CHARS)
    return True, ""


class Handler(SimpleHTTPRequestHandler):
    server_version = SERVER_VERSION

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    # ---------------- 基础工具 ----------------
    def _url_path(self):
        return unquote(urlsplit(self.path).path)

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def guess_type(self, path):
        ext = os.path.splitext(str(path))[1].lower()
        if ext in MIME_OVERRIDES:
            return MIME_OVERRIDES[ext]
        return super().guess_type(path)

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return False
        try:
            parts = urlsplit(origin)
        except ValueError:
            return False
        if parts.scheme != "http":
            return False
        host = parts.hostname or ""
        if host not in ("127.0.0.1", "localhost"):
            return False
        try:
            origin_port = parts.port or 80
        except ValueError:
            return False
        return origin_port == self.server.server_port

    def _send_json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_sse_headers(self):
        # 服务端为 HTTP/1.0，SSE 不设 Content-Length，用 Connection: close 结束响应
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def _sse_send(self, obj):
        line = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    # ---------------- 静态资源白名单 ----------------
    def translate_path(self, path):
        url_path = unquote(urlsplit(path).path)
        rel = STATIC_MAP.get(url_path)
        if not rel:
            return os.path.join(ROOT, "__forbidden__")
        return os.path.join(ROOT, *rel.split("/"))

    def send_head(self):
        url_path = self._url_path()
        if url_path not in STATIC_MAP:
            self.send_error(403, "Forbidden")
            return None
        return super().send_head()

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        url_path = self._url_path().lower()
        if url_path.endswith((".vrm", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico")):
            self.send_header("Cache-Control", "public, max-age=3600")
        else:
            self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    # ---------------- HTTP 方法 ----------------
    def do_OPTIONS(self):
        if not self._origin_ok():
            self._send_json(403, {"error": "forbidden origin"})
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin"))
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Vary", "Origin")
        self.end_headers()

    def do_GET(self):
        path = self._url_path()
        if path == "/api/health":
            self._send_json(200, {
                "ok": True,
                "llm": bool(LLM_KEY),
                "model": LLM_MODEL if LLM_KEY else "",
                "stream": True,
            })
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if path not in STATIC_MAP:
            self._send_json(403, {"error": "forbidden"})
            return
        return super().do_GET()

    def _read_json_body(self):
        """读取并校验请求体，返回 (payload, error_response)。"""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None, (400, {"error": "invalid content-length"})
        if length > MAX_BODY_BYTES:
            return None, (413, {"error": "body too large (max %d bytes)" % MAX_BODY_BYTES})
        if length <= 0:
            return None, (400, {"error": "empty body"})
        try:
            raw = self.rfile.read(length)
            payload = json.loads(raw)
        except Exception:
            return None, (400, {"error": "bad json"})
        if not isinstance(payload, dict):
            return None, (400, {"error": "body must be a JSON object"})
        ok, err = validate_messages(payload.get("messages"))
        if not ok:
            return None, (400, {"error": err})
        return payload, None

    def do_POST(self):
        path = self._url_path()
        if path not in ("/api/chat", "/api/chat/stream"):
            self._send_json(404, {"error": "not found"})
            return
        if not self._origin_ok():
            self._send_json(403, {"error": "forbidden origin"})
            return

        payload, err = self._read_json_body()
        if err:
            self._send_json(err[0], err[1])
            return

        if not LLM_KEY:
            self._send_json(503, {
                "error": "未配置 LLM_API_KEY",
                "hint": "设置环境变量 LLM_API_KEY 后重启服务",
            })
            return

        stream = path == "/api/chat/stream" or bool(payload.get("stream"))
        body = {
            "model": payload.get("model") or LLM_MODEL,
            "messages": payload["messages"],
            "temperature": self._clamp_float(payload.get("temperature"), 0.0, 2.0, 0.85),
            "max_tokens": self._clamp_int(payload.get("max_tokens"), 1, 1024, 320),
            "stream": stream,
        }
        if stream:
            self._proxy_stream(body)
        else:
            self._proxy_once(body)

    @staticmethod
    def _clamp_float(value, lo, hi, default):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, v))

    @staticmethod
    def _clamp_int(value, lo, hi, default):
        try:
            v = int(value)
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, v))

    def _open_upstream(self, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + LLM_KEY,
        }
        if body.get("stream"):
            headers["Accept"] = "text/event-stream"
        req = urllib.request.Request(
            upstream_url(),
            data=data,
            headers=headers,
            method="POST",
        )
        return urllib.request.urlopen(req, timeout=60)

    def _proxy_once(self, body):
        try:
            with self._open_upstream(body) as resp:
                raw = resp.read().decode("utf-8", "replace")
            parsed = json.loads(raw)
            choices = parsed.get("choices") or []
            content = ""
            if choices:
                content = (choices[0].get("message") or {}).get("content") or ""
            if not content:
                self._send_json(502, {"error": "模型返回为空"})
                return
            self._send_json(200, {
                "ok": True,
                "content": content,
                "model": parsed.get("model") or body["model"],
            })
        except urllib.error.HTTPError as exc:
            sys.stderr.write("[llm] upstream HTTP %s\n" % exc.code)
            self._send_json(502, {"error": "upstream HTTP %s" % exc.code})
        except urllib.error.URLError as exc:
            sys.stderr.write("[llm] upstream unreachable: %s\n" % exc.reason)
            self._send_json(502, {"error": "upstream unreachable"})
        except Exception as exc:
            sys.stderr.write("[llm] upstream failed: %s\n" % exc)
            self._send_json(502, {"error": "upstream failed"})

    def _proxy_stream(self, body):
        try:
            resp = self._open_upstream(body)
        except urllib.error.HTTPError as exc:
            sys.stderr.write("[llm] upstream HTTP %s\n" % exc.code)
            self._send_json(502, {"error": "upstream HTTP %s" % exc.code})
            return
        except urllib.error.URLError as exc:
            sys.stderr.write("[llm] upstream unreachable: %s\n" % exc.reason)
            self._send_json(502, {"error": "upstream unreachable"})
            return
        except Exception as exc:
            sys.stderr.write("[llm] upstream failed: %s\n" % exc)
            self._send_json(502, {"error": "upstream failed"})
            return

        started = time.time()
        full = []
        model = body["model"]
        client_gone = False
        try:
            self._send_sse_headers()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in ctype:
                # 上游未按 SSE 返回（部分兼容接口会忽略 stream），一次性读取后按单个 delta 下发
                raw = resp.read().decode("utf-8", "replace")
                parsed = json.loads(raw)
                choices = parsed.get("choices") or []
                content = ""
                if choices:
                    content = (choices[0].get("message") or {}).get("content") or ""
                model = parsed.get("model") or model
                if not content:
                    self._sse_send({"error": "模型返回为空"})
                    return
                self._sse_send({"delta": content})
                self._sse_send({"done": True, "content": content, "model": model})
                return

            for raw_line in resp:
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if chunk.get("model"):
                    model = chunk["model"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content")
                if not piece and choices[0].get("message"):
                    piece = (choices[0].get("message") or {}).get("content")
                if piece:
                    full.append(piece)
                    self._sse_send({"delta": piece})

            content = "".join(full)
            if not content:
                self._sse_send({"error": "模型返回为空"})
                return
            self._sse_send({
                "done": True,
                "content": content,
                "model": model,
                "meta": {"elapsed_ms": int((time.time() - started) * 1000)},
            })
        except (BrokenPipeError, ConnectionResetError):
            # 客户端中断（如 barge-in abort）：直接断开，停止继续拉取上游
            client_gone = True
        except Exception as exc:
            sys.stderr.write("[llm] stream failed: %s\n" % exc)
            if not client_gone:
                try:
                    self._sse_send({"error": "upstream stream failed"})
                except Exception:
                    pass
        finally:
            try:
                resp.close()
            except Exception:
                pass


def make_server(host="127.0.0.1", port=None):
    if port is None:
        port = PORT
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


def main():
    host = "127.0.0.1"
    httpd = make_server(host, PORT)
    print("")
    print("  鲸灵 · 数字人 Demo 0.2")
    print("  ----------------------------------------")
    print("  本地地址 : http://%s:%d" % (host, PORT))
    print("  大模型   : %s" % (("%s @ %s" % (LLM_MODEL, LLM_BASE)) if LLM_KEY else "未配置（本地意图引擎）"))
    print("  API Key  : %s" % ("已配置" if LLM_KEY else "未配置 LLM_API_KEY"))
    print("  退出     : Ctrl+C")
    print("")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n再见。海一直在这里。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
