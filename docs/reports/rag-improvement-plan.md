# RAG 体系提升实现方案（评审用设计，2026-08-24）

> **定位**：基于 `docs/reports/rag-maturity-assessment.md` 差距分析（综合 ≈4/10，
> 检索质量 2/10、评估体系 1/10、切块 2/10 为最大短板），按 ROI 排序给出
> **可落地实现方案**。本方案为**评审用设计**，未改任何代码；确认后按
> 「文档先行（BA-BR/SC/DA-T 同步）→ 代码 → 测试 → 门禁」实施。
> 约束：不动既有契约（DA-T-10 kb_embedding 兼容）、不破坏 350 例回归、
> 保持「演示基线确定性 + 合规留痕」既有决策。

## 1. 差距回顾（从评估报告 §2 摘要）

| 维度 | 现状分 | 短板根因 |
|---|---|---|
| 检索质量 | 2/10 | 纯向量，无混合检索/rerank |
| 评估体系 | 1/10 | 单次语义实测，无评估集回归 |
| 切块 | 2/10 | 固定 200 字符，无元数据 |
| 权限感知 | 1/10 | kb_document 无 ACL |
| 上下文组装 | 2/10 | ask_kb 仅返回引用清单 |

## 2. 方案总览（五步，P0→P4 按 ROI 排序）

| 优先级 | 方案 | 解决差距 | 工作量 | 依赖 |
|---|---|---|---|---|
| **P0** | 检索评估集（RAG-EVAL） | 评估体系 1→5 | 小 | 无（先于一切） |
| **P1** | 混合检索（BM25+向量 加权融合） | 检索质量 2→6 | 中 | P0（回归基线） |
| **P2** | chunk 元数据扩展 + 结构化切块 | 切块 2→5 | 中 | P1（同 schema 迁移） |
| **P3** | 语义 embedding 阈值重校准 + 模式感知 | 生产化 | 小 | P0（评估数据） |
| **P4** | 查询改写（同义/扩展）+ 权限感知预留 | 检索质量→7、权限 1→4 | 中 | P1/P2 |

---

## 3. P0：检索评估集（RAG-EVAL，最高 ROI，先行）

**目标**：建立可回归的检索质量基线，任何后续升级（embedding 切换/切块/混合）
均可量化收益/回退，杜绝「凭感觉升级」。

### 3.1 设计

- **位置**：`scripts/rag_eval.py`（独立脚本，脱离 DB——用内存/临时库跑，对齐
  independent_eval.py 的独立评估哲学）；`db/dataset/rag_eval_queries.json` 评估集
- **评估集**：20 组查询（对齐知识库三类 category：case 手法 10 / regulation 5 / runbook 5），
  每组含：query（自然语言提问）、gold_doc_ids（应命中的 doc_id 集合）、难易标记
  （easy：标题词直配 / hard：语义同义，如「卡被异地刷」→ 盗刷手法文档）
- **指标**：Recall@k（k=3/5）、MRR、命中率（≥1 gold 进入 top_k 的比例）
- **运行**：`scripts/rag_eval.py --mode hash|semantic [--chunk 200|500]`——参数化
  embedding 实现与切块大小，输出对比表（升级前后同口径可比）

### 3.2 验收
1. 20 组查询在哈希 embedding + 200 字符切块下跑通，输出 Recall@3/5、MRR
2. 记录基线值（预计 recall@5 0.4-0.6，hard 组更低——诚实基线）
3. 脚本幂等、无 DB 依赖、可 CI 集成（作为 RAG 回归看门狗）

---

## 4. P1：混合检索（BM25 + 向量加权融合）

**目标**：专有名词/精确匹配（案件号、法规条文号）由 BM25 捕获，语义由向量捕获，
加权融合弥补纯向量在精确场景的掉点。pgvector 已就位，补全文索引即可（无新依赖）。

### 4.1 Schema（db/init 幂等迁移，不破坏既有表）

```sql
-- 06-closedloop-fix 风格幂等迁移（新卷旧卷双写一致）
ALTER TABLE kb_embedding ADD COLUMN IF NOT EXISTS chunk_text_ts tsvector;
CREATE INDEX IF NOT EXISTS idx_kb_chunk_ts ON kb_embedding
  USING GIN (chunk_text_ts);
-- 发布向量化时同步：chunk_text_ts = to_tsvector(chinese, text)
-- chinese 配置：PG 内置 zhparser/simple 选型（simple 免插件，先 simple 保演示基线）
```

### 4.2 检索逻辑（search_kb 扩展，契约兼容）

```text
1. 向量路：既有 cosine（<=>）不变 → v_score
2. 词法路：to_tsquery(query 分词) 匹配 chunk_text_ts → bm25_score（ts_rank_cd）
3. 融合：final = w_vec * v_score + w_lex * bm25_score（w_vec=0.7/w_lex=0.3 初始，热配键）
4. top_k 合并去重（同 doc 取 max）；阈值过滤沿用 SIMILARITY_MIN（P3 重校准）
```

### 4.3 影响面
- 代码：knowledge.py search_kb 改双路 + 融合（新增纯函数 `fuse_scores` 可单测）
- 热配置：nacos THRESHOLDS 增 `rag-hybrid-w-vec`(0.7) / `rag-hybrid-w-lex`(0.3)
- 测试：test_knowledge +4（融合优先级/词法独中/向量独中/双路合并去重）；350 例不破坏
- 文档：DA-T-10 字典补 chunk_text_ts 列、08 字典、SC-05 场景补混合检索语义

### 4.4 验收
1. RAG-EVAL 在混合检索下 Recall@5 ≥ 纯向量基线 +10%（P0 量化）
2. 精确查询（如「API-W-27 权限」）词法路命中优先；语义查询向量路命中优先
3. 350 例全绿（search_kb 契约不变）

