#!/usr/bin/env python3
"""rag_eval.py —— RAG 检索质量独立评估（NFR-V-01，docs/reports/nfr-graph-vector-rag.md）

用内存语料（对齐知识库三类 category：case/regulation/runbook）+ 22 组标注查询，
评估检索质量（Recall@k/MRR/命中率），任何 embedding/切块/混合检索升级可量化回归。
脱离 DB：直接调 knowledge.py 纯函数（hash_embedding/chunk_text + 余弦），
与 independent_eval.py 同哲学（独立评估，不依赖项目自评体系）。

用法：
  .venv/Scripts/python scripts/rag_eval.py                # 哈希 embedding + 200 字符切块
  .venv/Scripts/python scripts/rag_eval.py --chunk 500    # 参数化切块大小
  .venv/Scripts/python scripts/rag_eval.py --json         # 输出 JSON（CI 用）
"""
import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services", "web-api"))

from app.skills.knowledge import (  # noqa: E402
    hash_embedding, chunk_text, SIMILARITY_MIN, CHUNK_SIZE, fuse_scores,
)


def cosine(a: list[float], b: list[float]) -> float:
    """余弦相似度（与 pgvector <=> 一致：1 - cosine_distance）"""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1e-9
    nb = math.sqrt(sum(x * x for x in b)) or 1e-9
    return dot / (na * nb)


# ---------- 内置知识语料（对齐知识库三类 category；每条含 gold 查询组） ----------
CORPUS = [
    {"doc_id": "KB-EVAL-001", "category": "case", "title": "跑分团伙特征识别",
     "content": "跑分团伙特征：同设备指纹关联多账户交易（SAME_DEVICE），交易时间集中在夜间，金额多为小额整数（50-500 元），收款方为同一归集账户，资金快进快出（转入后短时间转出）。识别要点：设备指纹聚合度、收款方集中度、资金停留时间。"},
    {"doc_id": "KB-EVAL-002", "category": "case", "title": "异地盗刷手法",
     "content": "异地盗刷：卡片在持卡人所在城市外的商户消费，通常短时间内多笔小额试探后大额消费。特征：交易地埋位置突变、商户类别（MCC）与历史消费习惯不符、单笔金额偏离个人历史基线（p95 倍数）。持卡人否认交易即触发 chargeback 流程。"},
    {"doc_id": "KB-EVAL-003", "category": "case", "title": "洗钱资金归集模式",
     "content": "洗钱归集：多个账户向同一收款账户集中转账（星型拓扑），资金经多层账户转移后最终流向境外账户。图特征：收款方集中度（SAME_PAYEE 边聚合）、层级转账链、资金净流出。识别：图拓扑星型密度、二部集中度。"},
    {"doc_id": "KB-EVAL-004", "category": "regulation", "title": "大额交易报告义务",
     "content": "反洗钱大额交易报告：单笔或当日累计交易金额达到规定标准（5 万元人民币）的交易必须报告。金融机构应当识别大额交易并及时提交可疑交易报告，未报告将面临监管处罚。阈值经 Nacos 热配置可调整。"},
    {"doc_id": "KB-EVAL-005", "category": "regulation", "title": "可疑交易监测标准",
     "content": "可疑交易监测：金融机构应对交易频率、金额、流向等异常特征进行监测，包括但不限于：短期内频繁转账、资金快进快出、与客户身份不符的大额交易、无合理商业目的的资金往来。监测结果形成可疑交易报告上报。"},
    {"doc_id": "KB-EVAL-006", "category": "runbook", "title": "账户冻结操作手册",
     "content": "账户冻结操作：进入审批门户，选择待审批的冻结申请单，核对案件信息与申请冻结的账户，确认风险等级达到冻结线后批准。冻结后系统自动通知持卡人，操作全程留痕可审计。紧急情况下可走快速通道。"},
    {"doc_id": "KB-EVAL-007", "category": "runbook", "title": "审批驳回与回滚流程",
     "content": "审批驳回：审批人认为冻结/处置不当时可驳回，系统自动触发反向处置（解冻/放行）。回滚需记录原因并留痕。高风险操作（如账户解冻）必须由审批人本人确认，系统校验操作者角色（human:approver）。"},
    {"doc_id": "KB-EVAL-008", "category": "case", "title": "钓鱼短信诈骗识别",
     "content": "钓鱼诈骗：不法分子以银行名义发送短信诱导持卡人点击链接输入卡号密码。特征：短信号码非官方、链接域名异常、诱导输入动态验证码。持卡人报案后银行应冻结疑似受骗账户并追踪资金流向。"},
    {"doc_id": "KB-EVAL-009", "category": "regulation", "title": "客户身份识别要求",
     "content": "客户身份识别（KYC）：金融机构与客户建立业务关系时应识别客户身份，核对有效身份证件，登记基本信息。客户身份资料和交易记录保存期限不得少于规定年限。身份信息缺失时不得建立业务关系。"},
    {"doc_id": "KB-EVAL-010", "category": "runbook", "title": "核验审计查询指南",
     "content": "审计查询：合规审计员登录审计门户，按案件号/时间范围/操作者查询审计记录。可导出处置留痕、审批记录、信号证据。查询结果含完整审计链，支持按 trace_id 追踪全链路。"},
]

