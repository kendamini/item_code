"""步骤 11（手册 13.1⑪ / 12.2）：FastAPI 接单与异步。

【A】3 分钟的流程不适合同步请求；生产化做法是「FastAPI 接单立即返回 taskId，
后台 LangGraph 跑，前端轮询或 WebSocket 推进度」。taskId 幂等 + 短期去重防止
采购员手快点两下起两个 task；节点之间串行（有数据依赖），并发只在单个工具内部。
【A】身份是服务端注入，不是模型传 user_id（body 里的 user_token 由服务侧换内部身份）。
【A】接口约定「先定 MCP 工具契约再动手」，我出工具名、参数 schema、返回结构，后端按此实现服务。

接口契约：
  POST /api/inquiry                 body {raw_query, user_token} → {task_id, thread_id} 立即返回
  GET  /api/inquiry/{task_id}       → {status, stage, interrupt_payload}
  POST /api/inquiry/{task_id}/resume body {decision, reason} → Command(resume=...)
  WS   /api/inquiry/{task_id}/ws    进度推送
"""
# 注意：本模块刻意不使用 `from __future__ import annotations`。
# create_app() 内部才局部 import fastapi，若注解被延后为字符串，FastAPI 的
# get_typed_signature 无法解析局部名 BackgroundTasks，会把它当 query 必填参数，
# 导致 POST /api/inquiry 直接 422。注解需为真实对象。

import hashlib
import json
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from .db import get_repository
from . import recovery


def _command(resume):
    # Command 必须与当前 app 的实现配套：MOCK_MODE=1 走离线图，装了 langgraph 也不能混用，
    # 否则 offline_graph.invoke 的 isinstance 判定失效，interrupt 会被反复挂起。
    from .config import is_mock_mode
    if is_mock_mode():
        from .offline_graph import Command
        return Command(resume=resume)
    from langgraph.types import Command  # 真 LangGraph
    return Command(resume=resume)


