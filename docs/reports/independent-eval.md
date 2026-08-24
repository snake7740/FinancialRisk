# 独立评估报告（检测内核 · 打破自嗨闭合环）

> **这是什么 / 给谁看**：用已知真值受控合成数据 + PaySim/Sparkov 公开数据，
> **独立于项目自评体系**（dataset_replay / demo_playbook / kpi_report）检验检测内核
> （velocity/large-amount/payee-concentration 信号 + score_signals + triage）的真实区分力。
> 面向评审者 / 后端开发者。结论含**诚实负结果**。

## 1. 为什么做

项目全部测试/KPI/评估均由同一模型体系生成，存在「代码=规格=测试」闭合环风险。
本报告用**项目之外的真实数据 + 已知真值**独立验证，暴露内核的真实能力边界。

## 2. 评估装置（已入库，与项目自评完全解耦）

- **脚本**：`scripts/independent_eval.py`（直接 import `app.skills.aggregation` 真实纯函数，不依赖 DB/MCP/服务）
- **数据**：`db/dataset/`（gitignore，不入库）
  - `creditcard.csv`：ULB 信用卡（284,807 笔，无主体 ID，docs/11 已用）
  - `paysim.csv`：PaySim 移动支付（50,000 笔，nameOrig 主体 + 小时粒度 step，来源 `ahmednagydewair/Fraud-Detection-` final.csv）
  - `sparkov_test.txt`：Sparkov 卡欺诈测试集（2,077 笔，customer + unix_ts + category，来源 `namebrandon/Sparkov_Data_Generation` tests/data 合并）
  - `fraudTrain.csv` + `fraudTest.csv`：**完整 Sparkov**（1,852,394 笔，999 卡×30 天，cc_num + merchant + category + amt + unix_time + is_fraud，来源 Kaggle API 匿名下载）
- **受控合成**：2000 主体（500 欺诈种子：velocity_burst / large_amount / payee_conc + 1500 正常），已知真值

## 3. 结果

### 3.1 受控合成（已知真值，2000 主体）

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 欺诈召回 | 40%（只认 velocity） | **100%** |
| large_amount 召回 | 0% | **100%** |
| payee_conc 召回 | 0% | **100%** |
| 正常误报 | 0/1500 | **0/1500** |
| Lift | 4.0x | 4.0x |

### 3.2 PaySim 真实分布（50,000 主体，欺诈率 0.2%）

- **修复前**：绝对大额阈值 2000 → **92.8% 误报**（资金移动分布金额大），Lift 0.99x ≈ 随机
- **修复后**（相对基线优先 + 冷启动高安全网）：误报降至 46%，召回 44%
- **诚实结论**：PaySim 欺诈机制（余额操纵）与卡反欺诈信号（velocity/大额/收款方）**机制不匹配**，
  Lift≈1x——本内核不适用于该域，属预期边界而非缺陷

### 3.3 Sparkov 卡欺诈测试集（2,077 客户，各 1 笔交易）

- **零告警**：全部路由 noise/auto_release——**检测内核对「单笔交易欺诈」结构性失明**
- 根因：立案 severity→seed 分被聚合重算**丢弃**；单笔交易无 velocity/大额(冷启动)/收款方信号 → score 0 → 自动关闭
- **修复（fail-closed）**：显式欺诈来源（fraud_ticket/tx_anomaly）或立案高严重度（≥70）不得降噪自动关闭 → 转人工调查

### 3.4 完整 Sparkov 校准（130 万笔，kartik2112/fraud-detection，`scripts/fetch_sparkov.py` 自动获取）

交易级评估（每笔交易到达时按当时窗口 [now-24h, now] 裁决，欺诈全量 + 正常抽样）：

| 指标 | 结果 |
|---|---|
| 评估交易数 | 193,139（9,651 欺诈 + 183,488 抽样正常） |
| 告警率 | 7.7%（14,841 笔） |
| **欺诈精度** | **45.7%**（基础率 5.0%，**Lift 9.15x**） |
| **欺诈召回** | **70.3%**（6,787/9,651） |
| 正常误报 | 4.4%（8,054/183,488） |

