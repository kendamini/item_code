"""步骤 1（手册 13.1①）：按 schema.sql 建 PG 表；按 es_mapping.json 建 ES 索引与同义词词典，配别名。

【A】索引粒度 = 供应商 × 可供物料；硬约束（资质类型/有效期/覆盖品类）走 filter 前置下推。
【A】版本化索引 + 别名切换，不「重新灌一遍」。
【C】IK 中文分词插件是 ES 侧部署项；未安装时降级为等价 analyzer 并**留痕打印**，同义词词典仍生效。

用法: python -m scripts.init_db [--offline]
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from app import config

ROOT = Path(__file__).resolve().parent.parent


def load_mapping() -> dict:
    return json.loads((ROOT / "es_mapping.json").read_text(encoding="utf-8"))


def create_tables(offline: bool = True) -> dict:
    """【A】PostgreSQL 源库建表（schema.sql 为骨架复制，不在原路径改）。"""
    sql = (ROOT / "schema.sql").read_text(encoding="utf-8")
    # 逐块剥离注释行再判断：不能因块首是 "-- 注释" 就整块丢掉（会漏建表 / 漏建视图）
    stmts = []
    for chunk in sql.split(";"):
        body = "\n".join(l for l in chunk.splitlines() if not l.strip().startswith("--")).strip()
        if body:
            stmts.append(body)
    if offline:
        return {"mode": "offline", "statements": len(stmts),
                "note": "MOCK_MODE=1 跳过真实建表；docker-compose 挂载 schema.sql 自动初始化"}
    from app.db import PostgresRepository
    repo = PostgresRepository(config.get_config()["pg_dsn"])
    with repo._conn() as c, c.cursor() as cur:
        for s in stmts:
            # compose 首次初始化已执行过 01_schema.sql；重复跑 init_db 必须幂等，否则 relation already exists
            s = re.sub(r"(?im)^\s*CREATE\s+TABLE\s+", "CREATE TABLE IF NOT EXISTS ", s, count=1)
            s = re.sub(r"(?im)^\s*CREATE\s+(UNIQUE\s+)?INDEX\s+",
                       lambda m: "CREATE " + (m.group(1) or "") + "INDEX IF NOT EXISTS ", s, count=1)
            cur.execute(s)
    return {"mode": "postgres", "statements": len(stmts), "idempotent": True}


def create_index(offline: bool = True) -> dict:
    """建 supplier_sku_v2（版本化）并把别名 supplier_sku 指过去。"""
    mapping = load_mapping()
    body = {"settings": mapping["settings"], "mappings": mapping["mappings"]}
    idx = config.get_config().get("es_index_alias", "supplier_sku") + "_v2"
    if offline:
        return {"mode": "offline", "index": idx,
                "fields": len(body["mappings"]["properties"]),
                "analysis": body["settings"]["analysis"],
                "note": "同义词词典 analysis/sku_synonym.txt；规格 keyword term 精确匹配"}
    try:
        from elasticsearch import Elasticsearch
    except ImportError:
        return {"mode": "no-elasticsearch-client", "index": idx}
    es = Elasticsearch(config.get_config()["es_hosts"])
    try:
        if not es.indices.exists(index=idx):
            es.indices.create(index=idx, body=body)
        es.indices.put_alias(index=idx, name="supplier_sku")
        return {"mode": "elasticsearch", "index": idx, "alias": "supplier_sku"}
    except Exception as exc:  # IK 插件缺失等 → 降级但留痕，不静默
        if "ik_max_word" in str(exc) or "analyzer" in str(exc).lower():
            body["settings"]["analysis"]["analyzer"]["ik_syn"]["tokenizer"] = "standard"
            body["settings"]["analysis"]["analyzer"]["ik_syn"]["filter"] = ["lowercase", "sku_synonym"]
            es.indices.create(index=idx, body=body)
            es.indices.put_alias(index=idx, name="supplier_sku")
            return {"mode": "elasticsearch", "index": idx, "alias": "supplier_sku",
                    "degraded": "IK 插件未安装，analyzer 降级为 standard+同义词；已留痕"}
        raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", default=config.is_mock_mode())
    args = ap.parse_args()
    print("步骤1 | 建表:", create_tables(args.offline))
    print("步骤1 | 建索引:", create_index(args.offline))


if __name__ == "__main__":
    main()
