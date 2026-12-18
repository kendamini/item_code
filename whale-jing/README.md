# 鲸灵 JING · DeepSeek 鲸鱼娘数字人

> 一个能听、能想、能回应的聊天数字人 Demo（0.2）。
> 人物设定：DeepSeek 的人形化鲸鱼娘「鲸灵」。
> **唯一模式**：VRM 1.0 3D 角色（three.js + three-vrm），通过本地服务加载。
> 交互链路：**声音 → 文字 → 意图 → 回应**。
> 主要代码：`web/`（前端）、`server/`（本地服务与 LLM 代理）、`tests/`（测试）。

![鲸灵预览](preview.png)

![对话中的鲸灵](preview-talk.png)

---

## 1. 快速开始

### 前置条件

- Python 3.8+（服务端与测试仅使用标准库，无需安装第三方依赖）
- Node.js 18+（仅运行前端单测时需要）
- Edge / Chrome（麦克风识别与 ES Module 支持最好）

### 放置模型（仅本地，不入库）

受限授权模型 `whale-girl.vrm` **不随仓库分发**。请把模型放到：

```text
models/whale-girl.vrm
```

详见 [models/README.md](models/README.md)。没有模型时页面会给出放置指引，不会显示其他占位角色。

### 启动本地服务

Windows 可双击 `启动鲸灵.bat`，或在本目录执行：

```bash
python server/app.py
```

然后打开：

```text
http://127.0.0.1:8787
```

`127.0.0.1` / `localhost` 是安全上下文，浏览器才会允许麦克风。
页面加载 `models/whale-girl.vrm`（约 27 MB），进度条显示已加载 MB，失败会自动重试一次；加载完成前只有进度卡片。

> 不要直接双击 `web/index.html`：`file://` 下不能加载 ES module 与模型，也无法访问 `/api/*`。

---

## 2. 接入大模型（可选）

不接大模型时，她用内置的**本地意图引擎**聊天：21 类意图、情绪、名字记忆、角色化回复。
接上大模型后，意图识别和回复都走模型，并支持 **SSE 流式输出**（边生成边显示文本）。

PowerShell：

```powershell
$env:LLM_API_KEY="sk-..."
$env:LLM_BASE_URL="https://api.deepseek.com/v1"
$env:LLM_MODEL="deepseek-chat"
python server/app.py
```

打开页面 → 右上角「舞台控制」→「测试连接」→ 打开「用大模型增强对话」。

Qwen / DashScope 兼容模式示例：

```powershell
$env:LLM_API_KEY="sk-..."
$env:LLM_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1"
$env:LLM_MODEL="qwen-plus"
python server/app.py
```

任何 OpenAI 兼容的 `/chat/completions` 接口都可以。API Key 只放在**服务端环境变量**里，前端拿不到，也不写进任何文件或日志。

本地代理的对话链路：`POST /api/chat/stream`（SSE 流式）。若在面板里把接口改成外部地址，则退化为非流式 JSON 调用。

> `server/app.py` 是演示级代理：已做 Origin 校验、静态白名单与参数限制，但没有鉴权、限流、审计，不要暴露到公网。

---

## 3. 她会做什么

### 声音 → 文字

- 点麦克风说话，浏览器 Web Speech API 做实时转写。
- 左侧「听见 / 理解 / 回应」依次亮起，能看见链路在跑。
- 说完自动发送；识别失败会给出原因，不会静默卡住。
- 语音识别通常由浏览器厂商服务提供，**可能联网**。

### 文字 → 意图

- 本地意图引擎覆盖 21 类意图：打招呼、问身份、聊 DeepSeek、问能力、情绪低落、心情不错、被夸、求夸夸、笑话、故事、音乐、天气、时间、吃的、困了、道谢、告别、心动、自我介绍、提问、闲聊。
- 显示「意图 · 情绪低落 84%」这样的结果，记住你告诉她的名字。
- 接大模型时，模型返回 `intent / emotion / reply` 三段 JSON；解析失败会自动降级到本地意图引擎并提示。

### 意图 → 回应