**这是决定性证据**：主体级信号在**真实卡欺诈分布**上有效——Lift 9.15x（对照 ULB 的 velocity 假命中 0.96x）证明区分力真实；召回 70.3%、误报 4.4% 达到可用水平。

> **归因修正（F9，2026-08 §3.7 反查）**：该召回**主要由 large_amount（相对基线 p95×3）贡献**——velocity/payee_concentration 在 Sparkov 分布未触发（阈值不可达：0/959 卡 velocity 达标、同收款方 24h 最大 2 笔），并非四类信号共同贡献；校准操作曲线两个工作点亦由 large_amount 单信号支撑。

同时暴露**评估方法学**：案件级（末窗）vs 交易级（到达时）召回差异巨大（3.9% vs 70.3%）——
生产聚合时机必须对齐「告警到达时评估」，否则漏检。

**阈值校准操作曲线**（`--large-ratio`/`--large-bonus` 覆盖，2026-08-23）：

| 配置 | 召回 | 误报 | Lift | 告警率 |
|---|---|---|---|---|
| 默认（ratio 3 / bonus 20） | 70.3% | 4.4% | 9.15x | 7.7% |
| 敏感（ratio 2 / bonus 25） | 77.4% | 7.3% | 7.16x | 10.8% |

**校准结论**：更敏感配置召回 +7.1pp 但误报翻倍、Lift 降 2x。**两个工作点均未达 BA-KPI-02（召回 ≥85%）**——
在当前信号集（velocity/大额/收款方/时序）内，10% 误报预算上限封顶约 77% 召回；
触及 85% KPI 需补充信号（设备/IP 指纹、商户黑名单）或引入学习模型（G1 路线，docs/13）。
当前推荐**默认工作点**（精度/Lift 更优）；若召回优先可切敏感配置（FP 预算内）。

> **本地复现（2026-08-23）**：用户 Kaggle 手动下载 fraudTrain.csv（1,296,675 笔）+ fraudTest.csv（555,719 笔）
> 入库 db/dataset/ 后，`independent_eval.py --sparkov-full` 重跑默认工作点，与上表逐项一致
> （193,139 评估 / 精度 45.7% / 召回 70.3% / 误报 4.4% / Lift 9.15x），日志 logs/independent_eval_sparkov_full.log。

### 3.5 ULB（docs/11 已有，交叉引用）

- 金额单维 AP 0.0021（≈随机）；velocity 假命中（lift 0.96x，无主体 ID 无法主体级验证）——
  与 Sparkov 3.4 的 Lift 9.15x 形成对照：无主体 ID 的数据无法验证主体级规则（方法学教训）

### 3.6 多源融合 A2 验证（受控已知真值）+ CFPB 真实投诉 A1（2026-08，公共数据补充）

**数据**：CFPB 消费者投诉真实库（`consumer_complaints.csv` 167MB，Kaggle 匿名下载 2026-08）
——50 万条中**欺诈相关投诉 7,297 条（1.5%）**：identity theft/fraud/embezzlement 5,248、
fraud or scam 1,618、unauthorized transactions 431。**前提验证成立**：投诉源确携带真实欺诈信号
（对应 BA-BP-02 chargeback 前置），TradeGuard 若接入可获 1.5% 基础率的直接欺诈证据。

**A2 受控验证（2000 主体，500 欺诈种子：征信高危/投诉否认/舆情/弱组合）**：

| 指标 | 修复前 | 修复后（F7） |
|---|---|---|
| 欺诈召回 | **0/500（0%）** | **400/500（80%）** |
| credit_high 召回 | 0/120 | **120/120（100%）** |
| complaint 召回 | 0/120 | **120/120（100%）** |
| multi_weak 召回 | 0/160 | **160/160（100%）** |
| sentiment 召回 | 0/100 | 0/100（0%，设计边界） |
| 告警欺诈精度 | — | 100%（400/400） |
| Lift | — | **4.0x** |

