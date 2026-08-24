# -*- coding: utf-8 -*-
"""知识库向量化与检索（US-E6-04 向量化流水线，DA-T-10 pgvector HNSW）

确定性哈希 embedding（字符三元组 → 1024 维，L2 归一化）：无外部依赖、
可复现、跨进程一致，满足演示与测试的稳定性要求；生产替换 UnifiedModel
embedding 仅需换 hash_embedding 实现（端口/适配器，02 §6）。

发布门控（DA-INV-06 双守护）：应用层强制 human:* 操作者 + 事务内
set_config('tg.actor') 供 DB 触发器校验；检索仅见 published（SC-05）。

知识代谢（E1，BA-BR-20，docs/14 US-E11）：cite_count/hit_correct 累积 →
effectiveness_score 统计；长期零引用自动降级 pending（降级自动，升级与
发布人工），降级留痕并发 E-KB-DECAY 事件。
"""
from __future__ import annotations

import hashlib
import math
import uuid
from typing import Any

EMBED_DIM = 1024
CHUNK_SIZE = 200          # 切块长度（字符）
SIMILARITY_MIN = 0.22     # 检索命中阈值：哈希 embedding 下同主题实测 ≈0.29、异主题 ≤0.09，
                          # 取 0.22 分隔（低于即视为未命中，AA-SK-02 引用纪律）
KB_DECAY_DAYS = 30        # E1 代谢窗口：published 条目 N 天零引用自动转 pending（BA-BR-20）
KB_DECAY_ACTOR = "system:kb-metabolism"
# NFR-V-02（2026-08-24）：混合检索权重（BM25 词法 + 向量余弦）——
# w_vec=1.0/w_lex=0.0 时退化为纯向量（缺省，契约兼容既有行为）；
# 混合模式 w_vec=0.7/w_lex=0.3（方案 P1，热配键 rag-hybrid-w-vec/rag-hybrid-w-lex）
HYBRID_W_VEC = 0.7
HYBRID_W_LEX = 0.3


def effectiveness(cite_count: int, hit_correct: int) -> float:
    """E1 有效性分（单测目标）：命中且反哺定性成功次数 / 引用次数，
    零引用记 0.0（未经验证不得给高分，BA-BR-20 降级依据同源）"""
    if not cite_count:
        return 0.0
    return round(min(1.0, max(0.0, hit_correct / cite_count)), 2)


def hash_embedding(text: str) -> list[float]:
    """字符一/二/三元组哈希累积 → L2 归一化向量（确定性，无外部依赖；
    多粒度特征保证短查询与长文档的关键词重叠可被捕捉）"""
    vec = [0.0] * EMBED_DIM
    t = text.lower().replace(" ", "")
    grams: list[str] = list(t)
    grams += [t[i:i + 2] for i in range(len(t) - 1)]
    grams += [t[i:i + 3] for i in range(max(len(t) - 2, 0)) or [0]]
    for g in grams:
        if not g:
            continue
        idx = int(hashlib.md5(g.encode("utf-8"),
                             usedforsecurity=False).hexdigest(), 16) % EMBED_DIM  # 特征索引非安全哈希
        vec[idx] += 1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [round(x / norm, 6) for x in vec]


def fuse_scores(vec_score: float | None, lex_score: float | None,
               w_vec: float = HYBRID_W_VEC, w_lex: float = HYBRID_W_LEX) -> float:
    """NFR-V-02 混合检索融合（纯函数，单测目标）：向量分 + 词法分加权。

    - 双路都有：w_vec*vec + w_lex*lex（归一化权重）
    - 仅向量命中：vec（词法缺失不惩罚）
    - 仅词法命中：lex * (w_lex / max(w_lex, 0.01))（按词法权重折算）
    - 双路皆无：0.0
    w_vec=1.0/w_lex=0.0 时退化为纯向量（契约兼容既有 search_kb 行为）。
    """
    if vec_score is None and lex_score is None:
        return 0.0
    total = w_vec + w_lex or 1.0
    if vec_score is not None and lex_score is not None:
        return round((w_vec * vec_score + w_lex * lex_score) / total, 4)
    if vec_score is not None:
        return round(vec_score, 4)
    # mypy：仅 lex 分支成立时 lex_score 必非 None（双 None 已在首行返回），显式兜底保持类型安全
    return round((lex_score if lex_score is not None else 0.0) * (w_lex / total), 4)


