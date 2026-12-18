"""步骤 7（手册 13.1⑦ / 第 8 章）：4 类 MCP tools 与网关。

【A】必须划清的边界：**MCP 只管工具暴露与调用**；身份映射、品类级行权限、
参数校验、调用留痕是我在**网关层自己加的**，不是协议自带（答成「MCP 自带权限审计」会被判穿）。

【A】网关四件事：① 身份映射（token 换内部身份**服务端注入**，绝不让模型传 user_id）
② 品类级行权限 ③ 参数与配额（schema 校验 + 业务规则）④ 审计留痕（一行结构化日志，
trace_id/session_id/user_id/tool/脱敏参数/返回码/耗时/是否重试/幂等键；写入前脱敏且覆盖 prompt/trace）。

【A】走网关 vs 直连判定固化，模型无权选择绕过：
  ES 检索 / 价格库 / 资质主数据 / 发询价 / 单据渲染 → 过网关；
  **归一化公式、模板字段拼接、条件边布尔判定 → 直连（图内普通函数）**。
【A】越权直接拒绝并记审计，**不降级放行**，不伪装成 404；错误结构 `code + message + retryable`，
不把异常抛给 LLM；永久错误和越权不重试，检索超时退避重试 2 次，仍失败转人工。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from . import config
from .db import args_hash

ROOT = Path(__file__).resolve().parent.parent
MASK_KEYS = {"user_id", "token", "user_token", "password", "prompt", "trace", "raw_query"}


def structured_error(code: str, message: str, retryable: bool = False) -> dict:
    """【A】统一错误结构，不把异常抛给 LLM。"""
    return {"code": code, "message": message, "retryable": bool(retryable)}


def mask_args(args: dict) -> dict:
    """【A】脱敏在写入前做且覆盖 prompt/trace。"""
    out = {}
    for k, v in (args or {}).items():
        out[k] = "***" if k in MASK_KEYS else v
    return out


class GatewayError(Exception):
    def __init__(self, err: dict):
        super().__init__(err["message"])
        self.err = err


class ToolGateway:
    def __init__(self, repo, cfg: dict | None = None, tools_spec: dict | None = None):
        self.repo = repo
        self.cfg = cfg or config.get_config()
        self.tools_spec = tools_spec or json.loads((ROOT / "mcp_tools.json").read_text(encoding="utf-8"))
        self.schemas = {t["name"]: t["inputSchema"] for t in self.tools_spec["tools"]}
        self.must_pass = set(self.cfg.get("gateway_must_pass", self.tools_spec["_gateway_rules"]["must_pass"]))
        self.direct_call = set(self.cfg.get("direct_call", []))
        self.handlers: dict[str, object] = {}

    def register(self, name: str, handler):
        if name not in self.schemas:
            raise ValueError(f"工具未在 mcp_tools.json 定义: {name}")
        self.handlers[name] = handler

    # ---------- ① 身份映射：服务端注入，绝不让模型传 user_id ----------
    @staticmethod
    def inject_identity(user_token: str | None) -> dict:
        """【C】token → 内部身份由服务侧配置的品类权限决定；身份不来自模型参数。"""
        # TODO【B】真实 token 校验/权限来源由后端服务确认；此处按服务侧配置注入
        roles = ["purchase_role"] if user_token else ["admin_role"]
        return {"user_id": "svc-injected", "roles": roles,
                "trace_id": uuid.uuid5(uuid.NAMESPACE_DNS, str(user_token or "anon")).hex[:16],
                "session_id": uuid.uuid4().hex[:16]}

    # ---------- ③ 参数校验（schema 失败让模型重填 ≤2 次，仍失败降级/转人工） ----------
    def validate(self, tool: str, args: dict) -> dict | None:
        schema = self.schemas.get(tool)
        if schema is None:
            return structured_error("UNKNOWN_TOOL", f"工具未定义: {tool}")
        if "user_id" in args:
            return structured_error("IDENTITY_FORBIDDEN", "身份服务端注入，模型不得传 user_id")
        for k in schema.get("required", []):
            if k not in args or args[k] in (None, ""):
                return structured_error("MISSING_PARAM", f"缺少必填参数 {k}", retryable=True)
        for k, v in args.items():
            prop = schema["properties"].get(k)
            if prop is None:
                return structured_error("UNKNOWN_PARAM", f"参数不在 inputSchema: {k}", retryable=True)
            t = prop["type"]
            ok = {"string": isinstance(v, str), "integer": isinstance(v, int) and not isinstance(v, bool),
                  "array": isinstance(v, list), "object": isinstance(v, dict)}.get(t, True)
            if not ok:
                return structured_error("BAD_PARAM_TYPE", f"参数 {k} 应为 {t}", retryable=True)
        return None

    # ---------- ② 品类级行权限：越权返 403 并记审计，不降级放行 ----------
    def check_row_permission(self, tool: str, args: dict, ctx: dict) -> dict | None:
        if tool not in self.must_pass:
            return None
        category = args.get("category") or args.get("category_path")
        perms = self.cfg.get("row_permissions", {})
        allowed = perms.get(category, perms.get("default", []))
        if not set(ctx.get("roles", [])) & set(allowed):
            self._audit(ctx, tool, args, return_code="403_FORBIDDEN", cost_ms=0)
            # 不伪装 404，伪装会掩盖越权尝试
            return structured_error("403_FORBIDDEN", f"品类级行权限越权拒绝: {category}")
        return None

    def _audit(self, ctx, tool, args, return_code, cost_ms, retried=False, idem_key=None):
        return self.repo.append_audit_log(
            trace_id=ctx.get("trace_id"), session_id=ctx.get("session_id"),
            user_id=ctx.get("user_id"), tool=tool, args_masked=mask_args(args),
            return_code=return_code, cost_ms=int(cost_ms), retried=retried, idem_key=idem_key)

    # ---------- 统一调用入口 ----------
    def call(self, tool: str, args: dict, user_token: str | None = None, ctx: dict | None = None) -> dict:
        """返回 {"ok": True, "data": ...} 或 {"ok": False, "error": {code,message,retryable}}。"""
        ctx = ctx or self.inject_identity(user_token)
        err = self.validate(tool, args)
        if err:
            self._audit(ctx, tool, args, return_code=err["code"], cost_ms=0)
            return {"ok": False, "error": err}
        err = self.check_row_permission(tool, args, ctx)
        if err:
            return {"ok": False, "error": err}
        handler = self.handlers.get(tool)
        if handler is None:
            return {"ok": False, "error": structured_error("NO_HANDLER", f"工具未注册: {tool}")}
        t0 = time.perf_counter()
        try:
            data = handler(args, ctx)
            code = "OK"
            out = {"ok": True, "data": data}
        except GatewayError as exc:
            code = exc.err["code"]
            out = {"ok": False, "error": exc.err}
        except Exception as exc:
            code = "TOOL_ERROR"
            out = {"ok": False, "error": structured_error("TOOL_ERROR", str(exc)[:300], retryable=True)}
        cost = (time.perf_counter() - t0) * 1000
        self._audit(ctx, tool, args, return_code=code, cost_ms=cost,
                    idem_key=args_hash(tool, mask_args(args)))
        return out


def must_pass_gateway(tool: str, cfg: dict | None = None) -> bool:
    """【A】骨架固化：哪些调用必须过网关不以模型意志转移。"""
    c = cfg or config.get_config()
    return tool in set(c.get("gateway_must_pass", []))


def is_direct_call(operation: str, cfg: dict | None = None) -> bool:
    """归一化公式 / 模板拼接 / 条件边判定 → 直连（无外部数据、无副作用，省一跳序列化）。"""
    c = cfg or config.get_config()
    return any(k in operation for k in c.get("direct_call", []))