**修复前暴露的缺陷**：外部源权重（credit 0.2/complaint 0.25/sentiment 0.15）过低，
单独/组合加权分全部 <40（max ≈38）→ 全部 auto_release——**连持卡人否认交易
（=chargeback 前置的直接欺诈证据）都被自动放行**。
**修复（F7，fail-closed 语义）**：`complaint_deny_transaction` / `credit_band_high`
强外部信号即使分数 <40 也强制转人工调查（`strong_external_signal` 闸门，接线于 `_run`
裁决层，与 F5 显式欺诈 fail-closed 同思路）。**sentiment 弱信号不强制**（舆情非直接欺诈证据），
仍走评分——修复边界与业务语义一致。

**A2b UCI 征信真实数据验证（2026-08-24，`uci_credit_default.xls`，台湾信用卡违约
Yeh & Lien 2009，30,000 主体 × 24 特征 + Y）**：以 PAY_0（上月还款状态）为征信质量代理——
按时 13.8% / 逾期 1 月 33.9% / **逾期 2 月以上 69.6%（Lift 3.14x）**，单调递增；
组合信号（逾期≥2 或额度≤Q1）命中 31.6% 主体、违约率 39.1%（Lift 1.77x，对照 0.65x）。
**结论**：征信高危信号与真实违约强正相关——credit 源（credit_band_high）前提成立，
为 F7「征信高危强制转调查」提供真实数据依据；但 UCI 是「授信后违约」非「交易欺诈」，
与卡欺诈信号（velocity/大额）机制不同源，仅验证外部源判别力（诚实边界）。

**A2c IEEE-CIS 设备指纹图验证（2026-08-24，`train_transaction.csv` 590,540 笔 +
`train_identity.csv`，Kaggle 数据集镜像下载，SAME_DEVICE 图信号前提）**：
① 粗粒度指纹（DeviceType|DeviceInfo，1,942 种）**无判别力**（Lift 1.00x）——
Windows/iOS 为 OS 级值，99% 交易同组；② 细粒度指纹（DeviceInfo+id_30~38，15,370 种）
单调弱正相关（孤立 2.48%/Lift 0.31x → 中 5.66%/0.71x → 高聚合 8.43%/1.06x，
同设备≥2 信号 Lift 1.04x）。**诚实结论**：SAME_DEVICE 图信号在真实数据上是**弱线索**
（suspicion 分中 0.3 权重定位合理），非强判别信号——与 Sparkov 的 SAME_PAYEE
（Lift 9.15x）形成对照；且 IEEE 仅约 1/4 交易带身份记录（140,985/590,540），
无身份交易不可评估（数据覆盖边界）。设备指纹类信号需多字段组合才有效，
单一 OS 级值不可作设备指纹（图信号实现注意点）。

> **方法学**：评估装置原只测 `triage`（评分裁决），未含 `_run` 路由闸门——A2 修复后
> 装置同步复刻闸门（`strong_external_signal`），保证测的是系统真实裁决路径。

### 3.7 数据分类 × 业务利用 × 逻辑自洽性反查（2026-08-24）

**八类数据 → 业务能力映射与利用度**：

| 数据 | 业务信号 | 利用度 | 真实触发 | 自洽性结论 |
|---|---|---|---|---|
| Sparkov train/test | velocity / large_amount / payee_conc | 校准 | velocity **0 卡达标**；large 41.7% 欺诈 | **velocity 未触发**——70.3% 召回实由 large_amount 贡献 |
| IEEE train | SAME_DEVICE / velocity | 验证 | 细粒度指纹 Lift 1.06x；velocity 0.03% 卡达标 | 设备弱信号；**velocity 结构性失明** |
| ULB creditcard | 金额 / velocity | 交叉 | 无主体 ID | 不可验证主体级规则（已知） |
| PaySim | velocity / 大额 | 负结果 | 46% 触发（余额操纵域） | 域边界（已知） |
| CFPB complaint | complaint 源 | 前提验证 | 欺诈投诉 1.5% | 前提成立 |
| UCI credit | credit 源 | 前提验证 | 逾期 2 月+ Lift 3.14x | 前提成立 |
| sparkov_test | fail-closed | 实证 | 单笔零告警 | 已修复（F5） |
| IEEE identity | SAME_DEVICE | 验证 | 粗粒度 1.00x / 细粒度 1.06x | 弱信号，多字段组合才有效 |