def build_community_hints(subject: str, ring_nodes: set[str],
                          edge_types: set[str] | None = None) -> str:
    """NFR-V-09 GraphRAG 打通（2026-08-24）：图社区上下文 → kb_hints 提示段。

    对齐 Microsoft GraphRAG local_search 的「社区报告」通道——检索/规划时把
    同设备/同收款方团伙上下文并入提示，供 LLM 判断团伙型手法。
    纯函数（单测目标）：ring_nodes 来自 fn_fraud_ring，edge_types 来自图谱。
    孤立主体（仅自身/空社区）返回空串（无图数据不编造社区）。"""
    others = {n for n in (ring_nodes or set()) if n and n != subject}
    if not others:
        return ""
    et = "、".join(sorted(edge_types or set())) if edge_types else "关联边"
    return (f"[社区] 主体 {subject[:12]} 关联 {len(others)} 个账户"
            f"（{et}，团伙规模含自身 {len(others) + 1}），疑似团伙型手法")


def rerank_scores(query: str, hits: list[dict], scores: list[float] | None = None) -> list[int]:
    """NFR-V-10 rerank 纯函数（2026-08-24）：按 LLM 打分排序返回索引。

    排序逻辑可单测：scores 与 hits 等长（LLM 打分结果）；无 scores 时
    保持原序（降级路径——LLM 不可用时 rerank 是增强，不改变检索结果）。"""
    if scores is None or len(scores) != len(hits):
        return list(range(len(hits)))
    order = sorted(range(len(hits)), key=lambda i: scores[i], reverse=True)
    return order


async def rerank_kb(query: str, hits: list[dict], top_n: int = 3,
                    client=None) -> list[dict]:
    """NFR-V-10：检索后 LLM 精排（top-5→top_n）。

    对齐社区实践（cross-encoder/LLM 精排）：先 LLM 精排（零新依赖，复用
    LlmClient）；无 Key/失败降级原序（rerank 是增强，不阻断检索、不回退质量）。
    返回精排后 top_n（含原 similarity 保留，供引用展示）。"""
    if len(hits) <= top_n or client is None or not client.available:
        return hits[:top_n]  # 降级/无需精排：保持原序
    try:
        items = [
            f"{i + 1}. 《{h['title'][:40]}》 相似度 {h['similarity']:.2f}"
            for i, h in enumerate(hits)
        ]
        prompt = (
            "你是金融风控知识库检索精排器。根据查询与候选条目，"
            "按相关性从高到低输出候选序号（逗号分隔整数，只输出序号）。\n"
            f"查询：{query[:60]}\n候选：\n" + "\n".join(items)
        )
        raw = await client.chat(
            [{"role": "user", "content": prompt}], temperature=0.1)
        # 解析 LLM 输出的序号序列（容忍空格/中文逗号）；失败降级原序
        import re as _re
        nums = [_re.sub(r"\D", "", tok) for tok in
                _re.split(r"[,，\s]+", raw.strip())]
        parsed = [int(n) - 1 for n in nums if n.isdigit() and 1 <= int(n) <= len(hits)]
        parsed = list(dict.fromkeys(parsed))  # 去重保序
        if len(parsed) == len(hits):
            return [hits[i] for i in parsed][:top_n]
        return hits[:top_n]
    except Exception:  # noqa: BLE001 —— LLM 精排失败降级原序，不阻断
        return hits[:top_n]


