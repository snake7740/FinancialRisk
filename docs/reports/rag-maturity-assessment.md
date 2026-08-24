# RAG 成熟度评估（TradeGuard 现状 vs 企业级，2026-08-24）

> **定位**：`nfr-graph-vector-rag.md`（NFR 总纲）与 `rag-improvement-plan.md`（P0-P4 方案）
> 的评估证据基础。本文档只陈述**现状事实与差距**，不提供修复方案（方案见前两者）。
> 依据：代码实测（2026-08-24）+ 行业对标（Milvus/pgvector 最佳实践/OpenAI RAG/Neo4j）。
>
> **RAG-EVAL 基线（NFR-V-01，2026-08-24 `scripts/rag_eval.py`）**：22 组查询 × 10 chunk，
> 哈希 embedding + 200 字符切块：**Recall@5 0.886 / MRR 0.886 / 命中率 0.909**
> （easy 0.818 / hard 0.955）——两处 easy 未命中为哈希同义短查询极限。
>
> **混合检索实证（NFR-V-02，同日 `--hybrid`）**：向量+词法 fuse_scores（0.7/0.3）
> **Recall@5 1.000 / MRR 0.977 / 命中率 1.000**（easy/hard 均 100%）——原漏检 2 处 easy
> 全命中，满足验收「≥纯向量 +10%」（实增 +11.4pp）。

## 1. RAG 技术组成（代码实测）

| 层 | 实现 | 位置 |
|---|---|---|
| 存储 | pgvector HNSW（vector(1024) + vector_cosine_ops） | db/init/01-schema.sql L154-190 |
| 切块 | 固定 200 字符（chunk_text），无重叠/无语义切分 | knowledge.py L23, L56-59 |
| Embedding | 双实现：哈希 baseline（字符三元组→1024 维 L2）+ DashScope text-embedding-v3（降级链） | llm_adapters.py L68-166 |
| 检索 | 纯向量余弦（<=>），SIMILARITY_MIN=0.22 阈值，top_k=5 | knowledge.py L118-143 |
| 检索质量 | 无 rerank、无 BM25/稀疏检索、无混合检索 | 全仓检索 0 命中 |
| 引用纪律 | 命中才引用、未命中显式声明（BA-BR-23）、审计留痕 | knowledge.py L146-167 |
| 知识治理 | 人工发布门控（DA-INV-06 双守护）、E1 新陈代谢（cite_count/hit_correct→effectiveness→降级） | knowledge.py L30-35, L180-203 |
| 业务接入 | 调查规划 kb_hints 预检 + 假设定性反哺 + B 端问答（API-W-27） | investigation.py L230-247, L303-304 |
| 评估 | 单次语义实测（cos 0.837 vs 0.592）；无系统化检索评估集 | 05 追溯矩阵 R-40 |

## 2. 差距分级（距成熟企业级 RAG）

### 🔴 关键差距（决定可用性）

| # | 差距 | 现状 | 企业级要求 | 对应 NFR |
|---|---|---|---|---|
| 1 | 检索质量单一化 | 纯向量，无混合检索/rerank | 混合检索（BM25+向量）+ rerank 是业界基线 | NFR-V-02 |
| 2 | 无检索评估体系 | 单次语义实测，无评估集/指标 | 评估集持续回归（Recall@k/MRR/NDCG） | NFR-V-01 |
| 3 | 切块策略原始 | 固定 200 字符，无重叠/结构化感知 | 语义切块 + 元数据（来源/时间/权限/分类） | NFR-V-05 |
| 4 | 无查询改写/扩展 | query 原文直接 embed | query rewrite/HyDE/查询扩展 | NFR-V-02（P4a） |

### 🟡 重要差距（影响生产化）

| # | 差距 | 现状 | 对应 NFR |
|---|---|---|---|
| 5 | 无权限感知检索 | kb_document 无 ACL | NFR-V-07 |
| 6 | 无上下文组装管线 | ask_kb 只返回引用清单，无 prompt 组装/窗口管理 | NFR-V-02 |
| 7 | 无持续更新管线 | 知识代谢靠人工反馈，无自动增量索引 | NFR-V-03（发布即索引已具备） |
| 8 | embedding 降级无感知 | 语义失败静默降级哈希，检索方不知模式 | NFR-V-04/08 |
| 9 | 阈值硬编码风险 | SIMILARITY_MIN=0.22 按哈希校准，语义模式未重校准 | NFR-V-04 |

### 🟢 已具备（高于一般起步项目）

- 端口抽象（EmbeddingProvider/HypothesisRanker，可插拔）+ 确定性降级链
- 引用纪律（BA-BR-23 防幻觉、未命中显式声明）+ 全链路审计留痕
- 知识治理（人工发布双守护 + E1 新陈代谢闭环）
- pgvector HNSW 生产级存储 + 发布即索引（NFR-V-03 ✅）

## 3. 量化定位

```text
成熟度刻度：0=无 → 3=起步 → 5=可用 → 7=生产级 → 10=企业级前沿

存储/索引        7（pgvector HNSW）
Embedding 抽象   6（端口+双实现+降级）
检索质量         2（纯向量、无 rerank/混合）
切块             2（固定长度）
引用/防幻觉      7（BA-BR-23+审计）
知识治理/反馈    6（人工门控+新陈代谢）
评估体系         1（单次实测）
权限/多租户      1（无 ACL）
上下文组装       2（无 prompt 管线）
持续更新         2（无自动同步）

综合 ≈ 4/10 —— 超过「起步/可用」边界，未达「生产级」
```

## 4. 差距根因（范围决策而非缺陷）

项目 RAG 定位是**调查辅助线索**（kb_hints 预检 + 定性反哺 + B 端问答），非核心决策链路；
docs/13 明确 G3-1（审计摘要生成）待排期，RAG 深化（rerank/混合/评估）未列入 G 批次。
**当前实现正确服务了「演示基线确定性 + 合规留痕」约束**——差距属**未投资**而非**缺陷**。

## 5. 与总纲/方案的引用关系

- **本文档**：评估证据（现状 + 差距分级 + 量化定位）
- `nfr-graph-vector-rag.md`：权威 NFR 总纲（差距 → NFR 编号 + 迭代路线）
- `rag-improvement-plan.md`：RAG 域提升详细设计（P0-P4 实现步骤）
- `signal-blindness-fix-plan.md`：检测内核 F8-F12 修复（已采纳实施，独立于 RAG）