class TaskManager:
    """离线/在线通用的接单与后台跑图管理（副作用对象与 State 分离，checkpointer 管恢复）。"""

    def __init__(self, app=None):
        self._app = app
        self.repo = get_repository()
        self.tasks: dict[str, dict] = {}
        self._lock = threading.Lock()

    @property
    def app(self):
        if self._app is None:
            import state_and_graph
            self._app = state_and_graph.build_app()
        return self._app

    def _initial_state(self, raw_query: str, thread_id: str) -> dict:
        return {"raw_query": raw_query, "fields": {}, "candidates": [], "quotes": [],
                "anomaly_flags": [], "retry_count": 0, "stage": "accepted",
                "thread_id": thread_id, "recall_count": 0, "missing_fields": []}

    def submit(self, raw_query: str, user_token: str | None = None) -> dict:
        """【A】taskId 幂等接单立即返回，短期去重防手快点两下。"""
        # 业务语义哈希（不是模型生成、不是随机 UUID、不是调用次数）
        digest = hashlib.sha256(f"{raw_query}|{user_token or ''}".encode("utf-8")).hexdigest()[:20]
        task_id = f"task-{digest}"
        with self._lock:
            prev = self.repo.get_idempotency(task_id)
            if prev and prev.get("status") in ("processing", "success"):
                t = self.tasks.get(task_id)
                return {"task_id": task_id, "thread_id": (t or {}).get("thread_id", ""),
                        "duplicate": True, "status": "accepted"}
            thread_id = f"thr-{uuid.uuid5(uuid.NAMESPACE_DNS, task_id).hex[:16]}"
            self.repo.set_idempotency(task_id, "processing")
            self.tasks[task_id] = {"task_id": task_id, "thread_id": thread_id,
                                   "raw_query": raw_query, "user_token": user_token,
                                   "status": "accepted", "stage": "accepted",
                                   "interrupt_payload": None, "result": None, "state": None}
        return {"task_id": task_id, "thread_id": thread_id, "duplicate": False, "status": "accepted"}

    def run(self, task_id: str) -> dict:
        """后台跑图（由 API 层放 background task / 线程）；节点之间串行。"""
        t = self.tasks.get(task_id)
        if not t:
            return {"error": "unknown task_id"}
        config = {"configurable": {"thread_id": t["thread_id"]}}
        # thread_id 已存在 checkpoint 时，离线/真图都会从下个 super-step 继续，不重跑已完成节点
        r = self.app.invoke(self._initial_state(t["raw_query"], t["thread_id"]), config)
        return self._absorb(task_id, r)

    def restart(self, task_id: str) -> dict:
        """【A】杀进程后按同一 thread_id 重载 checkpoint 续跑，不重跑已完成节点、不重复发询价。"""
        t = self.tasks.get(task_id)
        if not t:
            return {"error": "unknown task_id"}
        ext = recovery.validate_external_world(self.repo, t["thread_id"], t.get("inquiry_id"))
        config = {"configurable": {"thread_id": t["thread_id"]}}
        r = self.app.invoke(self._initial_state(t["raw_query"], t["thread_id"]), config)
        out = self._absorb(task_id, r)
        out["external_world_check"] = ext
        return out

    def resume(self, task_id: str, decision: str = "approve", reason: str = "") -> dict:
        """【A】/resume 人工决定入口：Command(resume=...) 从 interrupt 挂起点继续。"""
        t = self.tasks.get(task_id)
        if not t:
            return {"error": "unknown task_id"}
        config = {"configurable": {"thread_id": t["thread_id"]}}
        r = self.app.invoke(_command({"decision": decision, "reason": reason}), config)
        return self._absorb(task_id, r)

    def _absorb(self, task_id: str, r: dict) -> dict:
        t = self.tasks[task_id]
        if r.get("__interrupt__"):
            t.update({"status": "waiting_human", "interrupt_payload": r.get("payload"),
                      "stage": r.get("state", {}).get("stage"), "state": r.get("state")})
        else:
            st = r.get("state", {})
            t.update({"status": "done", "stage": st.get("stage"), "state": st,
                      "result": {k: v for k, v in st.items() if k not in ("candidates", "quotes")},
                      "interrupt_payload": None, "inquiry_id": st.get("inquiry_id")})
            self.repo.set_idempotency(task_id, "success", result_ref=f"state:{t['thread_id']}")
        return self.status(task_id)

    def status(self, task_id: str) -> dict:
        t = self.tasks.get(task_id)
        if not t:
            return {"status": "unknown"}
        return {"status": t["status"], "stage": t["stage"],
                "interrupt_payload": t["interrupt_payload"], "task_id": task_id,
                "thread_id": t["thread_id"]}


def create_app():
    """构造 FastAPI 应用（import 延迟到此处，便于无 fastapi 时跑离线验收）。"""
    from fastapi import FastAPI, BackgroundTasks, HTTPException, WebSocket, WebSocketDisconnect

    api = FastAPI(title="智能采购询价 Agent 系统（复刻）", version="1.0")
    mgr = TaskManager()

    @api.post("/api/inquiry")
    def submit(body: dict, background_tasks: BackgroundTasks):
        raw = body.get("raw_query")
        if not raw:
            raise HTTPException(status_code=422, detail="raw_query 必填")
        out = mgr.submit(raw, body.get("user_token"))
        # 【A】接单立即返回，后台跑图；节点之间串行，并发只在单个工具内部
        if not out["duplicate"]:
            background_tasks.add_task(mgr.run, out["task_id"])
        return out

    @api.get("/api/inquiry/{task_id}")
    def get_status(task_id: str):
        return mgr.status(task_id)

    @api.post("/api/inquiry/{task_id}/resume")
    def resume(task_id: str, body: dict):
        return mgr.resume(task_id, body.get("decision", "approve"), body.get("reason", ""))

    @api.post("/api/inquiry/{task_id}/restart")
    def restart(task_id: str):
        return mgr.restart(task_id)

    @api.websocket("/api/inquiry/{task_id}/ws")
    async def ws_progress(websocket: WebSocket, task_id: str):
        await websocket.accept()
        try:
            while True:
                s = mgr.status(task_id)
                await websocket.send_json(s)
                if s["status"] in ("done", "waiting_human", "unknown"):
                    break
                import asyncio
                await asyncio.sleep(0.5)
        except WebSocketDisconnect:
            return

    @api.get("/health")
    def health():
        return {"ok": True, "mode": "mock" if __import__("os").getenv("MOCK_MODE", "1") != "0" else "postgres"}

    return api
