# -*- coding: utf-8 -*-
"""knowledge.py 纯函数单元测试（NFR-V-02 混合检索融合 + 既有纯函数，无 DB）

覆盖：fuse_scores（双路/单路/纯向量退化）、hash_embedding 确定性、chunk_text 边界。
与 test_knowledge.py（DB 集成）互补——本文件零依赖可独立快跑。
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.skills.knowledge import (  # noqa: E402
    CHUNK_SIZE, SIMILARITY_MIN, build_community_hints, chunk_text,
    fuse_scores, hash_embedding, rerank_kb, rerank_scores,
    rewrite_query, route_query,
)


# ---------- NFR-V-02 fuse_scores 融合 ----------

def test_fuse_both_scores_weighted():
    """双路命中：加权融合 = (w_vec*vec + w_lex*lex) / (w_vec+w_lex)"""
    v, l = 0.8, 0.6
    got = fuse_scores(v, l, 0.7, 0.3)
    assert abs(got - (0.7 * 0.8 + 0.3 * 0.6) / 1.0) < 1e-4


def test_fuse_vector_only_no_penalty():
    """仅向量命中：返回向量分（词法缺失不惩罚）"""
    assert fuse_scores(0.8, None) == 0.8
    assert fuse_scores(0.8, None, 0.7, 0.3) == 0.8


def test_fuse_lex_only_scaled():
    """仅词法命中：按词法权重折算（w_lex/total）"""
    got = fuse_scores(None, 1.0, 0.7, 0.3)
    assert abs(got - (1.0 * 0.3 / 1.0)) < 1e-4


def test_fuse_none_none_zero():
    assert fuse_scores(None, None) == 0.0


def test_fuse_pure_vector_degenerate():
    """w_vec=1.0/w_lex=0.0 退化为纯向量（契约兼容既有 search_kb）"""
    assert fuse_scores(0.8, 0.9, 1.0, 0.0) == 0.8
    assert fuse_scores(0.8, None, 1.0, 0.0) == 0.8


# ---------- NFR-V-04 双阈值（hash/semantic 模式感知） ----------

def test_hash_provider_threshold():
    """哈希 embedding 阈值 0.22（既有校准，search_kb 缺省取此）"""
    from app.core.llm_adapters import HashEmbeddingProvider
    p = HashEmbeddingProvider()
    assert p.threshold == 0.22
    assert p.active_threshold == 0.22


def test_semantic_provider_threshold_follows_mode(monkeypatch):
    """DashScope 语义模式阈值 0.55；降级哈希后自动切回 0.22（NFR-V-04 防误召回）"""
    from app.core.llm_adapters import DashScopeEmbeddingProvider, LlmClient
    from app.skills.knowledge import hash_embedding

    class FakeClient:
        available = True

        async def embed(self, text):
            return hash_embedding(text)   # 形状正确即可，模式由 available 决定

    p = DashScopeEmbeddingProvider(client=FakeClient())
    assert p.active_threshold == 0.22        # 初始哈希（Key 未确认前不误用语义阈值）
    import asyncio
    # 语义成功 → 0.55
    class FakeSemanticClient:
        available = True

        async def embed(self, text):
            return hash_embedding(text)
    p2 = DashScopeEmbeddingProvider(client=FakeSemanticClient())
    asyncio.run(p2.embed("x"))
    assert p2.active_threshold == 0.55


def test_semantic_provider_fallback_switches_threshold(monkeypatch):
    """语义调用失败 → 降级哈希 → 阈值自动切回 0.22（NFR-V-04 验收标准 2）"""
    from app.core.llm_adapters import DashScopeEmbeddingProvider

    class FailClient:
        available = True

        async def embed(self, text):
            raise RuntimeError("api down")

    p = DashScopeEmbeddingProvider(client=FailClient())
    import asyncio
    asyncio.run(p.embed("x"))
    assert p.active_threshold == 0.22        # 降级后阈值跟随哈希


# ---------- NFR-V-11 查询路由 + 改写 ----------

def test_route_regulation_lexical_priority():
    """法规条文 → 词法优先（w_lex 0.6），不用图"""
    r = route_query("大额交易报告义务是什么")
    assert r["route"] == "regulation" and r["w_lex"] > r["w_vec"]
    assert r["use_graph"] is False


def test_route_scheme_vector_graph():
    """手法 → 向量优先（w_vec 0.8）+ 用图（GraphRAG 社区）"""
    r = route_query("跑分团伙怎么识别")
    assert r["route"] == "scheme" and r["w_vec"] > r["w_lex"]
    assert r["use_graph"] is True


def test_route_operation_balanced():
    """操作 → 均衡权重，不用图"""
    r = route_query("怎么冻结一个账户")
    assert r["route"] == "operation" and r["w_vec"] == r["w_lex"]


def test_rewrite_no_client_returns_original():
    """无 LLM：改写降级原文（不阻断，防成本）"""
    import asyncio
    assert asyncio.run(rewrite_query("卡被异地刷了", client=None)) == "卡被异地刷了"


def test_rewrite_failure_returns_original(monkeypatch):
    """LLM 失败：降级原文（与 embedding 降级同哲学）"""
    import asyncio

    class FailClient:
        available = True

        async def chat(self, messages, temperature=0.2):
            raise RuntimeError("api down")

    assert asyncio.run(rewrite_query("原查询", client=FailClient())) == "原查询"


# ---------- NFR-V-10 rerank ----------

def test_rerank_scores_orders_desc():
    """按 LLM 打分降序返回索引（精排核心逻辑）"""
    order = rerank_scores("q", [{"doc_id": "a"}, {"doc_id": "b"}, {"doc_id": "c"}],
                          [0.3, 0.9, 0.6])
    assert order == [1, 2, 0]   # b(0.9) > c(0.6) > a(0.3)


def test_rerank_scores_none_keeps_order():
    """无打分（降级）：保持原序（rerank 是增强，不改变检索结果）"""
    hits = [{"doc_id": "a"}, {"doc_id": "b"}]
    assert rerank_scores("q", hits, None) == [0, 1]
    assert rerank_scores("q", hits, [0.5]) == [0, 1]   # 长度不匹配也降级


def test_rerank_kb_no_client_keeps_order():
    """无 LLM client / 不可用：保持原序截断 top_n（降级路径，MRR 不回退）"""
    import asyncio
    hits = [{"doc_id": f"d{i}", "title": f"T{i}", "similarity": 0.5} for i in range(5)]
    out = asyncio.run(rerank_kb("q", hits, top_n=3, client=None))
    assert [h["doc_id"] for h in out] == ["d0", "d1", "d2"]

    class NoKeyClient:
        available = False
    out2 = asyncio.run(rerank_kb("q", hits, top_n=3, client=NoKeyClient()))
    assert [h["doc_id"] for h in out2] == ["d0", "d1", "d2"]


def test_rerank_kb_short_hits_short_circuit():
    """候选数 ≤ top_n：直接返回（无需精排）"""
    import asyncio
    hits = [{"doc_id": "d0", "title": "T0", "similarity": 0.5}]
    out = asyncio.run(rerank_kb("q", hits, top_n=3, client=None))
    assert [h["doc_id"] for h in out] == ["d0"]


# ---------- NFR-V-09 GraphRAG build_community_hints ----------

def test_community_hints_ring_members():
    """团伙社区：返回含成员数/边类型的提示段（GraphRAG 社区通道）"""
    hint = build_community_hints("SUBJ", {"SUBJ", "A", "B", "C"},
                                 {"SAME_DEVICE", "SAME_PAYEE"})
    assert "关联 3 个账户" in hint
    assert "团伙规模含自身 4" in hint
    assert "SAME_DEVICE" in hint and "SAME_PAYEE" in hint


def test_community_hints_isolated_empty():
    """孤立主体（无社区）：返回空串——无图数据不编造社区（V-09 降级正确）"""
    assert build_community_hints("SUBJ", {"SUBJ"}, {"SAME_DEVICE"}) == ""
    assert build_community_hints("SUBJ", set(), None) == ""


def test_community_hints_no_edge_types_fallback():
    """无边类型信息：fallback 文案「关联边」"""
    hint = build_community_hints("SUBJ", {"SUBJ", "A"}, None)
    assert "关联边" in hint


# ---------- hash_embedding 确定性 ----------

def test_hash_embedding_deterministic_same_dim():
    a = hash_embedding("跑分团伙特征识别")
    b = hash_embedding("跑分团伙特征识别")
    assert a == b and len(a) == 1024


def test_hash_embedding_different_text_differs():
    assert hash_embedding("跑分团伙") != hash_embedding("异地盗刷")


def test_hash_embedding_normalized():
    vec = hash_embedding("测试文本")
    norm = sum(x * x for x in vec) ** 0.5
    assert abs(norm - 1.0) < 1e-3


# ---------- chunk_text 边界 ----------

def test_chunk_text_short_doc_single_chunk():
    assert chunk_text("短内容", size=200) == ["短内容"]


def test_chunk_text_long_doc_splits():
    long_text = "字" * 500
    chunks = chunk_text(long_text, size=CHUNK_SIZE)
    assert len(chunks) > 1
    assert all(len(c) <= CHUNK_SIZE for c in chunks)


def test_chunk_text_empty_returns_original():
    assert chunk_text("") == [""]


def test_similarity_min_sane():
    """阈值在哈希 embedding 分布分隔线上（同主题 ≈0.29 / 异主题 ≤0.09）"""
    assert 0.0 < SIMILARITY_MIN < 0.3
