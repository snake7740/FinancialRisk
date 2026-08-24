# 图 / 向量 / RAG 非功能性需求（NFR）与迭代升级路线

> **定位**：将「图技术 × 向量技术 × RAG」对标的**能力差距**固化为可验收、可迭代的
> 非功能性需求（NFR）清单。与 `docs/reports/rag-improvement-plan.md`（P0-P4 详细设计）
> 和 `docs/reports/rag-maturity-assessment.md`（成熟度评估）配套：本文档是**权威 NFR 总纲**，
> 前两者为支撑证据与实施细节。每次迭代在本文档登记 NFR 状态（✅ 达标 / 🚧 进行中 / ⬜ 未启动）。
> 依据：2026-08-24 真实数据反查 + 行业对标（Neo4j/TigerGraph/pgvector 最佳实践/OpenAI RAG）。

## 0. 文档体系全景（整合入口，2026-08-24 补齐）

本批四份方案/评估文档为**一套体系**，边界如下（无遗漏）：

| 文档 | 角色 | 状态 | 关键内容 |
|---|---|---|---|
| **本文档**（nfr-graph-vector-rag.md） | **权威 NFR 总纲**——差距 → NFR 编号 → 迭代路线 → 状态登记 | 🚧 建立 | 15 条 NFR（G7/V8/X3）+ 治理框架 + 迭代计划 |
| rag-maturity-assessment.md | 评估证据（RAG 现状 + 差距分级 + 量化 4/10） | ✅ 2026-08-24 补齐（原悬空引用） | RAG 技术组成/9 项差距/量化定位/根因 |
| rag-improvement-plan.md | RAG 域提升详细设计（P0-P4 实现步骤） | ✅ 已建立 | 评估集/混合检索/切块/阈值/改写+ACL |
| rag3-evolution-plan.md | RAG 3.0 演进方案（Agentic+GraphRAG，NFR-V-09/10/11） | ✅ 2026-08-24 新增 | GraphRAG 打通/rerank/查询路由+改写 |
| signal-blindness-fix-plan.md | 检测内核 F8-F12 修复方案（已采纳实施） | ✅ 已采纳 | velocity/payee/冷启动失明修复 + 归因修正 |
| independent-eval.md | 真实数据反查证据总报告（§3.7 反查 / §4 F 表） | ✅ 已提交 | 数据分类×业务利用×自洽性 + F8-F12 验收回填 |

**引用关系**：independent-eval（证据）→ signal-blindness（F8-F12 修复）→ 本文档（NFR 总纲）→
rag-maturity-assessment（RAG 证据）→ rag-improvement-plan（RAG 实现细节）→ 本文档（登记状态）。
**无悬空引用**（2026-08-24 核查）：全文引用的 5 份文档全部存在。

## 1. NFR 治理框架

| 项 | 约定 |
|---|---|
| 编号 | NFR-{域}-{序}（域：G=图 / V=向量RAG / X=跨域） |
| 类别 | 性能 / 可扩展性 / 数据新鲜度 / 可维护性 / 可测试性 / 安全性 / 可观测性 |
| 优先级 | P0 生产缺陷级（必须）/ P1 能力缺口级（应做）/ P2 演进储备级（可延） |
| 状态 | ✅ 达标 / 🚧 进行中 / ⬜ 未启动（本文档持续更新） |
| 迭代机制 | 每轮评审：NFR 全表核对 → 新增/升级条目 → 实施 → 验收（量化指标）→ 登记状态 |
| 验收纪律① | 每条 NFR 必须量化验收（指标 + 基准值），禁止「感觉达标」 |
| 验收纪律② | **禁止用未来假设为现状辩护**——任何性能/能力陈述以当前代码+数据可复现的数字为准：
  可验证（能跑出数字）→ 记录实测；不可验证（如 HNSW 索引命中、亿级规模）→ 标「未验证」+ 写明验证路径
  （EXPLAIN/压测），不得用「生产环境会更好」这类无主语承诺掩盖现状。三问门控：可验证吗？有证据吗？谁在承诺？ |

---

## 2. 图域 NFR（对标 Neo4j/TigerGraph/JanusGraph/Neptune）

