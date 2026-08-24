# 检测信号失明修复方案（F8-F12，2026-08-24）

> **定位**：`docs/reports/independent-eval.md` §3.7 真实数据反查暴露的检测内核结构性缺陷——
> velocity / payee_concentration 信号在真实卡欺诈分布上结构性失明，有效信号仅
> large_amount（相对基线偏离）+ 外部源 + fail-closed。
> 状态：**已采纳实施并验收达成**（F8 A+B、F10 A、F11 A、F9 执行，2026-08）——F8 velocity 贡献 ≤ large_amount
> （单测 burst 22 ≤ large 32）、F10 Sparkov payee 触发 37 例全欺诈（Lift 20.01x）、F11 额度线/兜底两路径单测全绿、
> F9 归因一致；全量口径见 independent-eval §3.7 修复实施注记与 §4 F 表。本文档保留为**方案决策留痕**（决策依据/选项/验收标准），

> 代码实现以 `services/web-api/app/skills/aggregation.py` 为准。


## 1. 证据回顾（三路真实数据交叉，§3.7）

| 信号 | 权重/bonus | Sparkov（130万笔） | IEEE（59万真实电商） | 结论 |
|---|---|---|---|---|
| velocity_burst | tx 0.4 + 30 | 0/959 卡达标 | 2/6,083 卡达标（欺诈 1h 最大 7 笔） | **结构性失明** |
| payee_concentration | 0.25 + 20 | 同收款方 24h 最大 2 笔 < 阈值 5 | — | **0% 触发** |
| large_amount | 0.4 + 20 | 欺诈/自身 p95 中位 2.29x、≥3x 占 41.7% | IEEE max 5,420 | **有效（70.3% 召回主贡献）** |
| LARGE_AMOUNT_COLD_MIN=50000 | 冷启动 | 全数据集 max <5 万 | 同左 | **死路径** |

**根因链**：合成数据（generate.py）刻意构造 12-15 笔/小时欺诈簇 + 8 笔同收款方
「确保」velocity/payee 触发（注释自认）→ 内核按合成分布校准 → 真实分布失明被掩盖。
修复后 F7（strong_external_signal）已闭环外部源；本方案处理剩余 tx 信号。

## 2. 逐项方案

### F8/F12：velocity 信号失明（核心）

**问题**：BA-BR-14 频次特征（权重 0.4 + bonus 30，全内核最大单一信号）在卡欺诈
（Sparkov/IEEE）上从未触发；per-card 个性化基线修复实证也无效（欺诈日频率 q0.5=1.0x
与日常无差异，召回 6.9%）——**卡欺诈本质靠金额偏离，不靠频次爆发**。

**选项**：
- **A. 降权保结构**（推荐）：保留 velocity 计算与字段（DA-T-04 velocity_json 契约不动），
  bonus 30 → 10（热配键 br-14-velocity-bonus），SOURCE_WEIGHTS tx 0.4 → 0.2；
  SC-11 场景语义改为「频次特征存在性与参与评分」，不再声明其主导地位。
  影响：3 个单测断言（test_aggregation L50/51/54 bonus 值、L158 双分差、L190 常量）、
  SC-11 文档表述、合成数据欺诈簇可保留（仍触发，但不再独占评分）。
- **B. 场景分流**：velocity 仅在高频通道（transfer/ATM 快进快出）计算 bonus，CNP/POS 不计。
  依据：PaySim 余额操纵型欺诈有频次特征，卡欺诈没有——按通道分流比全局降权更精准。
  影响：新增通道条件分支（aggregation _run 或 compute_velocity 参数化）、
  mcp-external pyod stat 源无冲突；测试需补通道参数化用例。
- **C. 保留现状**：接受失明（velocity 对账户盗用/跑分场景仍有价值，卡欺诈靠 large_amount），
  仅在报告披露。风险：BA-KPI-02 召回≥85% 在当前信号集更不可达。

**采纳**：A+B 组合——全局降权（A 保结构）+ 高频通道分流 bonus（B 保价值），
两处热配键（br-14-velocity-bonus=10、br-14-velocity-bonus-transfer=30）。已实施（2026-08）。

### F10：payee_concentration 0% 触发

**问题**：24h 同收款方 ≥5 笔阈值在 Sparkov 不可达（最大 2 笔），合成数据 8 笔系构造。

**选项**：
- **A. 阈值相对化**（推荐）：从绝对计数改为相对主体基线——同收款方笔数 ≥ max(2, 主体日常收款方频次×2)。
  依据：卡欺诈单卡日常 1-2 笔/天，同收款方 2 笔即显著；团伙洗钱（B1 归集）场景收款方集中度更高。
  影响：build_payee_conc_signal 需主体收款方基线（DA-T-14 扩展或从流水内估算）、
  热配键 br-payee-conc-count 语义变更、test_aggregation payee 用例（+参数化）。