---

## 5. P2：chunk 元数据扩展 + 结构化切块

**目标**：chunk 级溯源（来源/分类/时间）+ 语义感知切块（段落/标题边界），
支撑过滤检索与引用定位（差距 3）。

### 5.1 Schema

```sql
ALTER TABLE kb_embedding ADD COLUMN IF NOT EXISTS
  src_category varchar(12),        -- 冗余 kb_document.category（过滤用）
ALTER TABLE kb_embedding ADD COLUMN IF NOT EXISTS
  src_title    varchar(200);       -- 冗余标题（溯源展示）
-- 既有 published-only 过滤保留；检索可加 WHERE src_category = $ 过滤
```

### 5.2 切块升级（chunk_text → chunk_structured）

```text
- 段落优先：按换行/标题（##/###）分块，块长 >600 再按句（。！？）切
- 标题前缀注入：每块前缀「[title] 段落主题」提升块级语义（业界 chunk 工程实践）
- 兼容：chunk_text 保留为纯函数单测目标；生产走 chunk_structured
```

### 5.3 影响面
- 代码：knowledge.py 增 chunk_structured（纯函数）+ _vectorize 写入元数据列
- 迁移：既有已发布条目重向量化（幂等 ON CONFLICT DO NOTHING 需改 UPDATE 或重建）——
  方案：新增 `--reindex` 脚本参数，逐 doc 重切重写（保留 doc_id 不变）
- 测试：chunk_structured 单测（标题注入/长文句切/短文保底）；350 例不破坏
- 文档：DA-T-10 字典补 2 列、08 字典同步

### 5.4 验收
1. RAG-EVAL hard 组 Recall@5 提升（标题注入 + 段落语义）≥ +5%
2. 检索返回含 src_category/src_title（引用展示可溯源）
3. 既有条目 --reindex 后 doc_id 不变、引用计数不重置

---

## 6. P3：语义 embedding 阈值重校准 + 模式感知

**目标**：消除「哈希校准阈值 0.22 在语义 embedding 下失效」的生产化隐患（差距 9）。

### 6.1 设计
- **双阈值**：SIMILARITY_MIN 按 embedding 模式取——hash 0.22（现状）、semantic 0.55
  （语义余弦同主题实测 0.84、异主题 0.59，0.55 为分隔线；P0 评估集实证校准）
- **模式感知**：search_kb 内部按实际使用的 embedder 类型选阈值（DashScope
  vs Hash——经 embedder 实例标记，不做字符串探测）；降级切换自动跟随
- **配置**：热配键 `rag-sim-min-hash`(0.22) / `rag-sim-min-semantic`(0.55)

### 6.2 影响面
- 代码：knowledge.py SIMILARITY_MIN 改参数化（keyword 缺省参保单测兼容，SC-06 模式）
- 测试：+2（hash 阈值 / semantic 阈值各自生效）；350 例不破坏
- 文档：BA-BR-23 注记、docs/01 检测信号章节无涉

### 6.3 验收
1. P0 评估集 semantic 模式 Recall@5 ≥ hash 模式（语义 embedding 价值实证）
2. 语义模式下降级哈希后阈值自动切回 0.22（降级不误召回）

---

## 7. P4：查询改写 + 权限感知预留

**目标**：同义/扩展提升召回（差距 4）+ 多租户合规预留（差距 5）。

### 7.1 查询改写（可选，依赖 LLM 可用性）
- LlmClient 已有 chat 能力（qwen3.8-max）：query → 同义扩展（「卡被异地刷」→
  「盗刷 异地 交易 设备」），改写失败降级原文（不阻断，与 embedding 降级同哲学）
- 仅在 RAG-EVAL hard 组验证收益后启用（防无谓 LLM 调用成本）

### 7.2 权限感知（预留，不实现采集）
- kb_document 增 `acl_roles varchar(32)[]`（默认 NULL=全员可见，SC-05 语义不变）；
- 检索 WHERE 过滤：acl_roles IS NULL OR acl_roles && 当前角色；
- 合规约束：regulation 类默认全员（审计员必见），runbook 可限定角色——
  与 BA-BR-27 角色门控同源（api_guards PATH_ROLE_RULES）

### 7.3 影响面
- 代码：knowledge.py 查询改写（LlmClient 已有）+ search_kb acl 参数（缺省 NULL 兼容）
- 测试：+3（改写降级/ACL 全员可见/ACL 限定角色）；350 例不破坏
- 文档：BA-BR-23 补查询改写注记、DA-T-09 字典补 acl_roles 列

---

## 8. 实施顺序与门禁

```text
P0（评估集）→ 提交（基线）→ P1（混合检索）→ 提交 → P2（切块+元数据）→ 提交
→ P3（阈值）→ 提交 → P4（改写+ACL）→ 提交
每步：文档先行（BA-BR/SC/DA-T 同步 + 05 追溯矩阵 R-49 续接）→ 代码 → 测试 →
skill_pack_validate + 全量回归门禁 → 05 留痕。P0 先行独立提交（无代码风险）。
```

## 9. 决策请求

| 优先级 | 方案 | 建议 |
|---|---|---|
| P0 | RAG-EVAL 评估集 | **立即实施**（独立脚本，零业务风险） |
| P1 | 混合检索 | **实施**（无新依赖，SQL 级） |
| P2 | 切块+元数据 | 实施（含 --reindex 迁移） |
| P3 | 阈值重校准 | **实施**（生产化必需） |
| P4a | 查询改写 | 评估集验证后决定（防成本） |
| P4b | 权限感知 | 预留（多租户需求出现时启用） |

确认后按 P0 先行实施（可立即开始，不影响现有代码）。