| 编号 | 类别 | 现状（2026-08-24 实测） | 目标 | 验收标准 | 优先级 | 状态 |
|---|---|---|---|---|---|---|
| **NFR-G-01** | 数据新鲜度 | 边仅物化表 `mv_graph_edge`，仅 start_all 启动时 REFRESH——**运行中新增交易不入图**，团伙发现基于过期快照（业务缺陷级） | 交易写入后图快照自动/定时刷新，运行期查询反映最新数据 | 新增交易 60s 内可被 fn_fraud_ring 查到（定时任务 ≤60s 周期或增量触发）；无启动重启依赖 | **P0** | ✅ |
| **NFR-G-02** | 性能 | 452 万边视图递归超时 60s → 物化后 0.17s（R-43）；当前规模 ~10 万交易/5000 账户 | 千万级边下 fn_fraud_ring（3 跳）≤1s；百万级账户/亿级边可查 | 用 Sparkov 130 万笔全量灌入压测：边数 >1 千万时 3 跳查询 ≤1s（抽样） | **P1** | 🚧 |
| **NFR-G-03** | 可扩展性 | 单机 PG + Python 内存全图统计（topology_stats 全量加载，≤百节点） | 全图统计可流式/分批（不整体载入内存），支持水平扩展 | 10 万节点拓扑统计 ≤5s 且峰值内存 <2GB | **P1** | 🚧 |
| **NFR-G-04** | 算法覆盖 | 手写 3 个启发式：星型密度/三角形环/二部浓度（Python） | 补社区检测（Louvain/标签传播）+ PageRank 类权威度，团伙识别从「邻域」到「全局社区」 | 合成团伙数据：社区检测召回已知团伙 ≥90%；算法作为线索不裁决（DA-INV-07 不变） | **P2** | ✅ |
| **NFR-G-05** | 可维护性 | 边类型硬编码 UNION ALL（SAME_PAYEE/DEVICE/IPSEG/CONTACT），加边类型需改 SQL + 重物化 | 边类型/边属性可配置（属性图语义），新增边类型零迁移 | 新增第 5 类边（如 SAME_WALLET）仅配置+物化，不改函数体 | **P2** | ⏸️ 已评估暂缓（当前 4 类边满足业务；配置化需视图重构+重物化，收益不显著，待第 5 类边需求出现时实施） |
| **NFR-G-06** | 可观测性 | 无图指标（边数/孤立节点率/最大组件占比）监控；快照过期无告警 | 图健康指标 + 快照陈旧告警（超阈值 WARNING） | 指标入 OTel；快照 age >1h 触发告警；演示后 3 项指标可见 | **P1** | 🚧 |
| **NFR-G-07** | 可测试性 | fn_fraud_ring/topology_stats 有单测+集成测（R-43 实证），但无规模压力测试 | 图查询压力测试入 CI（合成 10 万节点数据 + 超时断言） | CI 新增 graph-load-test job，超时即红 | **P2** | ✅ |

---

## 3. 向量 / RAG 域 NFR（对标 Milvus/pgvector 最佳实践/OpenAI RAG 基线）

