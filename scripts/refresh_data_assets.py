#!/usr/bin/env python3
"""refresh_data_assets.py — 图/向量数据资产一键刷新（NFR-X-02，nfr-graph-vector-rag.md）

统一管理两类数据资产的手工刷新（此前依赖零散步骤）：
  1. 图快照：REFRESH MATERIALIZED VIEW mv_graph_edge（+ 健康指标落 sys_config，NFR-G-01/06）
  2. 向量索引：重算全部 published 条目的 kb_embedding（切块/embedding 变更后同步，NFR-V-03 维持）
  3. 校验：RAG-EVAL 检索质量 + sys_config 键存在性（阈值/指标健康）

用法：
  .venv/Scripts/python scripts/refresh_data_assets.py --graph        # 刷新图快照
  .venv/Scripts/python scripts/refresh_data_assets.py --kb-reindex  # 重算向量索引
  .venv/Scripts/python scripts/refresh_data_assets.py --verify      # 校验（RAG-EVAL + 键存在）
  .venv/Scripts/python scripts/refresh_data_assets.py --all         # 全部（缺省）
  .venv/Scripts/python scripts/refresh_data_assets.py --dry-run     # 只预览不执行
  .venv/Scripts/python scripts/refresh_data_assets.py --embed semantic  # 重索引用语义 embedding

依赖 DB（PG_DSN 环境变量，同 start_all 契约）；RAG-EVAL 部分纯函数无 DB。
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys


def _psql(sql, dsn):
    """经 psql 执行（对齐 start_all 契约）"""
    return subprocess.run(["psql", dsn, "-v", "ON_ERROR_STOP=1", "-q", "-c", sql],
                          capture_output=True, text=True, timeout=300)


def _dsn():
    return os.getenv("PG_DSN", "postgresql://postgres:tradeguard_dev@localhost:5433/tradeguard")


def refresh_graph(dsn, dry):
    """NFR-G-01/06：刷新图快照 + 健康指标落 sys_config"""
    print("[assets] 刷新图快照 mv_graph_edge（NFR-G-01）...")
    if dry:
        print("  [dry-run] REFRESH MATERIALIZED VIEW mv_graph_edge（+ 指标写入 graph.*）")
        return
    r = _psql("REFRESH MATERIALIZED VIEW mv_graph_edge", dsn)
    if r.returncode != 0:
        print("  [assets] 图快照刷新失败：" + (r.stderr.strip()[:200] or r.stdout.strip()[:200]))
        return
    m = _psql(
        "SELECT set_config('tg.actor','system:refresh-assets',false); "
        + "INSERT INTO sys_config (key,value,version,source,updated_at) VALUES ('graph.snapshot_ts',to_char(now(),'YYYY-MM-DD HH24:MI:SS'),0,'script',now()) "
        + "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, version=sys_config.version+1, updated_at=now(); "
        + "INSERT INTO sys_config (key,value,version,source,updated_at) SELECT 'graph.edge_count',count(*)::varchar,0,'script',now() FROM mv_graph_edge "
        + "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, version=sys_config.version+1, updated_at=now();", dsn)
    print("  [assets] 图快照 + 健康指标完成（exit " + str(m.returncode) + "）")


async def reindex_kb(dsn, embedder_name, dry):
    """NFR-V-03 维持：重算全部 published 条目向量（切块/embedding 变更后同步）"""
    print("[assets] 重算向量索引（embedding=" + embedder_name + "）...")
    if dry:
        print("  [dry-run] 逐 published 条目重切块+重向量化（doc_id 不变、引用计数不重置）")
        return
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services", "web-api"))
    import asyncpg
    from app.skills.knowledge import chunk_text, _vec_literal
    if embedder_name == "semantic":
        from app.core.llm_adapters import DashScopeEmbeddingProvider
        embedder = DashScopeEmbeddingProvider()
    else:
        from app.core.llm_adapters import HashEmbeddingProvider
        embedder = HashEmbeddingProvider()
    conn = await asyncpg.connect(dsn)
    try:
        docs = await conn.fetch("SELECT doc_id, content FROM kb_document WHERE status='published'")
        for doc in docs:
            await conn.execute("DELETE FROM kb_embedding WHERE doc_id=$1", doc["doc_id"])
            chunks = chunk_text(doc["content"])
            for i, c in enumerate(chunks):
                await conn.execute(
                    "INSERT INTO kb_embedding (doc_id, chunk_id, embedding, text) VALUES ($1,$2,$3::vector,$4)"
                    " ON CONFLICT (doc_id, chunk_id) DO UPDATE SET embedding=EXCLUDED.embedding, text=EXCLUDED.text",
                    doc["doc_id"], i, _vec_literal(await embedder.embed(c)), c)
            print("  [assets] 重索引 " + doc["doc_id"] + "（" + str(len(chunks)) + " chunk）")
        print("[assets] 向量重索引完成（" + str(len(docs)) + " 条目）")
    finally:
        await conn.close()


def verify(dsn, dry):
    """NFR-V-01/04：RAG-EVAL 检索质量 + sys_config 键存在性"""
    print("[assets] 校验数据资产健康...")
    code = 0
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "rag_eval.py"), "--json"],
                       capture_output=True, text=True, timeout=120)
    if r.returncode == 0:
        d = json.loads(r.stdout)
        print("  [assets] RAG-EVAL: recall@5=" + str(d["recall@k"]) + " mrr=" + str(d["mrr"]) + "（阈值 " + str(d["sim_min"]) + "）")
        if d["recall@k"] < 0.8:
            print("  [assets] ⚠️ Recall@5 < 0.8（回归？）")
            code = 1
    else:
        print("  [assets] RAG-EVAL 执行失败：" + (r.stderr.strip()[:150] or "无输出"))
        code = 1
    if not dry:
        try:
            r2 = _psql("SELECT key FROM sys_config WHERE key LIKE 'graph.%'", dsn)
            if r2.returncode == 0:
                keys = [ln.strip() for ln in r2.stdout.splitlines() if ln.strip() and not ln.startswith("key")]
                print("  [assets] sys_config 图键: " + str(keys or "（无，图未刷新过）"))
        except Exception:
            print("  [assets] （DB 不可用，跳过 sys_config 键校验）")
    return code


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", action="store_true", help="刷新图快照（NFR-G-01/06）")
    ap.add_argument("--kb-reindex", action="store_true", help="重算向量索引（NFR-V-03）")
    ap.add_argument("--verify", action="store_true", help="校验数据资产健康")
    ap.add_argument("--all", action="store_true", help="全部（缺省）")
    ap.add_argument("--dry-run", action="store_true", help="只预览不执行")
    ap.add_argument("--embed", default="hash", choices=["hash", "semantic"], help="重索引 embedding")
    a = ap.parse_args()
    dsn = _dsn()
    do_all = a.all or not (a.graph or a.kb_reindex or a.verify)
    code = 0
    if a.graph or do_all:
        refresh_graph(dsn, a.dry_run)
    if a.kb_reindex or do_all:
        asyncio.run(reindex_kb(dsn, a.embed, a.dry_run))
    if a.verify or do_all:
        code = verify(dsn, a.dry_run)
    if a.dry_run:
        print("[assets] dry-run 预览完成（未执行）")
    else:
        print("[assets] 完成（exit " + str(code) + "）")
    return code


if __name__ == "__main__":
    sys.exit(main())