- 大模型模式下按 chunk 增量显示回复，结束后进入 TTS 与口型。
- 回复逐字上屏，口型优先跟随 TTS 的 `onboundary` 边界（无 TTS 时用文本时序估算兜底）。
- 情绪覆盖 7 种：平静、开心、害羞、思考、惊讶、困倦、温柔。
- 点击气泡 / 聚焦气泡按回车或空格可**打断**：停止 TTS、取消在途 LLM 请求（`AbortController`）、字幕立即收敛。
- 气泡下方保留最近 8 条对话记录，可滚动回看。
- 支持语音合成（TTS），没有可用语音时仍会显示文字和口型。

### 她本身（VRM 3D 唯一角色）

- **VRM 1.0 3D 角色**：带人形骨骼、表情与 SpringBone 物理（头发/裙摆）。
- **互动**：点击头部 → 摸头（害羞 + 爱心）；点身体 → 惊讶；「舞台控制」可切情绪、眨眼、看镜头、冒泡、调语速/口型。
- **性能**：待机自动降到约 30fps，页面隐藏时暂停渲染，移动端像素比上限 1.5；加载失败会释放 WebGL 资源。
- **可访问性**：舞台控制面板支持焦点管理（打开聚焦标题、Esc 关闭归还焦点），主要控件支持键盘操作。

### 对话上下文口径

- 送入大模型的历史统一为**最近 3 轮**（用户 + 助手共 6 条），单条最多 500 字。
- 摸头/戳身体等互动台词不写入对话历史，避免污染大模型上下文。

---

## 4. 目录结构

```text
数字人/
├─ web/                        前端（零构建，原生 ES Module）
│  ├─ index.html               主页面（VRM 画布、气泡、舞台控制）
│  ├─ styles.css               深海舞台 / 玻璃 HUD / 响应式
│  └─ js/
│     ├─ app.js                UI 状态 / ASR / 流式 LLM / 交互 / 指标
│     ├─ brain.js              本地意图识别 + 人设 + 回复库 + JSON 解析
│     └─ vrm-avatar.js         VRM 1.0 驱动（three.js 只在这里引用）
├─ server/
│  └─ app.py                   静态白名单服务 + /api/chat、/api/chat/stream
├─ tests/
│  ├─ brain.test.mjs           brain.js 单测（node --test）
│  └─ test_server.py           server 接口与安全测试（unittest）
├─ models/
│  ├─ README.md                模型本地放置说明
│  └─ whale-girl.vrm           受限模型（本地自有，.gitignore 排除）
├─ vendor/                     three.js r170 + three-vrm + GLTFLoader（含许可证）
├─ docs/API.md                 API 契约与错误码
├─ .github/workflows/ci.yml    单测 + 仓库体积/受限文件检查
├─ preview.png / preview-talk.png
├─ LICENSE / CREDITS.md / THIRD_PARTY_NOTICES.md
├─ requirements.txt
├─ 启动鲸灵.bat                 Windows 一键启动（调用 server\app.py）
├─ 产出清单.md
└─ README.md
```

> `建模/` 与 `鲸鱼娘模型文件，含工作台.rar` 是本地原始素材，保留在磁盘但不进入 Git（见 `.gitignore`）。

数据流：

```text
麦克风 / 键盘
      │
      ▼
Web Speech ASR ──► 文字 ──► 意图识别（本地规则 / 大模型 SSE 流式）
                                  │
                                  ▼
                         人设 + 最近 3 轮记忆 + 情绪
                                  │
                    ┌─────────────┴─────────────┐
                    ▼                           ▼
              Web Speech TTS              文字逐字上屏 + 对话记录
                    │                           │
                    └────────► 口型 / 表情（onboundary 优先） ◄──┘
```

---

## 5. 测试与验证

```bash
python -m unittest discover -s tests -p "test_*.py" -v
node --test tests/brain.test.mjs
```

服务端测试覆盖：健康检查不泄露上游地址、静态白名单 403、跨源 Origin 403、无 Key 503、体积/条数/单条长度校验、上游错误不泄露 Key。

可观测性：`window.WhaleJing.metrics.events` 记录 `asr_final / llm_first_chunk / intent_done / tts_start / tts_end / turn_done`，同时输出到浏览器控制台 `[metrics]`。

---

## 6. 安全与隐私

