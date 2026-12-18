"""配置加载（对应手册 12.3）。

【B｜补全待换】项一律允许为 None：代码读到 None 就走 TODO 占位 / 跳过，绝不自行编造数值。
【A】阈值写在配置里而不是硬编码在图里，方便业务调整（规则由队友/采购顾问定，本人只接住）。
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"


def _minimal_yaml(text: str) -> dict:
    """无 PyYAML 时的极简解析：仅覆盖 config.yaml 用到的语法
    （顶层/二级 key: 标量、null、内联数组；忽略注释与空行）。"""
    out: dict = {}
    current: dict | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indented = raw[: len(raw) - len(raw.lstrip())]
        depth = len(indented)
        key, _, val = line.strip().partition(":")
        key, val = key.strip(), val.strip()
        if depth == 0:
            current = None
            if val == "":
                out[key] = {}
                current = out[key]
                continue
            out[key] = _parse_scalar(val)
        elif current is not None:
            current[key] = _parse_scalar(val)
    return out


def _parse_scalar(v: str):
    if v == "" or v == "null" or v == "~":
        return None
    if v.startswith("[") or v.startswith("{"):
        try:
            return json.loads(v)
        except ValueError:
            return v
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v.strip('"').strip("'")


def _load_yaml(path: Path) -> dict:
    try:
        import yaml  # type: ignore
    except ImportError:
        return _minimal_yaml(path.read_text(encoding="utf-8"))
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


_ENV_MAP = {
    "PG_DSN": "pg_dsn",
    "ES_INDEX_ALIAS": "es_index_alias",
    "CAPITAL_RATE_R": "capital_rate_r",
    "EVAL_TESTSET_SIZE": "eval_testset_size",
    "EVAL_HOLDOUT_RATIO": "eval_holdout_ratio",
    "EVAL_AGREEMENT_KAPPA": "eval_agreement_kappa",
    "EVAL_BACKTEST_ORDERS": "eval_backtest_orders",
    "EVAL_FALSE_POSITIVE_RATE": "eval_false_positive_rate",
    "ONLINE_STAT_WINDOW": "online_stat_window",
}


@lru_cache(maxsize=1)
def get_config() -> dict:
    cfg = _load_yaml(CONFIG_PATH)
    if os.getenv("ES_HOSTS"):
        cfg["es_hosts"] = [h.strip() for h in os.environ["ES_HOSTS"].split(",") if h.strip()]
    for env_key, cfg_key in _ENV_MAP.items():
        raw = os.getenv(env_key)
        if raw is None or raw == "":
            continue
        try:
            cfg[cfg_key] = float(raw) if "." in raw else int(raw)
        except ValueError:
            cfg[cfg_key] = raw
    if os.getenv("QWEN_ADAPTER"):
        cfg.setdefault("llm", {})["adapter"] = os.environ["QWEN_ADAPTER"]
    if os.getenv("QWEN_BASE_URL"):
        cfg.setdefault("llm", {})["base_url"] = os.environ["QWEN_BASE_URL"]
    return cfg


def is_mock_mode() -> bool:
    return os.getenv("MOCK_MODE", "1") not in ("0", "false", "False")


def capital_rate() -> float | None:
    """【B】r 未确认时返回 None：调用方必须跳过真实折现口径或走算例自测常量，不猜值。"""
    r = get_config().get("capital_rate_r")
    return float(r) if r is not None else None