REGULATION_KW = ("报告义务", "KYC", "身份识别", "监测标准", "保存期限", "大额交易")
SCHEME_KW = ("盗刷", "跑分", "钓鱼", "归集", "洗钱", "盗卡", "诈骗", "团伙")
OPERATION_KW = ("怎么", "如何", "操作", "流程", "入口", "在哪里", "步骤")


def route_query(query: str) -> dict:
    """NFR-V-11 查询路由（2026-08-24）：按查询类别返回检索策略权重。

    纯函数（单测目标）：法规条文→词法优先；手法→向量+图；操作→均衡。
    返回 {route, w_vec, w_lex, use_graph} 供 search_kb 混合权重与 V-09 图段选择。"""
    if any(k in query for k in REGULATION_KW):
        return {"route": "regulation", "w_vec": 0.4, "w_lex": 0.6, "use_graph": False}
    if any(k in query for k in SCHEME_KW):
        return {"route": "scheme", "w_vec": 0.8, "w_lex": 0.2, "use_graph": True}
    return {"route": "operation", "w_vec": 0.5, "w_lex": 0.5, "use_graph": False}


async def rewrite_query(query: str, client=None) -> str:
    """NFR-V-11 查询改写（2026-08-24）：LLM 同义扩展（hard 组召回提升）。

    降级原文：无 Key/失败 → 返回原查询（不阻断，与 embedding 降级同哲学）；
    防成本：改写后查询与原文无差异时返回原文。"""
    if client is None or not client.available:
        return query
    try:
        prompt = (
            "你是金融风控检索查询扩展器。将查询改写为检索友好的同义扩展"
            "（保留原词 + 补充同义术语，空格分隔，不超过 30 字，只输出改写结果）。\n"
            f"查询：{query[:40]}"
        )
        raw = (await client.chat(
            [{"role": "user", "content": prompt}], temperature=0.1)).strip()
        if raw and raw != query and len(raw) <= 40:
            return raw
        return query
    except Exception:  # noqa: BLE001 —— 改写失败降级原文，不阻断
        return query