- 服务只绑定 `127.0.0.1`，静态资源按白名单返回，其余路径 403。
- 不支持 CORS 通配符；`/api/*` 只接受同源 `Origin`。
- 代理请求限制：body ≤ 32 KB、`messages` ≤ 20 条、单条 ≤ 2000 字。
- 应用自身不上传对话内容；**浏览器语音识别与语音合成可能联网**，取决于浏览器/系统实现。
- 只有你主动开启大模型并配置接口时，对话文本才会发给你配置的服务商。
- `server/app.py` 不落盘、不记录对话内容，只做转发；错误信息不包含 API Key 或上游完整地址。

---

## 7. 怎么改成你自己的

### 换回复逻辑

编辑 `web/js/brain.js` 的 `compose()`，或把 `window.WhaleBrain.compose` 替换成自己的函数。
`app.js` 只依赖返回结构：

```js
{ text, emotion, intent, label, confidence }
```

`emotion` 可用：`neutral / happy / shy / thinking / surprised / sleepy / gentle`。

### 接真实 ASR

把 `web/js/app.js` 里的 `initRecognition()` 换成你自己的流式 ASR。
只要把中间结果更新到 `showUserLine()`、最终结果调用 `send(text, {voice:true})` 即可。

### 接流式 LLM

服务端已实现 `/api/chat/stream`（SSE）；前端 `callLLMStream()` 按事件累积文本并用 `brain.extractPartialReply()` 增量显示。
如果换用其他流式协议，只需替换 `callLLMStream()` 的解析部分。

### 换成 Live2D / 其他 VRM

`web/js/vrm-avatar.js` 的 `VRMAvatar` 暴露了这些能力：

```js
avatar.setMood(mood, duration)
avatar.speak(text, { emotion, rate, onReveal })
avatar.pat()
avatar.blinkNow()
avatar.lookCenter()
avatar.setParticles(bool)   // 保留接口；当前无独立粒子层
avatar.dispose()
```

保留这层 API，把内部实现替换成 Live2D 或另一个 VRM 即可，`app.js` 不用动。

---

## 8. 已知边界（诚实说明）

- **模型授权有硬限制**：元数据为 `onlyAuthor / 禁止再分发 / 禁止修改 / 个人非商用`，不要公开部署、转发或提交 VRM 文件。详见 [CREDITS.md](CREDITS.md)。
- **口型优先按 TTS `onboundary` 边界驱动**，无 TTS 时用文本时序估算兜底；仍不是音素级 viseme 对齐。
- **语音链路仍依赖浏览器 Web Speech API**：无 VAD / AEC / 流式 ASR 模型，TTS 为整段送入浏览器合成。
- **barge-in 为应用层打断**：停止 TTS + 取消前端在途请求 + 服务端在写失败时关闭上游连接；浏览器 TTS 本身无法逐字中断。
- **本地意图引擎是规则式的**，只覆盖常见聊天意图；开放式问题建议接大模型。
- **LLM 代理是演示级**：无鉴权、无限流，不要直接暴露到公网。
- **分词/向量知识库、会话持久化、WebSocket 音频流**尚未实现，属于后续演进方向。

---

## 9. 排障

| 现象 | 处理 |
| --- | --- |
| 麦克风按钮提示不支持 | 用 Edge / Chrome；用 `http://127.0.0.1:8787` 打开，不要用 `file://` |
| VRM 加载失败 / 404 | 确认 `models/whale-girl.vrm` 已放置，参考 `models/README.md` |
| 加载进度长时间不动 | 模型约 27 MB，检查磁盘与网络；页面会自动重试一次并显示超时错误 |
| 没有声音 | 先点一下页面（浏览器要求用户手势）；检查右上角语音按钮和系统音量 |
| 大模型 503 | 没配 `LLM_API_KEY`；设置后重启 `python server/app.py` |
| 大模型连不上 | 检查 `LLM_BASE_URL` 是否以 `/v1` 结尾；确认网络能访问该接口 |
| 跨源 403 | 请从 `http://127.0.0.1:8787` 页面访问；服务端只允许同源 Origin |
| 端口被占用 | `set PORT=8788` 后 `python server/app.py` |
| 页面样式丢失 | 用完整目录启动 `python server/app.py`；不要只拷 `web/index.html` |

---

## 10. 许可证与署名

- 本项目代码：MIT，见 [LICENSE](LICENSE)
- 第三方组件与模型授权说明：见 [CREDITS.md](CREDITS.md)、[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

---

*鲸灵 0.2 · Web Speech / 可选 LLM 流式代理*
*海一直在这里。*
