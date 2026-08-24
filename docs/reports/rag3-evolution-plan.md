# RAG 3.0 演进方案（Agentic RAG + GraphRAG，评审用设计，2026-08-24）

> **定位**：在已完成 RAG 2.0（NFR-V-01/02/04/05/07/08）基础上，对照行业 RAG 3.0
> （Agentic RAG + GraphRAG）补齐结构性缺口。社区依据：Microsoft GraphRAG
> local_search 混合上下文（社区报告+实体+文本块三通道）、Agentic RAG
> 路由/多步/反射模式（machinelearningmastery/ai-system-design-guide）。
> **纪律**：遵循 NFR 治理验收纪律②——所有能力以当前代码+数据可复现为准，
> 不臆测生产形态；未验证标「未验证」+ 验证路径。
> 状态：评审用设计，未改代码。确认后按「文档先行→代码→测试→门禁→NFR 登记」实施。

## 1. 现状（代码实测，2026-08-24）

| 能力 | 现状 | 缺什么（对照 RAG 3.0） |
|---|---|---|
| 混合检索 | ✅ fuse_scores（V-02） | — |
| 评估集 | ✅ RAG-EVAL（V-01） | — |
| 图（SAME_DEVICE/PAYEE 边+社区） | ✅ fn_fraud_ring/community_detect（G-04） | **检索不看图**（knowledge 内图引用 0 处） |
| LLM 端口 | ✅ LlmClient（qwen3.8-max） | 仅调查假设排序用，检索链路无 LLM |
| rerank | ❌ 0 处 | 2.0 缺口 |
| 查询改写 | ❌ 0 处 | 2.0/3.0 缺口 |
| Agentic 多步/路由/反射 | ❌ 单步函数 | 3.0 缺口 |

## 2. 方案总览（三步，锚定现有业务功能与测试数据）

| NFR | 方案 | 复用的现有资产 | 验证数据 |
|---|---|---|---|
| **NFR-V-09** | GraphRAG 打通：检索时图社区上下文并入 kb_hints | fn_fraud_ring/community_detect（G-04）、SAME_DEVICE/PAYEE 边、kb_hints 管道（investigation L239） | IEEE-CIS train_identity（设备指纹）、Sparkov（SAME_PAYEE） |
| **NFR-V-10** | rerank：检索后 LLM 精排 top-5→top-3 | LlmClient（qwen3.8-max）、RAG-EVAL 评估集 | RAG-EVAL 22 组查询 MRR 基线 0.886 |
| **NFR-V-11** | 查询改写 + 路由：按查询类别走不同检索策略 | LlmClient、_ts_query（V-02 词法路）、RAG-EVAL hard 组 | RAG-EVAL hard 组（11 组语义同义） |

---

## 3. NFR-V-09：GraphRAG 打通（最大缺口，优先）

**目标**：检索命中案件后，图社区上下文（同设备/同收款方团伙）并入提示——
对齐 Microsoft GraphRAG local_search 的「社区报告」通道。

### 3.1 设计（复用现有图资产，零新基础设施）

```text
检索链路扩展（investigation.py L239 kb_hints 处，不新建端点）：
1. search_kb 命中 → 取命中的 case 文档对应 subject_ref
2. fn_fraud_ring(subject, 3) 查社区成员（SQL 已有）
3. 社区成员/边摘要并入 kb_hints：
   "[社区] 同设备关联 5 账户（SAME_DEVICE 边），主收款方集中度 0.8（SAME_PAYEE）"
4. 降级：图查询失败/无社区 → kb_hints 仅文本（与现状一致，不阻断）
```

### 3.2 验收（可复现）
1. 受控案件（合成数据 5 团伙已知）：检索命中团伙案件 → kb_hints 含社区成员数 ≥3
2. RAG-EVAL 不变（检索质量回归无退化）
3. 无图数据（孤立主体）→ kb_hints 无社区段（降级正确）

### 3.3 影响面
- 代码：investigation.py kb_hints 组装扩展（+1 纯函数 build_community_hints 可单测）
- 测试：+3（社区命中/无图降级/回归）；350 例不破坏
- 文档：BA-BR-23 注记、docs/14 RAG 深化节

---

## 4. NFR-V-10：rerank（2.0 级补齐）

**目标**：检索后精排，MRR 提升。对齐社区实践：cross-encoder 精排 vs LLM 精排——
本项目已有 LLM 端口，先 LLM 精排（零新依赖），cross-encoder 为后续评估备选。

### 4.1 设计

```text
rerank_kb(hits, query, top_n=3)：
1. 取 top-5 候选（混合检索输出）
2. LLM 精排：qwen3.8-max 对 (query, title+chunk 摘要) 打分排序（只返回排序，不生成内容）
3. 降级：LLM 不可用 → 保持原序（rerank 是增强，不阻断检索）
4. 输出 top_n 供 ask_kb/调查引用
```

### 4.2 验收（RAG-EVAL 量化）
1. RAG-EVAL hard 组 MRR 提升（基线 0.886 → 目标 ≥0.92，LLM 精排后）
2. 降级路径：无 Key → 原序（MRR 不回退）
3. 350 例不破坏（rerank 是检索后增强，search_kb 契约不变）

---

## 5. NFR-V-11：查询改写 + 路由（Agentic 起步）

**目标**：查询类别路由（法规→词法优先 / 手法→向量 / 团伙→图），改写提升 hard 组召回。

### 5.1 设计

```text
route_query(query)：按关键词类别路由检索策略——
  - 法规条文（"报告义务""KYC"）：词法路加权（w_lex 0.6）
  - 手法（"盗刷""跑分"）：向量路（w_vec 0.8）+ 图社区（V-09）
  - 操作（"怎么冻结""如何回滚"）：词法+向量均衡
rewrite_query(query)：LLM 同义扩展（"卡被异地刷"→"异地盗刷 交易 设备 商户"）；
  失败降级原文（不阻断，与 embedding 降级同哲学）
```

### 5.2 验收（RAG-EVAL hard 组）
1. hard 组 Recall@5 提升（基线 0.955 → 目标 ≥0.98）
2. 改写降级：LLM 不可用 → 原文检索（指标不回退）
3. 路由纯函数单测（3 类路由判定确定性）

---

## 6. 实施顺序与门禁

```text
迭代 5：NFR-V-09 GraphRAG 打通（复用现有图资产，投入产出最高）
  → 文档先行（BA-BR-23/docs-14 同步 + 05 追溯矩阵 R-50）→ 代码 → 测试 → 门禁
迭代 6：NFR-V-10 rerank（LLM 精排，RAG-EVAL MRR 量化）
迭代 7：NFR-V-11 查询路由+改写（hard 组量化）
每步：RAG-EVAL 回归（CI 已有）+ 350 例全绿 + skill_pack_validate。
```

## 7. 决策请求

| 项 | 建议 |
|---|---|
| NFR-V-09 GraphRAG | **实施**（复用 fn_fraud_ring/community_detect，零新基础设施） |
| NFR-V-10 rerank | **实施**（LLM 精排，MRR 量化；cross-encoder 备选评估） |
| NFR-V-11 路由+改写 | 实施（hard 组量化；改写防成本） |
| 社区补充 | 迭代 5 后按 RAG-EVAL 对比评估 cross-encoder rerank 是否引入（不预设） |

确认后按迭代 5 先行实施（GraphRAG 打通，直接复用现有图资产）。