# ---------- 22 组标注查询（query / gold_doc_ids / difficulty） ----------
QUERIES = [
    {"query": "如何识别跑分团伙", "gold": ["KB-EVAL-001"], "diff": "easy"},
    {"query": "同设备多账户交易特征", "gold": ["KB-EVAL-001"], "diff": "easy"},
    {"query": "设备指纹关联多账户的欺诈模式", "gold": ["KB-EVAL-001"], "diff": "hard"},
    {"query": "卡被异地刷了怎么办", "gold": ["KB-EVAL-002"], "diff": "easy"},
    {"query": "持卡人否认交易的流程", "gold": ["KB-EVAL-002"], "diff": "hard"},
    {"query": "多个账户向一个账户转账", "gold": ["KB-EVAL-003"], "diff": "easy"},
    {"query": "资金归集到境外账户怎么查", "gold": ["KB-EVAL-003"], "diff": "hard"},
    {"query": "大额交易需要报告吗", "gold": ["KB-EVAL-004"], "diff": "easy"},
    {"query": "五万元以上交易的报告义务", "gold": ["KB-EVAL-004"], "diff": "hard"},
    {"query": "可疑交易监测有哪些标准", "gold": ["KB-EVAL-005"], "diff": "easy"},
    {"query": "频繁转账和快进快出算可疑吗", "gold": ["KB-EVAL-005"], "diff": "hard"},
    {"query": "怎么冻结一个账户", "gold": ["KB-EVAL-006"], "diff": "easy"},
    {"query": "冻结申请审批在哪里操作", "gold": ["KB-EVAL-006"], "diff": "hard"},
    {"query": "审批驳回后怎么回滚", "gold": ["KB-EVAL-007"], "diff": "easy"},
    {"query": "处置不当想解冻账户的流程", "gold": ["KB-EVAL-007"], "diff": "hard"},
    {"query": "钓鱼短信诈骗特征", "gold": ["KB-EVAL-008"], "diff": "easy"},
    {"query": "诱导输入验证码的短信是诈骗吗", "gold": ["KB-EVAL-008"], "diff": "hard"},
    {"query": "开户需要做身份识别吗", "gold": ["KB-EVAL-009"], "diff": "easy"},
    {"query": "KYC 身份资料保存多久", "gold": ["KB-EVAL-009"], "diff": "hard"},
    {"query": "审计记录怎么查询", "gold": ["KB-EVAL-010"], "diff": "easy"},
    {"query": "合规审计员查处置留痕的入口", "gold": ["KB-EVAL-010"], "diff": "hard"},
    {"query": "资金快进快出和收款集中有什么风险", "gold": ["KB-EVAL-003", "KB-EVAL-005"], "diff": "hard"},
]


def build_index(chunk_size: int):
    """语料 → (doc_id, title, chunk_text, embedding) 列表（内存索引）"""
    idx = []
    for doc in CORPUS:
        for ci, chunk in enumerate(chunk_text(doc["content"], size=chunk_size)):
            idx.append({"doc_id": doc["doc_id"], "title": doc["title"],
                        "chunk": chunk, "vec": hash_embedding(chunk)})
    return idx


def _lex_score(query: str, chunk: str) -> float:
    """词法分模拟（ts_rank_cd 简化版）：查询 token 在 chunk 的重叠率"""
    q_tokens = set(query.replace(" ", ""))   # 中文按字符级（近似 bigram 效果）
    c_tokens = set(chunk.replace(" ", ""))
    if not q_tokens:
        return 0.0
    return len(q_tokens & c_tokens) / len(q_tokens)