**发现的逻辑不自洽点（真实检测缺陷，F8~F12）**：

1. **F8 velocity_burst 信号（BA-BR-14，权重 0.4 + 30 bonus）在全部真实数据集上从未触发**：
   Sparkov 959 卡 **0 卡**达 1h≥10/24h≥50；IEEE 6,083 卡仅 2 卡（0.03%）达标；
   欺诈交易最大 1h 窗口 IEEE 仅 7 笔（<10）。而项目合成数据**故意构造 12-15 笔/小时欺诈簇**
   「确保」velocity 触发（generate.py §4 注释自认）——**为验证而设计的数据掩盖了
   该信号在真实分布的结构性失明**；**F9**：独立评估报告 3.4 的 Sparkov 召回 70.3% 经复核
   **实由 large_amount（相对基线 p95×3）贡献**（欺诈/自身 p95 比例 q0.5=2.29x、
   ≥3x 占 41.7%），velocity 未参与。
2. **F10 payee_concentration 信号（权重 0.25 + 20 bonus）在 Sparkov 真实分布 0% 触发**：
   同收款方 24h 最大仅 2 笔（阈值 5 笔）——受控实验 payee_conc 召回 100% 系合成种子
   构造「8 笔同收款方」所致（gen_subject 伪证）。
3. **F11 LARGE_AMOUNT_COLD_MIN=50000（冷启动高安全网）在业务域内是死路径**：五个真实数据集
   （Sparkov/IEEE/ULB/UCI）金额 max 均 <5 万（IEEE max 5,420、Sparkov 10,881），
   合成数据亦无 ≥5 万交易——该热配置键在卡支付域永不触发（PaySim 46% 触发系余额操纵域）。
4. **F13 合成数据分布与真实电商（IEEE）分布系统性偏离**：合成正常交易 lognorm(3.5,1.1)
   （中位 ~33）、欺诈簇 12-15 笔/小时；IEEE 真实电商中位 69、单卡 24h 最大 20 笔、
   欺诈 1h 窗口 ≤7 笔——**阈值按合成数据校准，未按真实分布校准**；
   同轮反查（F14）：合成 credit_score_mock 均匀 480-850 vs UCI 真实 LIMIT_BAL
   中位 14 万/范围 1 万-100 万（偏态）——外部源取值域不对齐。
5. **velocity 双计分（F6）在无触发场景下被掩盖**：探针 A 的「同证据计两次」缺陷仅在
   velocity 触发时才显现，而真实数据 velocity 从不触发——缺陷真实存在但无实战暴露。

另记（F15）：IEEE 粗粒度设备指纹（OS 级）无判别力（Lift 1.00x），细粒度多字段组合
才有效（1.06x）——设备指纹实现须多字段组合（见 3.6 A2c）。

**结论**：现有真实数据暴露的最大业务缺陷是**检测内核依赖的 velocity/收款方集中信号
在真实卡支付分布上结构性失明**，召回由 large_amount（相对基线偏离）单一信号支撑。

**修复方向实证（2026-08-24，诚实结果）**：①velocity 阈值个性化（per-card 频次基线）
在 Sparkov 上**同样无效**——欺诈时 24h 笔数/日常中位 q0.5=1.0x（欺诈日交易频率与日常
无差异，Sparkov 欺诈靠金额偏离不靠频次爆发），个性化阈值召回仅 6.9%；
②payee_conc 阈值调低在 Sparkov 不可行（同收款方 24h 最大仅 2 笔）；③大额下限调低
在 Sparkov/IEEE 可达（IEEE max 5,420、Sparkov 10,881，欺诈/自身 p95 中位 2.29x）。