- **B. 阈值下调**：绝对 5 → 2（热配改值即可）。简单，但跨分布仍不可靠（PaySim 域无收款方概念）。
- **C. 保持**：payee_conc 定位为「团伙归集线索」不进评分（对齐 BA-BR-16 图线索精神），
  从 score_signals 移除 bonus，仅调查阶段使用。最小改动，但信号价值降级。

**采纳**：A（相对化）为主——同收款方笔数 ≥ max(2, 主体日常收款方频次×2)，无基线回落绝对计数；C 为兜底讨论。已实施（2026-08）。

### F11：LARGE_AMOUNT_COLD_MIN=50000 死路径

**问题**：冷启动高安全网（单笔 ≥5 万）在五个真实数据集金额 max 全 <5 万（IEEE 5,420 /
Sparkov 10,881），卡支付域永不触发；PaySim 46% 触发系余额操纵域（跨域不可用）。

**选项**：
- **A. 相对额度线**（推荐）：冷启动下限改为「主体授信额度的一定比例」（如 ≥个人额度 50%），
  额度取自 account 相关字段或 DA-T-01 扩展；无额度数据回落绝对下限
  （降至 10000，热配 br-large-amount-cold-min 语义改为「无额度兜底」）。
  依据：卡欺诈单笔偏离是相对的（q0.5=2.29x），绝对额度线应反映个人支付能力。
- **B. 绝对下调**：50000 → 10000（IEEE max 5,420 仍不可达，Sparkov max 10,881 临界）。
  简单但 IEEE 域仍失明。
- **C. 移除冷启动**：仅相对 p95×3，冷启动（无基线）不判大额。违反「单笔欺诈盲区」修复初衷（F5）。

**采纳**：A（相对额度线——单笔 ≥个人额度 50% 触发冷启动 + 无额度绝对兜底 10000）。已实施（2026-08）。

### F9：报告口径误导（文档修正，非代码）

**问题**：§3.4 将 70.3% 召回表述为「主体级 velocity/基线/大额/收款方信号有效」，
实为 large_amount 单一贡献（velocity/payee 均未触发）。

**修正**：§3.4 结论段改为「召回主要由 large_amount（相对基线偏离）贡献；
velocity/payee_concentration 在 Sparkov 分布未触发（阈值不可达），见 §3.7」。
同时 §2 评估装置清单补 IEEE/UCI/CFPB 三个新数据源。

## 3. 影响面清单（全部方案共通）

| 面 | 涉及 | 工作量 |
|---|---|---|
| 代码 | aggregation.py（bonus/权重/阈值/通道分支）、compute_velocity 参数化、payee 基线 | 中 |
| 热配置 | nacos_register THRESHOLDS 键值更新（br-14-*、br-payee-conc-*、br-large-amount-cold-min） | 小 |
| 测试 | test_aggregation 11 处 velocity 断言 + payee 参数化 + cold 8 处引用（改值不删测试） | 中 |
| 场景 | SC-11 表述（velocity 不再主导）、SC-24 无冲突 | 小 |
| 文档 | BA-BR-14 权重口径、BA-BR-15 双轨、docs/01 检测信号注记、§3.4/§3.7 报告、05 追溯矩阵 R-48 | 中 |
| 数据 | data-generator 欺诈簇保留（仍可触发降权后的 velocity）；不重建 | 无 |

## 4. 验收标准（每项可测）

1. **F8**：真实数据重跑后 velocity 触发率仍 0%（结构失明事实不变），但
   score_signals 中 velocity 贡献 ≤ large_amount 贡献（评分不再被失明信号主导）；
   单测改值后 350 例全绿。
2. **F10**：Sparkov 相对化阈值下 payee 信号触发率 >0 且欺诈精度 > 基线；
   合成 payee 种子用例改参数化后通过。
3. **F11**：合成数据中额度≥50% 单笔可触发冷启动（构造用例验证）；
   无额度兜底 10000 在 Sparkov max 附近有触发。
4. **F9**：§3.4 结论与 §3.7 证据一致（单一信号归因明确）。

## 5. 决策请求

| 项 | 选项 | 我的建议 |
|---|---|---|
| F8/F12 velocity | A 降权 / B 通道分流 / C 现状 | **A+B** |
| F10 payee | A 相对化 / B 阈值下调 / C 移出评分 | **A** |
| F11 cold-min | A 相对额度线 / B 绝对下调 / C 移除 | **A** |
| F9 报告 | 修正 §3.4 | **执行** |

实施已按「文档先行（BA-BR/SC 同步）→ 代码 → 测试 → 门禁」完成，docs/01 与 05 追溯矩阵已留痕（R-48）。