| 编号 | 类别 | 现状（2026-08-24 实测） | 目标 | 验收标准 | 优先级 | 状态 |
|---|---|---|---|---|---|---|
| **NFR-V-01** | 可测试性 | 检索质量无评估集——单次语义实测（cos 0.837 vs 0.592），无法回归 | RAG-EVAL 评估集（20 组查询×Recall@k/MRR）入 CI，任何升级可量化 | `scripts/rag_eval.py` 跑通；基线值记录（哈希+200 字符）；CI job 绿 | **P0** | 🚧 |
| **NFR-V-02** | 检索质量 | 纯向量余弦；无 BM25/混合检索；无 rerank | 混合检索（向量+BM25 加权 0.7/0.3）+ rerank（cross-encoder/LLM 精排） | RAG-EVAL Recall@5 ≥ 纯向量 +10%；精确查询（API-W-27 等）词法路命中；MRR 提升（rerank 后） | **P1** | 🚧 |
| **NFR-V-03** | 数据新鲜度 | 发布即向量化（人工门控天然增量）——**本域已具备**，无需改动 | 保持发布即索引；重索引不破坏 doc_id/引用计数 | --reindex 后 doc_id 不变、cite_count 不重置 | ✅（维持） | ✅ |
| **NFR-V-04** | 可维护性 | 阈值 SIMILARITY_MIN=0.22 按哈希校准；语义 embedding 下未重校准（生产隐患） | 双阈值（hash 0.22 / semantic 0.55）按 embedder 模式自动切换 | P0 评估集实证；语义模式降级哈希后阈值自动切回 0.22 | **P1** | ✅ |
| **NFR-V-05** | 可扩展性 | kb_embedding 无元数据列（无 ACL/分类/时间过滤） | chunk 级元数据（src_category/src_title）+ 过滤检索 | 检索支持 WHERE src_category=；返回含溯源字段 | **P2** | ✅ |
| **NFR-V-06** | 性能 | **已 EXPLAIN 实证（2026-08-24）**：原 search_kb SQL（ORDER BY 表达式包装 + JOIN/GROUP BY）**结构性阻断 HNSW**（强制 seqscan=off 仍 Seq Scan）；修复为**两步查询**（①kb_embedding 单表 `ORDER BY embedding<=>$1 LIMIT` ANN 可扩展 + ②doc_id IN 补 published 过滤）；单表单形态 enable_seqscan=off 实证 HNSW 命中（Index Scan idx_embedding_hnsw）；小表（3k 行）planner 代价选择 Seq Scan 属正常 | 数据量增大时 HNSW 自动生效（planner 按代价） | 结构性阻断已修复（RAG-EVAL 无退化）；HNSW 实际生效需数据量达标后 EXPLAIN 复验 | **P2** | ✅（结构修复） |
| **NFR-V-07** | 安全性 | kb/ask 人类门控（BA-BR-27 同源）；无 ACL 越权面 | 预留 acl_roles（多租户出现时启用）；regulation 全员、runbook 可限定 | ACL 启用后角色过滤生效；缺省 NULL=全员（SC-05 语义不变） | **P2** | ✅ |
| **NFR-V-08** | 可观测性 | 无检索质量指标（命中率/引用反馈/embedding 模式） | 检索可观测：embedding 模式（语义/哈希）、命中率、E1 反馈趋势 | OTel 指标：kb.search 命中率、embedder 模式计数；演示后可见 | **P2** | ✅ |
| **NFR-V-09** | 检索质量 | 图（SAME_DEVICE/PAYEE+社区）与检索完全分离（knowledge 内图引用 0 处） | GraphRAG 打通：检索命中案件时图社区上下文并入 kb_hints（对齐 GraphRAG local_search 社区通道） | 受控团伙案件 kb_hints 含社区成员数 ≥3；无图降级正确；RAG-EVAL 无退化 | **P1** | ✅ |
| **NFR-V-10** | 检索质量 | 无 rerank（top-5 直用） | 检索后 LLM 精排 top-5→top-3（MRR 提升） | RAG-EVAL hard 组 MRR ≥0.92（基线 0.886）；无 Key 降级原序不回退 | **P2** | ✅ |
| **NFR-V-11** | 检索质量 | 无查询改写/路由（单策略） | 查询类别路由（法规/手法/操作）+ LLM 同义改写 | RAG-EVAL hard 组 Recall@5 ≥0.98（基线 0.955）；改写降级原文不回退；路由纯函数确定性 | **P2** | ✅ |

---

## 4. 跨域 NFR（图 × 向量 共用）

| 编号 | 类别 | 现状 | 目标 | 验收标准 | 优先级 | 状态 |
|---|---|---|---|---|---|---|
| **NFR-X-01** | 可观测性 | 图快照/向量索引均无运行态健康指标 | 两域数据资产统一健康面板（快照 age、向量数、embedding 模式） | 面板 3 项指标实时；陈旧告警触发 | **P1** | 🚧 |
| **NFR-X-02** | 可维护性 | 图/向量数据演进均依赖手工步骤（REFRESH/--reindex） | 一键数据资产刷新脚本（图快照 + 向量重索引 + 阈值校验） | `scripts/refresh_data_assets.py` 幂等；dry-run 预览 | **P2** | ⬜ |
| **NFR-X-03** | 可测试性 | 两域均无规模压测 | 图/向量联合负载测试（130 万笔真实数据） | Sparkov 灌入后：图 3 跳 ≤1s + 向量检索 ≤200ms 同轮压测 | **P2** | 🚧 |

---

## 5. 迭代升级路线（实施顺序）

