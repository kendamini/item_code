# API 契约

服务默认只监听 `127.0.0.1:8787`（可用环境变量 `PORT` 覆盖），静态资源按白名单提供，非白名单路径返回 403。

## 通用安全约束

- 所有 `/api/*` 请求必须携带同源 `Origin`：`http://127.0.0.1:<PORT>` 或 `http://localhost:<PORT>`；其他 Origin 或缺少 Origin 一律 `403 {"error":"forbidden origin"}`。
- `/api/chat*` 请求体为 JSON，最大 32 KB（超出返回 413）。
- `messages` 必须是 1–20 条的数组；每条 `role` 只能是 `system` / `user` / `assistant`，`content` 为字符串且不超过 2000 字。
- API Key 仅来自服务端环境变量 `LLM_API_KEY`（或 `OPENAI_API_KEY`），不会出现在任何响应或错误信息中。

## GET /api/health

响应 `200`：

```json
{ "ok": true, "llm": true, "model": "deepseek-chat", "stream": true }
```

未配置 Key 时 `llm` 为 `false`、`model` 为空字符串。不返回上游 `base` 地址。

## POST /api/chat（非流式）

请求体：

```json
{
  "messages": [
    { "role": "system", "content": "..." },
    { "role": "user", "content": "你好" }
  ],
  "temperature": 0.85,
  "max_tokens": 320
}
```

成功响应 `200`：

```json
{ "ok": true, "content": "...", "model": "deepseek-chat" }
```

错误码：

| 状态码 | 含义 |
| --- | --- |
| 400 | JSON 或 messages 参数不合法 |
| 403 | Origin 不被允许 |
| 404 | 未知接口 |
| 413 | 请求体超过 32 KB |
| 502 | 上游返回错误或为空 |
| 503 | 未配置 `LLM_API_KEY` |

## POST /api/chat/stream（SSE 流式）

请求体同上，`stream` 字段可省略；响应为 `text/event-stream`，每条事件形如 `data: {...}\n\n`：

```text
data: {"delta":"{\"intent\":\"greeting\","}

data: {"delta":"\"emotion\":\"happy\",\"reply\":\"你好呀\"}"}

data: {"done":true,"content":"{\"intent\":\"greeting\",\"emotion\":\"happy\",\"reply\":\"你好呀\"}","model":"deepseek-chat","meta":{"elapsed_ms":620}}
```

- 上游失败发生在开始推流之前：返回 JSON 错误（400/403/413/502/503）。
- 推流中途失败：发送 `data: {"error":"..."}` 后关闭。
- 客户端关闭连接（barge-in abort）：服务端在写失败后立即关闭上游连接，停止继续拉取。

## 静态资源白名单

仅允许：`/`、`/index.html`、`/styles.css`、`/js/app.js`、`/js/brain.js`、`/js/vrm-avatar.js`、`/preview.png`、`/preview-talk.png`、`/models/whale-girl.vrm`、`/vendor/*`（three、three-vrm、GLTFLoader、BufferGeometryUtils 及两份许可证）。其余路径（包括 `建模/`、`*.rar`、`server/`、`tests/`）均返回 403。