> **修复实施（2026-08）**：按 docs/reports/signal-blindness-fix-plan.md 采纳方案执行——F8 A+B（velocity 降权 + transfer/ATM 通道分流）、
> F10 A（payee 阈值相对化）、F11 A（冷启动额度线 + 无额度兜底 10000）、F9（本节归因修正）。
>
> **修复后完整 Sparkov 复跑（193,139 评估案件，同口径基线可比）**：精度 45.7%→**65.3%**、Lift 9.15x→**13.07x**、
> 误报 4.4%→**1.2%**、召回 70.3%→**42.6%**——降权代价诚实披露：tx 源权重同时作用于唯一有效信号
> large_amount（source=tx），边界段（confidence 0.5 → 30 分）落回自动线，精度/误报改善以召回为代价（业务取舍见 fix-plan F8）。
> velocity_burst 触发仍为 0（结构失明事实不变，降权使其不再主导评分）；**F10 验收达成**：payee_concentration
> 相对化后触发 37 例（修复前 0），37/37 全为欺诈（欺诈率 100% vs 基础率 5.0%，**Lift 20.01x**），全部转调查。

**F12（结论级）**：velocity 频次信号本质无效
——per-card 个性化修复亦无效。
**结论升级**：velocity/payee 集中信号是**合成数据构造的伪信号**（gen_subject/generate.py
刻意 12-15 笔簇与 8 笔同收款方），真实卡欺诈分布上无区分力——**有效信号仅为
large_amount（相对基线偏离）+ 外部源（投诉/征信）+ fail-closed**。业务应重新评估
BA-BR-14 velocity 权重的业务合理性（合成数据校准导致的权重虚高）。

## 4. 发现并修复的问题

| # | 问题 | 修复 | 位置 |
|---|---|---|---|
| F1 | 内核只识别 velocity，漏掉金额型/关系型欺诈 | 新增 large_amount_burst + payee_concentration 信号 | aggregation.py |
| F2 | 纯 tx 证据封顶 40 分 < 自动放行线 → 强证据被自动放行 | 新增 large_amount_bonus / payee_conc_bonus（+20，热配） | aggregation.py |
| F3 | 绝对大额阈值跨分布不可用（PaySim 92.8% 误报） | 相对基线优先（p95×ratio）+ 冷启动高安全网 | aggregation.py |
| F4 | baseline 单笔大额误报（+15 分） | 近期窗口最小样本门槛（≥3） | aggregation.py |
| F5 | 单笔交易欺诈结构性失明（Sparkov 零告警） | fail-closed：显式来源/高严重度不得自动关闭 | aggregation.py |
| F6 | velocity 双计分（tx 信号 + bonus） | 判定设计使然，记录不改 | 探针 A |
| F7 | 多源弱权重：外部源单独/组合 <40 分全 auto_release，投诉否认/征信高危漏检（A2 实证 0/500） | 强外部信号强制转调查（fail-closed，`strong_external_signal`） | aggregation.py |
| F8 | velocity_burst 在全部真实数据集从未触发（Sparkov 0/959 卡、IEEE 2/6,083 卡、欺诈 1h 最大 7 笔） | 已修复并验收（A+B：tx 权重 0.2、基础 bonus 10、transfer/ATM 保留 bonus 30；单测「burst 22 ≤ large 32」+ Sparkov 复跑盲信号不再主导） | §3.7 |
| F9 | Sparkov 70.3% 召回实由 large_amount 贡献，报告口径误导 | 已修正（§3.4 归因注记 + §3.7 更正） | §3.4/§3.7 |
| F10 | payee_concentration 真实分布 0% 触发，受控实验 100% 系合成种子伪证 | 已修复并验收（A：阈值相对化 ≥max(2, 主体日常频次×2)，无基线回落绝对计数；Sparkov 复跑触发 37 例全欺诈，Lift 20.01x） | §3.7 |

| F11 | LARGE_AMOUNT_COLD_MIN=50000 卡支付域死路径（五数据集金额 max 全 <5 万） | 已修复并验收（A：单笔 ≥个人额度 50% 触发冷启动，无额度兜底 10000；account 补 credit_limit 列；两路径单测参数化覆盖全绿） | §3.7 |

