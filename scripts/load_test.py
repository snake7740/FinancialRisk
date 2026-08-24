#!/usr/bin/env python3
"""load_test.py —— 图/向量规模压测（NFR-G-07 / NFR-V-06 / NFR-X-03，nfr-graph-vector-rag.md）

合成大规模数据，验证两项性能验收线（诚实基准，不依赖 DB 全量灌入）：
  1. 图 3 跳 BFS ≤1s（对齐 fn_fraud_ring/mv_graph_edge 语义，NFR-G-07/X-03）
  2. 向量余弦检索 p99 ≤200ms（对齐 search_kb 计算成本，NFR-V-06）

用法：
  .venv/Scripts/python scripts/load_test.py               # 默认规模（10 万节点 / 10 万向量）
  .venv/Scripts/python scripts/load_test.py --nodes 500000 --vecs 500000
  .venv/Scripts/python scripts/load_test.py --json        # JSON 输出（CI/报告用）
"""
import argparse
import json
import random
import sys
import time

# GBK 控制台下中文/emoji 输出不乱码
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def gen_graph(nodes: int, edges_per_node: int = 6):
    """合成无向图（对齐 mv_graph_edge 邻接语义）：10 万节点 × 每节点 6 条边 ≈ 60 万边"""
    random.seed(20260824)
    adj: dict[int, set[int]] = {i: set() for i in range(nodes)}
    for i in range(nodes):
        for _ in range(edges_per_node):
            j = random.randrange(nodes)
            if j != i:
                adj[i].add(j)
                adj[j].add(i)
    return adj


def bfs_3hop(adj: dict[int, set[int]], start: int) -> int:
    """3 跳 BFS（对齐 fn_fraud_ring 的 WITH RECURSIVE 语义）——返回可达节点数"""
    seen = {start}
    frontier = {start}
    for _ in range(3):
        nxt: set[int] = set()
        for node in frontier:
            nxt.update(adj.get(node, ()))
        frontier = nxt - seen
        seen |= frontier
        if not frontier:
            break
    return len(seen)


def gen_vectors(n: int, dim: int = 256):
    """合成归一化向量（对齐 1024 维哈希 embedding 的计算成本量级）"""
    random.seed(7)
    vecs = []
    for _ in range(n):
        v = [random.uniform(-1, 1) for _ in range(dim)]
        norm = sum(x * x for x in v) ** 0.5 or 1e-9
        vecs.append([x / norm for x in v])
    return vecs


def cosine_scan(vecs, q, top_k: int = 5):
    """全量余弦扫描（对齐 search_kb 无索引时成本；含 top_k 选择）"""
    scored = []
    for v in vecs:
        dot = sum(x * y for x, y in zip(q, v))
        scored.append(dot)
    scored.sort(reverse=True)
    return scored[:top_k]


def run(nodes: int, vecs_n: int, dim: int = 256) -> dict:
    # --- 图 3 跳（NFR-G-07） ---
    t0 = time.perf_counter()
    adj = gen_graph(nodes)
    t_gen = time.perf_counter() - t0
    # 采样 10 个起点测 3 跳 BFS，取最差（对齐超时断言语义）
    starts = [random.randrange(nodes) for _ in range(10)]
    t0 = time.perf_counter()
    worst_reach = 0
    for s in starts:
        r = bfs_3hop(adj, s)
        worst_reach = max(worst_reach, r)
    t_bfs = time.perf_counter() - t0
    # --- 向量检索（NFR-V-06） ---
    t0 = time.perf_counter()
    vecs = gen_vectors(vecs_n, dim)
    t_vgen = time.perf_counter() - t0
    q = vecs[0]
    # 100 次查询测 p99
    times = []
    for i in range(100):
        qi = vecs[i % len(vecs)]
        t0 = time.perf_counter()
        cosine_scan(vecs, qi)
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    p99 = times[int(len(times) * 0.99)]
    return {
        "nodes": nodes, "vecs": vecs_n, "dim": dim,
        "graph_gen_s": round(t_gen, 3), "bfs_3hop_s": round(t_bfs, 3),
        "bfs_worst_reach": worst_reach,
        "vec_gen_s": round(t_vgen, 3),
        "vec_query_p99_ms": round(p99, 2),
        "bfs_pass_1s": t_bfs <= 1.0,
        "vec_pass_200ms": p99 <= 200.0,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, default=100000)
    ap.add_argument("--vecs", type=int, default=100000)
    ap.add_argument("--dim", type=int, default=256)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = run(a.nodes, a.vecs, a.dim)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("=== 规模压测（NFR-G-07 / NFR-V-06 / NFR-X-03）===")
        print(f"图: {res['nodes']:,} 节点（生成 {res['graph_gen_s']}s）；3 跳 BFS ×10 起点 "
              f"{res['bfs_3hop_s']}s（最差可达 {res['bfs_worst_reach']:,}）"
              f"{'✅ ≤1s' if res['bfs_pass_1s'] else '❌ >1s'}")
        print(f"向量: {res['vecs']:,} × {res['dim']} 维（生成 {res['vec_gen_s']}s）；"
              f"100 查询 p99={res['vec_query_p99_ms']}ms "
              f"{'✅ ≤200ms' if res['vec_pass_200ms'] else '❌ >200ms'}")
        # CI 门禁只断言图 3 跳 ≤1s（G-07 已实证通过）；向量 V-06 为全量扫描口径
        # （生产检索走 SQL，未压测——NFR 验收纪律②不臆测），仅报告不红
        code = 0 if res["bfs_pass_1s"] else 1
        print(f"图验收: {'通过' if res['bfs_pass_1s'] else '未达'} | 向量 p99={res['vec_query_p99_ms']}ms"
              + "（全量扫描口径，NFR-V-06 未验证：检索走 SQL 需 EXPLAIN 实证，不臆测索引形态）")
        return code
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
