"""只读探测：虚拟机 PG / ES 是否就绪（不写任何数据）。

用法（在 impl 目录下）：
    uv run python -m scripts.check_services
可用环境变量 PG_DSN / ES_HOSTS 覆盖默认地址（与真链路同一套变量）。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import urllib.parse
import urllib.request

DEFAULT_HOST = "192.168.88.101"
DEFAULT_PG_PORT = 5432
DEFAULT_ES = f"http://{DEFAULT_HOST}:9200"


def _pg_target() -> tuple[str, int]:
    dsn = os.getenv("PG_DSN", "")
    if dsn:
        try:
            u = urllib.parse.urlparse(dsn)
            if u.hostname:
                return u.hostname, u.port or DEFAULT_PG_PORT
        except ValueError:
            pass
    return DEFAULT_HOST, DEFAULT_PG_PORT


def _es_base() -> str:
    hosts = os.getenv("ES_HOSTS", "")
    if hosts:
        return hosts.split(",")[0].strip().rstrip("/")
    return DEFAULT_ES


def main() -> int:
    ok = True
    host, port = _pg_target()
    s = socket.socket()
    s.settimeout(1.5)
    try:
        s.connect((host, port))
        print(f"PG  {host}:{port}  OPEN")
    except OSError:
        print(f"PG  {host}:{port}  CLOSED（虚拟机没起服务？）")
        ok = False
    finally:
        s.close()

    es = _es_base()
    try:
        with urllib.request.urlopen(es + "/_cluster/health", timeout=4) as r:
            h = json.loads(r.read().decode())
        print(f"ES  {es}  status={h.get('status')}  nodes={h.get('number_of_nodes')}")
        if h.get("status") not in ("green", "yellow"):
            ok = False
        with urllib.request.urlopen(es + "/_cat/indices?format=json", timeout=4) as r:
            idx = json.loads(r.read().decode())
        print("    索引:", ", ".join(f"{i['index']}({i['docs.count']})" for i in idx) or "（无）")
    except Exception as e:  # noqa: BLE001
        print(f"ES  {es}  CLOSED / 异常: {type(e).__name__}: {str(e)[:120]}")
        ok = False

    print("结论:", "就绪" if ok else "不可用（按手册 §3.1 起虚拟机服务）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