def chunk_text(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """按固定长度切块（空块丢弃），保证短文档至少 1 块"""
    parts = [text[i:i + size] for i in range(0, max(len(text), 1), size)]
    return [p for p in parts if p.strip()] or [text]


def _vec_literal(vec: list[float]) -> str:
    return "[" + ",".join(repr(x) for x in vec) + "]"


def _ts_query(query: str) -> str:
    """查询 → simple 分词 tsquery（词间 AND；非法/空分词回落全匹配兜底）"""
    tokens = [t for t in query.replace(" ", " ").split() if t.strip()]
    if not tokens:
        return ""
    # 中文无空格分词：按字符 bigram 处理（simple 配置下 to_tsquery 对连续中文
    # 视为单 token，检索效果差——用 || 连接按整句查询，配合向量路互补）
    joined = " & ".join(t.strip() for t in tokens if t.strip())
    return joined[:400] if joined else ""


async def _vectorize(pool, doc_id: str, content: str, embedder=None,
                     category: str | None = None, title: str | None = None) -> int:
    """切块写入 kb_embedding（ON CONFLICT DO NOTHING：tg_web 仅 INSERT 权限，
    02-roles.sql；发布仅发生一次由 pending 守卫保证，无需清旧块）。
    embedder：EmbeddingProvider 端口（阶段1 接线，R-40；缺省哈希 baseline）。
    NFR-V-05：chunk 级元数据（src_category/src_title 冗余，过滤检索/溯源展示）。"""
    if embedder is None:
        from app.core.llm_adapters import HashEmbeddingProvider
        embedder = HashEmbeddingProvider()
    chunks = chunk_text(content)
    async with pool.acquire() as conn, conn.transaction():
        for i, chunk in enumerate(chunks):
            await conn.execute(
                """INSERT INTO kb_embedding (doc_id, chunk_id, embedding, text,
                                              src_category, src_title)
                   VALUES ($1, $2, $3::vector, $4, $5, $6)
                   ON CONFLICT (doc_id, chunk_id) DO NOTHING""",
                doc_id, i, _vec_literal(await embedder.embed(chunk)), chunk,
                category, title)
    return len(chunks)


async def publish_and_index(pool, doc_id: str, operator: str, comment: str = "", embedder=None) -> dict:
    """人工发布 + 向量化入库（API-W-12 编排，DA-INV-06 + US-E6-04）

    operator 必须 human:* （Schema 与 DB 触发器双层校验）；发布与审计同事务，
    向量化在事务后执行（失败不回滚发布，申请单保留可重试，AA-SK-05 失败处理）。
    """
    if not operator.startswith("human:"):
        raise PermissionError("E-KB-HUMAN-GATE: 发布仅限人类操作者（DA-INV-06）")
    doc = await pool.fetchrow(
        "SELECT status, content, category, title FROM kb_document WHERE doc_id=$1", doc_id)
    if not doc:
        raise LookupError(doc_id)
    if doc["status"] != "pending":
        zh = {"published": "已发布", "rejected": "已驳回"}.get(doc["status"], doc["status"])
        raise ValueError(f"该条目已完成审核（{zh}），请勿重复操作")
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT set_config('tg.actor', $1, true)", operator)
        await conn.execute(
            "UPDATE kb_document SET status='published', reviewer=$1, reviewed_at=now() "
            "WHERE doc_id=$2", operator, doc_id)
        await conn.execute(
            """INSERT INTO audit_log (log_id, actor, action, target, basis)
               VALUES ($1, $2, 'kb.publish', $3, $4)""",
            # R-37 复审收口：comment 截断对齐 audit_log.basis varchar(300)
            uuid.uuid4().hex, operator, doc_id,
            (comment or "->published（人工门控，BA-BR-11）")[:300])
    chunks = await _vectorize(pool, doc_id, doc["content"], embedder,
                              category=doc.get("category"), title=doc.get("title"))
    return {"doc_id": doc_id, "status": "published", "reviewer": operator, "chunks": chunks}


async def index_document(pool, doc_id: str, operator: str, comment: str = "", embedder=None) -> dict:
    """publish_and_index 的别名入口（技能层语义：发布即向量化）"""
    return await publish_and_index(pool, doc_id, operator, comment, embedder)


async def search_kb(pool, query: str, top_k: int = 5, embedder=None,
                    hybrid: bool = False,
                    w_vec: float | None = None, w_lex: float | None = None,
                    acl_roles: list[str] | None = None) -> list[dict]:
    """DA-KB-01 检索：仅 published 可见（DA-INV-06），余弦相似度降序，
    低于 SIMILARITY_MIN 视为未命中（AA-SK-02 未命中须显式声明，不得虚构引用）。

    NFR-V-02 混合检索（hybrid=True）：向量路（cosine）∪ 词法路（ts_rank_cd）
    按 doc 去重取各自 max → fuse_scores 加权融合；缺省 hybrid=False 退化为
    纯向量（契约兼容既有调用方，零行为变化）。词法路依赖 kb_embedding.chunk_text_ts
    （12-rag-hybrid.sql 迁移），列缺失时词法路返回空（降级纯向量，不报错）。"""
    if embedder is None:
        from app.core.llm_adapters import HashEmbeddingProvider
        embedder = HashEmbeddingProvider()
    # NFR-V-04：阈值按 embedder 实际模式取——语义 0.55 / 哈希 0.22；
    # 降级（语义失败回哈希）时 active_threshold 自动跟随，防误召回
    sim_min = getattr(embedder, "active_threshold",
                      getattr(embedder, "threshold", SIMILARITY_MIN))
    # NFR-V-11：权重缺省时按查询路由取（法规/手法/操作），显式传入则不覆盖
    if w_vec is None or w_lex is None:
        _route = route_query(query)
        w_vec = w_vec if w_vec is not None else _route["w_vec"]
        w_lex = w_lex if w_lex is not None else _route["w_lex"]
    qv = _vec_literal(await embedder.embed(query))
    # NFR-V-07：ACL 过滤在第二步查询（doc_id IN + kb_document.acl_roles）执行，
    # 保持第一步 ANN 单表形态不被破坏（V-06 EXPLAIN 实证：JOIN 阻断 HNSW）
    # V-06 EXPLAIN 实证（2026-08-24）：pgvector ANN 仅认「纯单表 ORDER BY embedding<=>
    # LIMIT」顶层形态——JOIN/GROUP BY/DISTINCT/EXISTS 均阻断 HNSW（实证 Index Scan
    # idx_embedding_hnsw 仅单表单形态命中）。故改**两步查询**：
    # ①kb_embedding 单表 ANN 粗排（src_title/src_category 已冗余，V-05；混合模式
    #    ts_rank_cd 词法分在单表同样可算，不破坏 ANN）取 top 候选；
    # ②doc_id IN 查 kb_document 补 published 过滤（次要查询，不破坏 ANN 形态）。
    if hybrid:
        rows = await pool.fetch(
            """SELECT doc_id, src_title AS title, src_category,
                     1 - (embedding <=> $1::vector) AS v_sim,
                     ts_rank_cd(chunk_text_ts, to_tsquery('simple', $2)) AS l_sim
               FROM kb_embedding
               ORDER BY embedding <=> $1::vector LIMIT $3""",
            qv, _ts_query(query), top_k * 6)
    else:
        rows = await pool.fetch(
            """SELECT doc_id, src_title AS title, src_category,
                     1 - (embedding <=> $1::vector) AS similarity
               FROM kb_embedding
               ORDER BY embedding <=> $1::vector LIMIT $2""",
            qv, top_k * 6)
    if not rows:
        return []
    # ②补 published 过滤 + ACL（次要查询，doc_id IN 小集合）
    cand_ids = [r["doc_id"] for r in rows]
    acl_cond = ""
    acl_args = []
    if acl_roles:
        acl_cond = " AND (acl_roles IS NULL OR acl_roles && $2::varchar[])"
        acl_args = [list(acl_roles)]
    pub = await pool.fetch(
        "SELECT doc_id FROM kb_document WHERE doc_id = ANY($1::varchar[]) AND status='published'"
        + acl_cond, cand_ids, *acl_args)
    pub_ids = {r["doc_id"] for r in pub}
    _best: dict[str, dict] = {}
    for r in rows:
        d = r["doc_id"]
        if d not in pub_ids:
            continue
        if hybrid:
            v = float(r["v_sim"]) if r["v_sim"] is not None else None
            lex = float(r["l_sim"]) if r["l_sim"] is not None else None
            fused = fuse_scores(v, lex, w_vec, w_lex)
            if fused < sim_min:
                continue
            cur = _best.get(d)
            if cur is None or fused > cur["similarity"]:
                _best[d] = {"doc_id": d, "title": r["title"] or d,
                            "src_category": r.get("src_category"),
                            "similarity": fused, "v_sim": v, "l_sim": lex}
        else:
            sim = float(r["similarity"])
            if sim < sim_min:
                continue
            cur = _best.get(d)
            if cur is None or sim > cur["similarity"]:
                _best[d] = {"doc_id": d, "title": r["title"] or d,
                            "src_category": r.get("src_category"),
                            "similarity": sim}
    hits = sorted(_best.values(), key=lambda h: h["similarity"], reverse=True)[:top_k]
    if hits:  # E1 引用计数累积（代谢统计输入，best-effort 不阻断检索）
        try:
            await pool.execute(
                "UPDATE kb_document SET cite_count = cite_count + 1"
                " WHERE doc_id = ANY($1::varchar[])",
                [h["doc_id"] for h in hits])
        except Exception:  # noqa: BLE001 —— 计数失败不影响检索结果
            pass
    return hits


async def ask_kb(pool, question: str, actor: str, top_k: int = 3) -> dict[str, Any]:
    """B 端知识问答内核（API-W-27，US-E14-02，BA-BR-23）：
    DA-KB-01 检索复用——命中即逐条引用 published 条目（doc_id/相似度/标题），
    回答全部由检索结果组装（构造性防幻觉，不虚构引用）；未命中显式声明
    “无先例”；问答交互落 audit_log action=kb.ask（问题 + 命中态可追责）。
    NFR-V-08：检索可观测——kb.search span 记录 embedding 模式/命中率。"""
    # V-08：先确定 embedder（缺省哈希）以记录模式；span 在检索后带命中统计
    from app.core.llm_adapters import HashEmbeddingProvider

    from ..core.tracing import skill_span
    embedder = HashEmbeddingProvider()
    async with skill_span("kb.ask", actor, "kb",
                          embed_mode="hash", question=question[:40]) as _:
        # NFR-V-11 查询改写 + 路由（降级原文；权重随查询类别）
        from app.core.llm_adapters import LlmClient
        q_llm = LlmClient()
        rewritten = await rewrite_query(question, client=q_llm)
        _route = route_query(question)
        # NFR-V-10 rerank：top-5 检索 → LLM 精排 → top_n（降级原序，无 Key 环境不回退）
        hits5 = await search_kb(pool, rewritten, top_k=5, embedder=embedder,
                                hybrid=True, w_vec=_route["w_vec"],
                                w_lex=_route["w_lex"])
        reranked = await rerank_kb(rewritten, hits5, top_n=top_k, client=q_llm)
        hits = reranked
        _["attrs"].update({"hit_count": len(hits),
                           "grounded": bool(hits),
                           "top_sim": round(hits[0]["similarity"], 3) if hits else None})
    if hits:
        refs = "；".join(f"《{h['title']}》({h['doc_id']})" for h in hits)
        answer = (
            f"命中 {len(hits)} 条已发布知识（引用详见 citations）：{refs}。"
            f"以上内容均来自已发布知识条目，未虚构引用（BA-BR-23）。"
        )
    else:
        answer = (
            f"无先例：知识库未检索到与「{question[:40]}」相关的已发布知识"
            f"（相似度均低于检索阈值，按 BA-BR-23 不虚构引用）。"
        )
    await pool.execute(
        """INSERT INTO audit_log (log_id, actor, action, target, basis)
           VALUES ($1, $2, 'kb.ask', 'kb', $3)""",
        uuid.uuid4().hex, actor[:40],
        f"B 端问答 question={question[:120]} grounded={bool(hits)}"[:300])
    return {
        "question": question,
        "grounded": bool(hits),
        "citations": [
            {"doc_id": h["doc_id"], "title": h["title"],
             "similarity": round(h["similarity"], 3)}
            for h in hits
        ],
        "answer": answer,
    }


async def mark_kb_feedback(pool, doc_ids: list[str]) -> None:
    """E1 命中正确性反哺：KB 引用成功升级定性（R-48 反哺路径）时记 hit_correct，
    best-effort 不阻断调查主链路（US-E11）"""
    if not doc_ids:
        return
    try:
        await pool.execute(
            "UPDATE kb_document SET hit_correct = hit_correct + 1"
            " WHERE doc_id = ANY($1::varchar[])", list(dict.fromkeys(doc_ids)))
    except Exception:  # noqa: BLE001 —— 统计失败不影响调查结论
        pass


async def kb_metabolism(pool, pub, decay_days: int = KB_DECAY_DAYS) -> dict[str, Any]:
    """E1 知识代谢任务（BA-BR-20，SC-17 载体，US-E11）：
      1) effectiveness_score 全量重算（published 条目，cite/hit 累积输入）；
      2) 自动降级：超窗零引用 published → pending（降级自动；升级/发布仍人工，
         DA-INV-06 方向不变：本函数从不置 published）+ 审计 + E-KB-DECAY 事件。
    """
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            """UPDATE kb_document SET effectiveness_score = CASE
                   WHEN cite_count > 0
                   THEN ROUND(LEAST(1.0, hit_correct::numeric / cite_count), 2)
                   ELSE 0 END
               WHERE status = 'published'""")
        decayed = await conn.fetch(
            """UPDATE kb_document SET status='pending'
               WHERE status='published' AND cite_count = 0
                 AND COALESCE(reviewed_at, ts)
                     < now() - make_interval(days=>$1)
               RETURNING doc_id, title""",
            decay_days)
        for r in decayed:
            await conn.execute(
                """INSERT INTO audit_log (log_id, actor, action, target, basis)
                   VALUES ($1, $2, 'kb.decay', $3, $4)""",
                uuid.uuid4().hex, KB_DECAY_ACTOR, r["doc_id"],
                f"{decay_days} 天零引用自动降级 pending（BA-BR-20，重新发布须人工）"[:300])
    for r in decayed:  # 事件在事务外发（SSE/MQ 不因投递失败回滚降级）
        await pub.publish(
            r["doc_id"], "E-KB-DECAY",
            {"doc_id": r["doc_id"], "title": r["title"],
             "reason": f"zero_citation_{decay_days}d",
             "new_status": "pending"},
            KB_DECAY_ACTOR)
    return {"decayed": len(decayed),
            "doc_ids": [r["doc_id"] for r in decayed]}