def search(idx, query: str, top_k: int = 5, sim_min: float = SIMILARITY_MIN,
           hybrid: bool = False) -> list[dict]:
    """检索（复刻 search_kb 语义）：纯向量或混合（向量 + 词法 fuse_scores）"""
    qv = hash_embedding(query)
    best: dict[str, dict] = {}   # doc_id -> {v, l}
    for item in idx:
        v = cosine(qv, item["vec"])
        l = _lex_score(query, item["chunk"]) if hybrid else None
        if v < sim_min and (l is None or l <= 0):
            continue
        cur = best.get(item["doc_id"])
        if cur is None:
            best[item["doc_id"]] = {"v": v, "l": l, "title": item["title"]}
        else:
            if v > cur["v"]:
                cur["v"] = v
            if l is not None and (cur["l"] is None or l > cur["l"]):
                cur["l"] = l
    ranked = []
    for d, s in best.items():
        fused = fuse_scores(s["v"], s["l"]) if hybrid else s["v"]
        if fused >= sim_min:
            ranked.append({"doc_id": d, "similarity": fused, "title": s["title"]})
    ranked.sort(key=lambda r: r["similarity"], reverse=True)
    return ranked[:top_k]


def evaluate(chunk_size: int = CHUNK_SIZE, top_k: int = 5, sim_min: float = SIMILARITY_MIN,
             hybrid: bool = False):
    idx = build_index(chunk_size)
    rows = []
    for q in QUERIES:
        hits = search(idx, q["query"], top_k=top_k, sim_min=sim_min, hybrid=hybrid)
        hit_ids = {h["doc_id"] for h in hits}
        gold = set(q["gold"])
        recall = len(hit_ids & gold) / len(gold) if gold else 0.0
        mrr = 0.0
        for rank, h in enumerate(hits, 1):
            if h["doc_id"] in gold:
                mrr = 1.0 / rank
                break
        rows.append({"query": q["query"], "diff": q["diff"], "recall@k": recall,
                     "mrr": mrr, "hit": len(hit_ids & gold) > 0,
                     "top": [h["doc_id"] for h in hits]})
    return rows, len(idx)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunk", type=int, default=CHUNK_SIZE, help="切块大小");
    ap.add_argument("--top-k", type=int, default=5);
    ap.add_argument("--sim-min", type=float, default=SIMILARITY_MIN, help="相似度阈值（NFR-V-04 双阈值评估用）");
    ap.add_argument("--hybrid", action="store_true", help="混合检索模式（NFR-V-02：向量+词法 fuse_scores）");
    ap.add_argument("--json", action="store_true", help="输出 JSON（CI 用）");
    a = ap.parse_args()
    rows, n_chunks = evaluate(a.chunk, a.top_k, a.sim_min, hybrid=a.hybrid)
    n = len(rows)
    avg_r = sum(r["recall@k"] for r in rows) / n
    avg_mrr = sum(r["mrr"] for r in rows) / n
    hit_rate = sum(1 for r in rows if r["hit"]) / n
    easy = [r for r in rows if r["diff"] == "easy"]
    hard = [r for r in rows if r["diff"] == "hard"]
    easy_r = sum(r["recall@k"] for r in easy) / len(easy) if easy else 0
    hard_r = sum(r["recall@k"] for r in hard) / len(hard) if hard else 0
    if a.json:
        print(json.dumps({"chunk": a.chunk, "top_k": a.top_k, "sim_min": a.sim_min,
                          "hybrid": a.hybrid,
                          "n_queries": n, "n_chunks": n_chunks,
                          "recall@k": round(avg_r, 3), "mrr": round(avg_mrr, 3),
                          "hit_rate": round(hit_rate, 3),
                          "recall_easy": round(easy_r, 3), "recall_hard": round(hard_r, 3),
                          "rows": rows}, ensure_ascii=False, indent=2))
    else:
        mode = "混合检索" if a.hybrid else "纯向量";
        print(f"=== RAG-EVAL（NFR-V-02）：{n} 组查询 × {n_chunks} chunk [{mode}] ===");
        print(f"切块: {a.chunk} 字符 | 阈值: {a.sim_min} | top_k: {a.top_k}");
        print(f"整体 Recall@{a.top_k}: {avg_r:.1%} | MRR: {avg_mrr:.3f} | 命中率: {hit_rate:.1%}");
        print(f"easy Recall: {easy_r:.1%} ({len(easy)} 组) | hard Recall: {hard_r:.1%} ({len(hard)} 组)");
        print("");
        print("逐条（未命中提示）：");
        for r in rows:
            flag = "  <-- 未命中" if not r["hit"] else ""
            print("  [" + r["diff"] + "] recall=" + format(r["recall@k"], ".0%") + " mrr=" + format(r["mrr"], ".2f") + flag + "  " + r["query"]);
    return 0


if __name__ == "__main__":
    sys.exit(main())