| F12 | velocity 频次信号本质无效（per-card 个性化召回仅 6.9%） | 结论级：有效信号 = large_amount + 外部源 + fail-closed | §3.7 |
| F13 | 合成数据分布与 IEEE 真实分布系统性偏离（阈值按合成校准） | 部分缓解（velocity 降权后合成依赖减弱、冷启动改相对额度线；分布重建另立 F13） | §3.7 |
| F14 | credit_score_mock 均匀 480-850 vs UCI 真实偏态取值域不对齐 | 已记录 | §3.7 |
| F15 | IEEE 粗粒度设备指纹无判别力（1.00x），须多字段组合（1.06x） | 已记录 | §3.6 A2c |
| F16 | 探测脚本残留 _fetch_multi*.py / _probe_ieee*.py（仓库根目录，未跟踪） | 已清理（2026-08-24 扫描仓库根与 scripts/ 无 _* 残留；同批清理 _f812_apply/_probe） | git status |
| F17 | fetch_kaggle.py 等本轮改动未提交 | 待入库确认 | git status |

**新热配置键**（nacos_register.py 已播种，THRESHOLDS 共 18 键）：`br-large-amount-p95-ratio`(3) / `br-large-amount-cold-min`(10000，无额度兜底，2026-08 校准) / `br-large-amount-bonus`(20) / `br-payee-conc-count`(5) / `br-payee-conc-amount`(1000) / `br-payee-conc-bonus`(20)；velocity：`br-14-velocity-bonus`(10，2026-08 校准) / 新增 `br-14-velocity-bonus-transfer`(30)

## 5. 测试

- `test_aggregation.py`：def test_ 28 → **33 例**（2026-08 F8-F12 校准批次 +5：velocity 通道分流/热通道加分优先级/payee 相对化参数化/额度线参数化/F8 验收单元「velocity 贡献 ≤ large_amount」；与 test_br05_high_freq 4 例合计 37，AA-SK-01 frontmatter test-cases 与 test_skill_loader 断言三消费方同源）

- 纯函数层全绿；`_run` 接线需活栈集成验证（P0-2）

## 6. 诚实边界（已部分闭合）

1. **完整 Sparkov 已获取并校准**（`scripts/fetch_sparkov.py` 匿名下载 Kaggle API）：Lift 9.15x / 召回 70.3% / 误报 4.4%——主体级信号在真实卡欺诈分布上**有效**（3.4 节）
2. **阈值/加分仍待业务调优**：当前相对 3x / 加分 20 在 Sparkov 上达到可用水平，但 Precision@k 曲线未扫（可加 `--pr-curve`）
3. **单笔欺诈盲区已修**（fail-closed）：显式来源/高严重度不得自动关闭；**强外部信号（投诉否认/征信高危）强制转调查**（F7）——但纯舆情弱信号与无声单笔仍依赖人工调查兜底
4. PaySim 机制不匹配为域边界，非缺陷
5. 交易级 vs 案件级评估差异（3.9% vs 70.3%）提示：生产聚合时机须对齐「告警到达时评估」（P0-2 集成验证关注点）

## 7. 复现

```powershell
.venv/Scripts/python scripts/independent_eval.py
# 输出：受控合成 + 缺陷探针 + PaySim + Sparkov 四段
.venv/Scripts/python scripts/independent_eval.py --sparkov-full
# 完整 Sparkov 校准（需 db/dataset/fraudTrain.csv + fraudTest.csv，已下载）
```

数据集下载（外网经代理 127.0.0.1:7078，Python/OpenSSL 可达）：
```powershell
# PaySim（已下载）
python -c "import urllib.request; urllib.request.urlretrieve('https://raw.githubusercontent.com/ahmednagydewair/Fraud-Detection-/master/final.csv','db/dataset/paysim.csv')"
# Sparkov 测试集（已下载合并）
# 完整 Sparkov：已下载（fraudTrain.csv 335MB + fraudTest.csv 143MB，Kaggle 手动下载 2026-08-23）
```