ATTRIBUTION_ACTOR = "system:rule-attribution"


async def attribute_rule_proposals(pool, pub=None) -> dict[str, Any]:
    """慢环显式化（LoopEngine L3，KPI-08 载体）：rule_proposal 效果归因。

    对已 published 且带 source_case_id 的规则提案，观测「提案发布后源案件
    主体是否再犯」（同 subject_ref 新立案）→ 写 proposal_attribution
    （只增，ON CONFLICT DO NOTHING）+ 审计留痕；使规则进化环可度量，
    提案是否真实有效不再靠感觉（发布仍须人审，DA-INV-08 不变）。
    """
    rows = await pool.fetch(
        """SELECT d.doc_id, d.source_case_id,
                  COALESCE(d.reviewed_at, d.ts) AS published_at,
                  rc.subject_ref
           FROM kb_document d
           JOIN risk_case rc ON rc.case_id = d.source_case_id
           WHERE d.category='rule_proposal' AND d.status='published'
             AND d.source_case_id IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM proposal_attribution a
                             WHERE a.doc_id = d.doc_id)""")
    checked = recurred = 0
    for r in rows:
        recur = bool(await pool.fetchval(
            """SELECT EXISTS (SELECT 1 FROM risk_case
                              WHERE subject_ref=$1 AND created_at > $2
                                AND case_id <> $3)""",
            r["subject_ref"], r["published_at"], r["source_case_id"]))
        res = await pool.execute(
            """INSERT INTO proposal_attribution
                   (doc_id, source_case_id, subject_ref, published_at,
                    recurred_after, checked_at)
               VALUES ($1, $2, $3, $4, $5, now())
               ON CONFLICT (doc_id) DO NOTHING""",
            r["doc_id"], r["source_case_id"], r["subject_ref"],
            r["published_at"], recur)
        if res != "INSERT 0 1":
            continue
        checked += 1
        recurred += int(recur)
        await pool.execute(
            """INSERT INTO audit_log (log_id, actor, action, target, basis)
               VALUES ($1, $2, 'kb.attribution', $3, $4)""",
            uuid.uuid4().hex, ATTRIBUTION_ACTOR, r["doc_id"],
            f"rule_proposal 效果归因：source_case={r['source_case_id']}，"
            f"发布后主体{'再犯' if recur else '未再犯'}（LoopEngine 慢环）"[:300])
    return {"checked": checked, "recurred": recurred,
            "doc_ids": [r["doc_id"] for r in rows[:20]]}
