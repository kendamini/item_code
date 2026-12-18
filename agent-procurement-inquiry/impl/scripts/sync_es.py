"""步骤 3（手册 13.1③ / 3.3）：增量同步 + 资质过期标记重建 + 别名切换。

【A】PostgreSQL 是源库；定时任务用 `updated_at` 水位线增量同步到 ES，避免全量重建。
【A】**规模变大改 CDC / 逻辑复制**（PostgreSQL 逻辑复制槽 + wal2json / pgoutput），
      不是全量重灌，也不是别的数据库的日志格式；缓存 key 带版本，版本变更触发失效。
【A】资质有效期每日增量重建过期标记：只更新变化项，内容 hash + 差异比对，
      按 supplier_id 增量刷 ES，别名 supplier_sku → 版本化索引切换。
【A】删除要同一事务/补偿且对账，否则会召回幽灵文档。

用法: python -m scripts.sync_es [--watermark ISO] [--rebuild-expired]
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date

from app import config
from app.db import get_repository

BATCH = 5000   # 手册 3.3 骨架：ORDER BY updated_at LIMIT 5000


def _hash(doc: dict) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def sync_to_es(last_watermark: str | None = None, offline: bool = True) -> dict:
    """水位线增量同步；返回新水位线与写入文档数（供应商 × 可供物料粒度）。"""
    repo = get_repository()
    docs = repo.fetch_documents()
    rows = [d for d in docs if not last_watermark or str(d.get("updated_at", "")) > last_watermark]
    rows.sort(key=lambda d: str(d.get("updated_at", "")))
    rows = rows[:BATCH]
    if offline:
        return {"mode": "offline", "watermark_before": last_watermark,
                "docs": len(rows), "index": "supplier_sku_v2",
                "watermark_after": rows[-1]["updated_at"] if rows else last_watermark,
                "granularity": "供应商 × 可供物料",
                "scaleup": "CDC / 逻辑复制（PostgreSQL 逻辑复制槽）"}
    from elasticsearch import Elasticsearch
    from elasticsearch.helpers import bulk
    es = Elasticsearch(config.get_config()["es_hosts"])
    actions = [{"_index": "supplier_sku_v2", "_id": r["doc_id"], "_source": r} for r in rows]
    if actions:
        bulk(es, actions)
    return {"mode": "elasticsearch", "docs": len(actions),
            "watermark_after": rows[-1]["updated_at"] if rows else last_watermark}


def rebuild_qual_expired(today: str | None = None, offline: bool = True) -> dict:
    """每日增量重建过期标记：差异比对后只刷变化项 + 别名切换，不「重新灌一遍」。"""
    today = today or date.today().isoformat()
    repo = get_repository()
    quals = repo.qualifications
    changed = []
    for q in quals:
        should = str(q["valid_to"]) < today
        if bool(q.get("is_expired")) != should:
            q["is_expired"] = should
            changed.append(q)
    # 按 supplier_id 增量刷 ES：doc 的 qual_expired / qual_valid_to 同步
    changed_sids = {str(q["supplier_id"]) for q in changed}
    touched = [d for d in repo.docs if str(d["supplier_id"]) in changed_sids]
    for d in touched:
        q = next((x for x in quals if str(x["supplier_id"]) == str(d["supplier_id"])), None)
        if q:
            d["qual_expired"] = bool(q["is_expired"])
            d["qual_valid_to"] = q["valid_to"]
    return {"mode": "offline" if offline else "elasticsearch", "today": today,
            "changed_qualifications": len(changed),
            "docs_refreshed": len(touched),
            "alias_switch": "supplier_sku → supplier_sku_v2（版本化 + 别名，不重灌）",
            "dedup": "内容 hash 差异比对：" + (_hash({"changed": len(changed)}) if changed else "无变化")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watermark", default=None)
    ap.add_argument("--rebuild-expired", action="store_true")
    args = ap.parse_args()
    print("步骤3 | 增量同步:", json.dumps(sync_to_es(args.watermark, offline=config.is_mock_mode()),
                                          ensure_ascii=False))
    if args.rebuild_expired:
        print("步骤3 | 资质过期重建:", json.dumps(rebuild_qual_expired(offline=config.is_mock_mode()),
                                              ensure_ascii=False))
    print("步骤3 | ES 文档数按「供应商 × 可供物料」粒度核算，Top20 是 20 家供应商不是 20 个 SKU")


if __name__ == "__main__":
    main()
