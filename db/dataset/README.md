# 公开数据集（独立评估用，不入库）

本目录存放独立评估（`scripts/independent_eval.py`）与数据集回放（`scripts/dataset_replay.py`）
所用的公开数据集原始文件。文件体积大且可从公开渠道随时获取，**不提交进 git**（.gitignore 已排除）。
完整评估方法与结论见 [docs/reports/independent-eval.md](../reports/independent-eval.md)。

## 数据清单（2026-08-23，共 6 文件 ~627MB）

| 文件 | 大小 | 行数 | 来源 | 验证用途与结论 |
| --- | --- | --- | --- | --- |
| fraudTrain.csv | 335 MB | 1,296,675 | Sparkov（Kaggle API 匿名下载） | **主体级校准**：Lift 9.15x / 召回 70.3% / 误报 4.4%（默认工作点） |
| fraudTest.csv | 143 MB | 555,719 | 同上 | 同上（评估时与 train 按卡合并） |
| creditcard.csv | 144 MB | 284,807 | ULB（Zenodo） | 无主体 ID：金额单维 AP 0.0021、velocity 假命中（诚实负结果，docs/11） |
| paysim.csv | 3.9 MB | 50,000 | PaySim（GitHub raw） | 域边界：余额操纵欺诈 vs 卡信号，机制不匹配（诚实负结果） |
| sparkov_test.txt | 1.5 MB | 2,077 | Sparkov 生成器 tests/data 合并 | 单笔欺诈盲区实证（零告警 → fail-closed 修复） |
| consumer_complaints.csv | 167 MB | 715,437 | CFPB 消费者投诉（Kaggle selener/consumer-complaint-database） | A1 真实投诉前提验证：欺诈相关 1.5%（docs/reports/independent-eval.md §3.6） |
| uci_credit_default.xls | 5.3 MB | — | UCI 信用卡违约（uci.edu） | 征信源验证（待 xlrd 读取） |

---

## fraudTrain.csv / fraudTest.csv（完整 Sparkov，卡欺诈，**主体级**）

- 内容：合成信用卡交易 1,852,394 笔（999 张卡 × 30 天历史），列含
  `cc_num`（主体卡号）/ `merchant`（收款方）/ `category`（≈MCC）/ `amt` /
  `unix_time`（时间戳，可算 1h/24h velocity）/ `is_fraud`（标签）；
- 来源：Kaggle [kartik2112/fraud-detection](https://www.kaggle.com/datasets/kartik2112/fraud-detection)（CC0）；
- 获取（**匿名 API 下载，无需登录**，幂等脚本）：

```powershell
.venv/Scripts/python scripts/fetch_sparkov.py        # 下载+解压+行数校验+清理
.venv/Scripts/python scripts/fetch_sparkov.py --force  # 强制重下
```

- 校准评估（交易级，每笔到达时按 [now-24h, now] 窗口裁决）：

```powershell
.venv/Scripts/python scripts/independent_eval.py --sparkov-full
# 阈值敏感度：--large-ratio 2 --large-bonus 25（见 docs/reports/independent-eval.md §3.4）
```

## creditcard.csv（ULB Credit Card Fraud Detection）

- 内容：2013-09 欧洲持卡人两天 284,807 笔信用卡交易，492 笔欺诈（0.172%），
  PCA 匿名特征 V1-V28 + Time + Amount + Class；
- 提供者：Andrea Dal Pozzolo 等（ULB Machine Learning Group & Worldline）；
- 存档：Zenodo DOI [10.5281/zenodo.7395559](https://doi.org/10.5281/zenodo.7395559)（CC-BY-4.0）；
- 原始：Kaggle [mlg-ulb/creditcardfraud](https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud)（DbCL）；
- 完整性：md5 `e90efcb83d69faf99fcab8b0255024de`；
- 验证结论：**无主体 ID**——金额单维 AP 0.0021（≈随机）、velocity 假命中（lift 0.96x），
  不能验证主体级规则（docs/11 诚实负结果，与 Sparkov 的 Lift 9.15x 形成对照）。

## paysim.csv（PaySim 移动支付模拟）

- 内容：移动支付交易 50,000 笔，列含 `nameOrig`（主体）/ `nameDest`（收款方）/
  `step`（小时粒度）/ `amount` / `isFraud`；
- 来源：`ahmednagydewair/Fraud-Detection-` final.csv（GitHub raw，PaySim 1/4 缩放）；
- 验证结论：欺诈机制（余额操纵）与卡反欺诈信号**不匹配**（Lift 0.95x ≈ 随机）——
  域边界，非缺陷（诚实负结果）。

## sparkov_test.txt（Sparkov 生成器测试夹具）

- 内容：`namebrandon/Sparkov_Data_Generation` tests/data 合并，2,077 笔
  （`customer|date|time|ts|category|amount|fraud|...`，每客户仅 1 笔）；
- 验证结论：单笔交易欺诈结构性失明实证（零告警）——触发 `explicit_fraud_alert`
  fail-closed 修复（显式来源/高严重度不得自动关闭）。

---

## Kaggle 统一自动下载（scripts/fetch_kaggle.py，2026-08-24 新增）

认证走 Kaggle API 直连（urllib + Bearer），凭据读取 `~/.kaggle/kaggle.json`——
兼容新版 PAT（`{"token": "KGAT_..."}`）与旧版 username/key 两种官方格式，
**不依赖 kaggle CLI 版本**（沙箱 pip 受限时同样可用）。

```powershell
.venv/Scripts/python scripts/fetch_kaggle.py --verify     # 凭据有效性预检（competitions 端点，防匿名误判）
.venv/Scripts/python scripts/fetch_kaggle.py --sparkov    # Sparkov 130 万笔（幂等，--force 重下）
.venv/Scripts/python scripts/fetch_kaggle.py --cfpb       # CFPB 投诉（幂等）
.venv/Scripts/python scripts/fetch_kaggle.py --ieee       # IEEE-CIS（数据集镜像，免竞赛规则）
.venv/Scripts/python scripts/fetch_kaggle.py --all        # 全部
```

凭据配置（一次）：https://www.kaggle.com/settings → API → Create New Token，
将下载的 kaggle.json 覆盖到 `C:\Users\<user>\.kaggle\kaggle.json`（新版为 token 字段）。
IEEE-CIS 原为竞赛数据集（接受规则需网页人机验证，中国网络 reCAPTCHA 无限循环）——
`--ieee` 改用 Kaggle **数据集镜像** `nguynlvithong/ieee-fraud-detection-n1`（内容与竞赛一致，
datasets API 下载无需接受规则；文件列表已核对：train_transaction 683MB / train_identity 26MB
与竞赛 download-all 同源）。若已在网页接受规则，可自行改回竞赛 ref。

---

## 评估运行

```powershell
.venv/Scripts/python scripts/independent_eval.py
# 输出：受控合成（100% 召回/0 误报）+ 缺陷探针 + PaySim + Sparkov 测试集 + 完整 Sparkov 校准
```