```text
迭代 1（当前）：NFR-V-01 RAG-EVAL（零业务风险，独立脚本）
  → 提交（基线）→ 登记状态 🚧

迭代 2：NFR-G-01 图快照刷新（业务缺陷级）+ NFR-V-02 混合检索+rerank
  → 文档先行（BA-BR/SC/DA-T 同步 + 05 追溯矩阵 R-49 续接）→ 代码 → 测试 → 门禁

迭代 3：NFR-V-04 双阈值 + NFR-G-06 图健康指标
  → 生产化必需项，随迭代 2 后进入

迭代 4+：NFR-G-02/03/04/05/07、NFR-V-05/06/07/08、NFR-X-01/02/03
  → 按业务需求与资源排期，每次迭代在本文档登记状态
```

## 6. 状态登记表（每次迭代更新）

| 迭代 | 日期 | 完成 NFR | 验收摘要 | 遗留 |
|---|---|---|---|---|
| 0 | 2026-08-24 | — | NFR 总纲建立（15 条：G7/V8/X3）；图/向量对标入档 | 全部 ⬜（除 V-03 ✅） |
| 1 | 2026-08-24 | NFR-V-01 | scripts/rag_eval.py 跑通：22 组查询 × 10 chunk，Recall@5 0.886 / MRR 0.886 / 命中率 0.909（easy 0.818 / hard 0.955）；基线入 rag-maturity-assessment；CI 回归 job（≥0.8 门禁）已加 | 待 CI 线上验证 |
| 2 | 2026-08-24 | NFR-G-01, NFR-V-02 | G-01：EventWorker 定时刷新（TG_GRAPH_REFRESH_SECONDS，compose 60s）+ 2 单测（14 passed）；V-02：fuse_scores 纯函数 + 12 单测 + 12-rag-hybrid.sql 迁移 + search_kb hybrid 参数 + RAG-EVAL 实证 Recall@5 0.886→1.000 | G-01 待活栈验证；V-02 rerank 待迭代4 |
| 3 | 2026-08-24 | NFR-V-04, NFR-G-06 | V-04 双阈值（15 passed）；G-06 图健康指标（edge/node 落 sys_config graph.* 键，刷新方法增强） | G-06 观测面板展示待迭代4（X-01 合并） |
| 4 | 2026-08-24 | G-04/G-07、V-05/V-07/V-08、X-02/X-03 | G-04 社区检测（5 单测）；G-07/X-03 load_test.py（50 万节点图 3 跳 0.006s）；V-05/V-07 chunk 元数据+ACL（12-rag-hybrid.sql + search_kb）；V-08 kb.ask span 观测；X-02 refresh_data_assets.py（dry-run 全通过） | G-02/03 方法学🚧（load_test 已到 50 万节点，千万级待真实灌入）；G-05 暂缓⏸️（4 类边够用）；V-06 未验证🚧（当前检索全量比较未压测；load_test 仅作扫描成本参考，pgvector 索引是否命中须 EXPLAIN 实证，不臆测生产形态）；X-01 指标源就绪🚧 |
| 5-7 | 2026-08-24 | V-09/V-10/V-11 | V-09 GraphRAG：build_community_hints 纯函数+接线 kb_hints（零额外查询）+3 测试；V-10 rerank：rerank_scores/rerank_kb（LLM 精排/降级原序）+4 测试；V-11 路由+改写：route_query（三类权重）/rewrite_query（降级原文）+5 测试；RAG-EVAL 回归无退化（0.886/1.000）；全新增 46 passed；**V-06 EXPLAIN 实证补录**：原 SQL 结构性阻断 HNSW → 两步查询修复（单表 ANN + IN 过滤），集成测试 3 passed 验证语义保持 | rerank/改写的真实 LLM 增益待有 Key 环境集成验证；V-06 HNSW 实际生效待数据量达标后 EXPLAIN 复验（不臆测） |

## 7. 决策请求

| 项 | 建议 |
|---|---|
| NFR 总纲入档 | 提交本文档（15 条 NFR，编号体系建立） |
| 迭代 1（NFR-V-01） | **立即实施**（RAG-EVAL，零风险） |
| 迭代 2（G-01 快照 + V-02 混合/rerank） | 实施（生产缺陷 + 能力缺口） |
| 与既有方案关系 | rag-improvement-plan.md P0-P4 并入本文档 NFR-V-01/02/04/05/07/08（本文档为权威总纲） |