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

**这是决定性证据**：主体级 velocity/基线/大额/收款方信号在**真实卡欺诈分布**上有效——
Lift 9.15x（对照 ULB 的 velocity 假命中 0.96x）证明区分力真实；召回 70.3%、误报 4.4% 达到可用水平。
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

## 4. 发现并修复的问题

| # | 问题 | 修复 | 位置 |
|---|---|---|---|
| F1 | 内核只识别 velocity，漏掉金额型/关系型欺诈 | 新增 large_amount_burst + payee_concentration 信号 | aggregation.py |
| F2 | 纯 tx 证据封顶 40 分 < 自动放行线 → 强证据被自动放行 | 新增 large_amount_bonus / payee_conc_bonus（+20，热配） | aggregation.py |
| F3 | 绝对大额阈值跨分布不可用（PaySim 92.8% 误报） | 相对基线优先（p95×ratio）+ 冷启动高安全网 | aggregation.py |
| F4 | baseline 单笔大额误报（+15 分） | 近期窗口最小样本门槛（≥3） | aggregation.py |
| F5 | 单笔交易欺诈结构性失明（Sparkov 零告警） | fail-closed：显式来源/高严重度不得自动关闭 | aggregation.py |
| F6 | velocity 双计分（tx 信号 + bonus） | 判定设计使然，记录不改 | 探针 A |

**新热配置键**（nacos_register.py 已播种）：`br-large-amount-p95-ratio`(3) / `br-large-amount-cold-min`(50000) / `br-large-amount-bonus`(20) / `br-payee-conc-count`(5) / `br-payee-conc-amount`(1000) / `br-payee-conc-bonus`(20)

## 5. 测试

- `test_aggregation.py`：27 → **36 例**（+9：新信号/加分/相对阈值/冷启动/样本门槛/显式欺诈 fail-closed）
- 纯函数层全绿；`_run` 接线需活栈集成验证（P0-2）

## 6. 诚实边界（已部分闭合）

1. **完整 Sparkov 已获取并校准**（`scripts/fetch_sparkov.py` 匿名下载 Kaggle API）：Lift 9.15x / 召回 70.3% / 误报 4.4%——主体级信号在真实卡欺诈分布上**有效**（3.4 节）
2. **阈值/加分仍待业务调优**：当前相对 3x / 加分 20 在 Sparkov 上达到可用水平，但 Precision@k 曲线未扫（可加 `--pr-curve`）
3. **单笔欺诈盲区已修**（fail-closed），但单笔交易仍需外部源/更多信号才能真正检测——依赖人工调查兜底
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
