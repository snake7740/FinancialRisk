# -*- coding: utf-8 -*-
"""AA-SK-01 确定性聚合内核单元测试（US-E3-03，06 §3 纯函数优先，先测后码）

覆盖：velocity 频次统计（BA-BR-14）、降噪合并、加权评分、防腐层翻译、分级裁决。
验收锚点：SC-11 的单元层证据（velocity 参与评分）；行覆盖 ≥60%。
"""
import math
from datetime import datetime, timedelta, timezone

import pytest

from app.skills.aggregation import (
    AUTO_AMOUNT_MAX, AUTO_SCORE_MAX, LARGE_AMOUNT_COLD_MIN, LARGE_AMOUNT_LIMIT_RATIO,
    PAYEE_CONC_FLOOR, PAYEE_CONC_REL_RATIO, SOURCE_WEIGHTS, VELOCITY_BONUS,
    VELOCITY_BONUS_HOT, VELOCITY_HOT_CHANNELS, ZERO_VELOCITY,
    baseline_deviation, build_large_amount_signal, build_payee_conc_signal,
    build_tx_signal, compute_velocity, dedupe_signals, explicit_fraud_alert,
    normalize_complaints, normalize_credit_report, normalize_sentiment,
    score_signals, strong_external_signal, triage, velocity_bonus,
)

NOW = datetime(2026, 8, 13, 12, 0, 0, tzinfo=timezone.utc)
REASON = "case=CASE-TEST reason"


def _txs(n, amount=50.0, minutes_ago=10):
    """近 N 笔交易（均在 1h 窗口内）"""
    return [{"amount": amount, "ts": NOW - timedelta(minutes=minutes_ago)} for _ in range(n)]


# ---------- velocity 频次统计（BA-BR-14） ----------

def test_compute_velocity_counts_and_amounts():
    txs = _txs(12, amount=50.0) + [{"amount": 100.0, "ts": NOW - timedelta(hours=5)}]
    v = compute_velocity(txs, NOW)
    assert v["velocity_1h"]["count"] == 12
    assert v["velocity_24h"]["count"] == 13
    assert math.isclose(v["velocity_1h"]["amount"], 600.0)
    assert math.isclose(v["velocity_24h"]["amount"], 700.0)


def test_compute_velocity_empty():
    assert compute_velocity([], NOW) == ZERO_VELOCITY


def test_compute_velocity_outside_24h_ignored():
    v = compute_velocity([{"amount": 1.0, "ts": NOW - timedelta(hours=25)}], NOW)
    assert v["velocity_24h"]["count"] == 0 and v["velocity_1h"]["count"] == 0


@pytest.mark.parametrize("c1,c24,expected", [
    (10, 10, VELOCITY_BONUS),   # 边界：1h≥10 笔
    (9, 50, VELOCITY_BONUS),    # 边界：24h≥50 笔
    (9, 49, 0),                 # 双不达标
    (0, 0, 0),
    (55, 55, VELOCITY_BONUS),   # 高频簇（演示档单账户峰值 55 笔）
])
def test_velocity_bonus_thresholds(c1, c24, expected):
    """BA-BR-14：1h≥t1h 笔或 24h≥t24h 笔 +bonus 分（2026-08 校准基础 10；Right-BICEP 边界全覆盖）"""

    v = {"velocity_1h": {"count": c1, "amount": 0.0},
         "velocity_24h": {"count": c24, "amount": 0.0}}
    assert velocity_bonus(v) == expected


# ---------- tx 源信号（velocity_json 必填，DA-T-04） ----------

def test_build_tx_signal_only_on_burst():
    """无 velocity 突破不产生 tx 信号（低风险场景不放大评分）"""
    v = {"velocity_1h": {"count": 1, "amount": 800.0},
         "velocity_24h": {"count": 1, "amount": 800.0}}
    assert build_tx_signal("CASE-1", v, REASON, NOW) is None


def test_build_tx_signal_burst_carries_velocity_json():
    """SC-11 单元层：burst 信号必含与流水一致的 velocity_json"""
    v = compute_velocity(_txs(12, 50.0), NOW)
    sig = build_tx_signal("CASE-1", v, REASON, NOW)
    assert sig is not None
    assert sig["source"] == "tx" and sig["type"] == "tx_velocity_burst"
    assert sig["velocity_json"]["velocity_1h"]["count"] == 12
    assert sig["velocity_json"]["velocity_24h"]["count"] == 12
    assert math.isclose(sig["velocity_json"]["velocity_1h"]["amount"], 600.0)
    assert sig["query_reason"] == REASON
    assert 0 < sig["confidence"] <= 1.0


# ---------- 防腐层翻译（US-E3-02，AA-MCP-02 原始载荷 → DA-T-04 Schema） ----------

def test_normalize_credit_report_bands():
    base = {"source": "credit-mock", "subject_id": "a", "overdue_count_12m": 0,
            "query_reason": REASON, "degraded": False}
    high = normalize_credit_report({**base, "credit_score": 450, "risk_band": "high"}, "C", REASON, NOW)
    mid = normalize_credit_report({**base, "credit_score": 600, "risk_band": "mid"}, "C", REASON, NOW)
    low = normalize_credit_report({**base, "credit_score": 750, "risk_band": "low"}, "C", REASON, NOW)
    assert len(high) == 1 and high[0]["confidence"] == 0.8 and high[0]["type"] == "credit_band_high"
    assert len(mid) == 1 and mid[0]["confidence"] == 0.45
    assert low == []


def test_normalize_credit_report_degraded_yields_nothing():
    sig = normalize_credit_report({"code": "E-TIMEOUT", "degraded": True}, "C", REASON, NOW)
    assert sig == []


def test_normalize_sentiment_hits():
    payload = {"hits": [{"title": "x", "sentiment": "negative", "confidence": 0.7}], "degraded": False}
    sigs = normalize_sentiment(payload, "C", REASON, NOW)
    assert len(sigs) == 1 and sigs[0]["type"] == "sentiment_negative"
    assert sigs[0]["confidence"] == 0.7 and sigs[0]["source"] == "sentiment"
    assert normalize_sentiment({"hits": [], "degraded": False}, "C", REASON, NOW) == []


def test_normalize_complaints_deny_transaction():
    payload = {"items": [{"type": "deny_transaction", "content": "否认交易", "channel": "phone"}],
               "degraded": False}
    sigs = normalize_complaints(payload, "C", REASON, NOW)
    assert len(sigs) == 1 and sigs[0]["type"] == "complaint_deny_transaction"
    assert sigs[0]["confidence"] == 0.9 and sigs[0]["source"] == "complaint"
    assert normalize_complaints({"items": [], "degraded": False}, "C", REASON, NOW) == []


# ---------- 降噪合并（AA-SK-01 步骤 3） ----------

def _sig(source, type_, conf, ts):
    return {"source": source, "type": type_, "confidence": conf, "raw_ref": "r",
            "query_reason": REASON, "degraded": False, "velocity_json": None, "ts": ts}


def test_dedupe_merges_same_source_type_within_hour():
    # 降噪按整点小时桶合并（AA-SK-01 步骤 3）：12:30 与 12:50 同桶
    sigs = [_sig("complaint", "complaint_deny_transaction", 0.6, NOW.replace(minute=50)),
            _sig("complaint", "complaint_deny_transaction", 0.9, NOW.replace(minute=30))]
    merged = dedupe_signals(sigs)
    assert len(merged) == 1
    assert merged[0]["confidence"] == 0.9          # severity 取 max
    assert "2" in merged[0]["raw_ref"]             # count 累计留痕


def test_dedupe_keeps_different_hours_and_types():
    sigs = [_sig("complaint", "complaint_deny_transaction", 0.9, NOW),
            _sig("complaint", "complaint_deny_transaction", 0.9, NOW - timedelta(hours=2)),
            _sig("sentiment", "sentiment_negative", 0.5, NOW)]
    assert len(dedupe_signals(sigs)) == 3


# ---------- 加权评分（AA-SK-01 步骤 5，权重 tx0.2/credit0.2/complaint0.25/sentiment0.15，F8 校准） ----------

def test_score_weights_exact():
    sigs = [_sig("complaint", "complaint_deny_transaction", 0.9, NOW)]  # 0.9×0.25×100=22.5→23
    assert score_signals(sigs, ZERO_VELOCITY) == 23


def test_score_includes_velocity_bonus():
    """SC-11：同等信号下，velocity 突破场景分数高出至少 VELOCITY_BONUS（校准后符号断言）"""
    sigs = [_sig("tx", "tx_velocity_burst", 0.6, NOW)]
    hot = {"velocity_1h": {"count": 12, "amount": 600.0},
           "velocity_24h": {"count": 12, "amount": 600.0}}
    cold = {"velocity_1h": {"count": 2, "amount": 100.0},
            "velocity_24h": {"count": 2, "amount": 100.0}}
    assert score_signals(sigs, hot) >= score_signals(sigs, cold) + VELOCITY_BONUS


def test_score_capped_at_100():
    sigs = [_sig(s, f"{s}_x", 1.0, NOW) for s in SOURCE_WEIGHTS]
    hot = {"velocity_1h": {"count": 99, "amount": 1.0},
           "velocity_24h": {"count": 999, "amount": 1.0}}
    assert score_signals(sigs, hot) == 100


def test_score_empty_signals_zero():
    assert score_signals([], ZERO_VELOCITY) == 0


# ---------- 分级裁决（US-E3-04，BA-BR-01 边界） ----------

@pytest.mark.parametrize("score,amount,n_signals,route", [
    (25, 800.0, 1, "auto_release"),          # SC-01：低风险小额自动放行
    (39, 4999.9, 1, "auto_release"),         # 双边界内侧
    (40, 800.0, 1, "investigate"),           # 风险分边界（BA-BR-01 中风险分段）
    (39, 5000.0, 1, "investigate"),          # 金额边界（≥5000 不得自动）
    (82, 100.0, 1, "investigate"),           # 高风险（SC-02 前置）
    (0, 0.0, 0, "noise"),                    # 零信号降噪
])
def test_triage_routes(score, amount, n_signals, route):
    sigs = [_sig("complaint", "t", 0.5, NOW)] * n_signals
    assert triage(score, amount, sigs) == route


def test_triage_thresholds_traceable():
    """阈值与 BA-BR-01 可追溯对账"""
    assert AUTO_SCORE_MAX == 40 and AUTO_AMOUNT_MAX == 5000
    assert VELOCITY_BONUS == 10                       # 2026-08 F8 校准：30→10
    assert VELOCITY_BONUS_HOT == 30                   # transfer/ATM 热通道保留原加分（F8 B）
    assert VELOCITY_HOT_CHANNELS == ("transfer", "ATM")
    assert LARGE_AMOUNT_COLD_MIN == 10000             # F11：无额度兜底（50000 卡支付域死路径）
    assert LARGE_AMOUNT_LIMIT_RATIO == 0.5            # F11 A：单笔 ≥额度 50%
    assert PAYEE_CONC_FLOOR == 2 and PAYEE_CONC_REL_RATIO == 2.0  # F10 A 相对化
    assert SOURCE_WEIGHTS == {"tx": 0.2, "credit": 0.2, "complaint": 0.25, "sentiment": 0.15,
                              "internal": 0.25}   # BA-BR-05 高频异常追加源（F8：tx 0.4→0.2）


# ---------- 独立评估补强：大额/收款方集中信号（2026-08 闭合环修复，scripts/independent_eval.py 实证） ----------

def test_large_amount_signal_triggers_on_big_txn():
    """相对基线路径：单笔 ≥ p95×3 触发（基线 p95=800 → 阈值 2400，3000 触发）"""
    baseline = {"ewma_amount": 200.0, "p95_amount": 800.0, "hour_histogram": [0] * 24, "tx_count": 60}
    sig = build_large_amount_signal("C", [{"amount": 3000.0, "ts": NOW}], baseline, REASON, NOW)
    assert sig is not None
    assert sig["type"] == "large_amount_burst" and sig["source"] == "tx"


def test_large_amount_signal_ignores_small_txns():
    txs = [{"amount": 100.0, "ts": NOW}]
    assert build_large_amount_signal("C", txs, None, REASON, NOW) is None


def test_large_amount_signal_relative_to_baseline():
    """相对基线优先：单笔 ≥ p95×3 触发、低于不触发（跨分布自适应）"""
    baseline = {"ewma_amount": 200.0, "p95_amount": 800.0, "hour_histogram": [0] * 24, "tx_count": 60}
    assert build_large_amount_signal("C", [{"amount": 2200.0, "ts": NOW}], baseline, REASON, NOW) is None  # 2200 < 2400
    sig = build_large_amount_signal("C", [{"amount": 2600.0, "ts": NOW}], baseline, REASON, NOW)
    assert sig is not None and sig["type"] == "large_amount_burst"  # 2600 ≥ 2400


def test_large_amount_signal_cold_start_high_floor():
    """冷启动无额度绝对兜底（F11 校准 10000）：兜底线下不触发，≥1 万触发"""
    assert build_large_amount_signal("C", [{"amount": 9999.0, "ts": NOW}], None, REASON, NOW) is None
    sig = build_large_amount_signal("C", [{"amount": 10000.0, "ts": NOW}], None, REASON, NOW)
    assert sig is not None


def test_payee_conc_signal_triggers_on_concentration():
    payee_top = {"payee": "M1", "cnt": 8, "total": 1600.0}
    sig = build_payee_conc_signal("C", payee_top, REASON, NOW)
    assert sig is not None and sig["type"] == "payee_concentration"


def test_payee_conc_signal_ignores_dispersed():
    payee_top = {"payee": "M1", "cnt": 3, "total": 300.0}
    assert build_payee_conc_signal("C", payee_top, REASON, NOW) is None


def test_baseline_deviation_single_txn_returns_none():
    """独立评估发现：近期窗口单笔大额曾触发偏离加分（误报）→ 加最小样本门槛"""
    baseline = {"ewma_amount": 30.0, "p95_amount": 50.0,
                "hour_histogram": [0] * 24, "tx_count": 100}
    assert baseline_deviation(baseline, [{"amount": 500.0, "ts": NOW}]) is None


def test_explicit_fraud_alert_never_auto_close():
    """单笔欺诈盲区修复（独立评估 Sparkov 实证）：显式欺诈来源/高严重度立案不得降噪自动关闭"""
    assert explicit_fraud_alert(85, "fraud_ticket") is True     # 显式欺诈票据
    assert explicit_fraud_alert(70, "tx_anomaly") is True       # 交易异常 + 审批线
    assert explicit_fraud_alert(85, "demo_script") is True      # 高严重度（≥70）
    assert explicit_fraud_alert(55, "demo_script") is False     # 中严重度演示
    assert explicit_fraud_alert(50, "TEST") is False            # 测试装配不受影响
    assert explicit_fraud_alert(0, "UNKNOWN") is False


def test_strong_external_signal_forces_investigate():
    """A2 多源融合验证实证（CFPB 真实投诉 1.5% 欺诈类）：直接欺诈证据——投诉否认
    （=chargeback 前置 BA-BP-02）/征信高危——即使加权分 <40（外部源权重不足）
    也不得自动放行，必须转人工调查（fail-closed 语义）"""
    deny = [{"source": "complaint", "type": "complaint_deny_transaction",
             "severity": "high", "desc": "持卡人否认交易"}]
    credit = [{"source": "credit", "type": "credit_band_high",
               "severity": "high", "desc": "征信高危"}]
    assert strong_external_signal(deny) is True
    assert strong_external_signal(credit) is True
    # 弱外部信号（舆情/一般投诉）与内部信号不受影响
    assert strong_external_signal([{"source": "sentiment", "type": "sentiment_neg",
                                    "severity": "medium", "desc": "舆情"}]) is False
    assert strong_external_signal([{"source": "internal", "type": "high_freq",
                                    "severity": "medium", "desc": "高频"}]) is False
    assert strong_external_signal([]) is False

    # 组合验证：分数 <40 的 auto_release 路由被强外部信号改为 investigate
    route = triage(38, 1000.0, deny)
    assert route == "auto_release"          # 权重不足：38 分本会自动放行
    if route == "auto_release" and strong_external_signal(deny):
        route = "investigate"               # 复刻 _run 闸门（A2 实证修复）
    assert route == "investigate"           # 直接欺诈证据必须转调查
    # 对照：同分同额无强外部信号维持原路由
    weak = [{"source": "sentiment", "type": "sentiment_neg",
             "severity": "medium", "desc": "舆情"}]
    route2 = triage(38, 1000.0, weak)
    if route2 == "auto_release" and strong_external_signal(weak):
        route2 = "investigate"
    assert route2 == "auto_release"


def test_score_signals_new_evidence_bonuses_calibrated():
    """独立评估发现：纯 tx 证据旧权重 0.4 封顶 40 分 → 大额/收款方加分使强证据入调查。
    2026-08 F8 校准（tx 0.4→0.2）后单证据分降至自动线下：降权防 tx 源盲信号主导，
    漏检缺口由 fail-closed 闸门（F5 显式欺诈/F7 强外部信号）与热通道加分兜底"""
    baseline = {"ewma_amount": 200.0, "p95_amount": 800.0, "hour_histogram": [0] * 24, "tx_count": 60}
    large = build_large_amount_signal("C", [{"amount": 3000.0, "ts": NOW}], baseline, REASON, NOW)
    assert large is not None
    assert score_signals([large], ZERO_VELOCITY) == 32   # conf round(0.625,2)=0.62→12.4 + bonus 20

    pc = build_payee_conc_signal("C", {"payee": "M1", "cnt": 8, "total": 1600.0}, REASON, NOW)
    assert score_signals([pc], ZERO_VELOCITY) == 38      # conf 0.9×0.2×100=18 + bonus 20

# ---------- 2026-08 真实数据校准（F8/F10/F11）：通道分流 / 相对化 / 额度线 ----------

def test_compute_velocity_channel_filter():
    """F8 B：channels 收窄统计——仅 transfer/ATM 计入，CNP/POS 排除"""
    txs = ([{"amount": 50.0, "ts": NOW - timedelta(minutes=5), "channel": "transfer"}] * 11
           + [{"amount": 50.0, "ts": NOW - timedelta(minutes=5), "channel": "CNP"}] * 12)
    hot = compute_velocity(txs, NOW, channels=VELOCITY_HOT_CHANNELS)
    assert hot["velocity_1h"]["count"] == 11
    assert compute_velocity(txs, NOW)["velocity_1h"]["count"] == 23  # 全通道口径不变（DA-T-04 契约）

def test_velocity_bonus_hot_channel_priority():
    """F8 B：热通道命中 → 30（保留原口径）；仅基础命中 → 10（校准降权）"""
    hot = {"velocity_1h": {"count": 12, "amount": 0.0}, "velocity_24h": {"count": 12, "amount": 0.0}}
    cold = {"velocity_1h": {"count": 2, "amount": 0.0}, "velocity_24h": {"count": 2, "amount": 0.0}}
    assert velocity_bonus(hot, hot_velocity=hot) == VELOCITY_BONUS_HOT
    assert velocity_bonus(hot, hot_velocity=cold) == VELOCITY_BONUS
    assert velocity_bonus(cold, hot_velocity=cold) == 0

@pytest.mark.parametrize("daily_freq,cnt,hit", [
    (0.5, 2, True),    # 相对阈值 max(2, 0.5×2)=2 → Sparkov 最大 2 笔可触发（F10 验收）
    (0.5, 1, False),
    (3.0, 5, False),   # 相对阈值 max(2, 6)=6 → 5 笔不触发（高频主体口径收紧）
    (3.0, 6, True),
    (None, 5, True),   # 无基线回落绝对计数 5
    (None, 4, False),
])
def test_payee_conc_relative_threshold(daily_freq, cnt, hit):
    """F10 A：收款方集中阈值相对化 ≥max(2, 日常频次×2)，无基线回落绝对计数"""
    payee_top = {"payee": "M1", "cnt": cnt, "total": 1600.0}
    sig = build_payee_conc_signal("C", payee_top, REASON, NOW, daily_freq=daily_freq)
    assert (sig is not None) is hit

@pytest.mark.parametrize("amount,credit_limit,hit", [
    (10000.0, 20000.0, True),   # 单笔 == 额度 50% → 触发（F11 验收：≥额度 50%）
    (9999.0, 20000.0, False),
    (6000.0, None, False),      # 无额度回落绝对 10000
    (10000.0, None, True),
    (5000.0, 8000.0, True),     # 低额度主体：5000 ≥ 8000×0.5
])
def test_large_amount_credit_limit_line(amount, credit_limit, hit):
    """F11 A：冷启动相对额度线 单笔 ≥credit_limit×0.5；无额度回落绝对 10000"""
    sig = build_large_amount_signal("C", [{"amount": amount, "ts": NOW}], None, REASON, NOW,
                                    credit_limit=credit_limit)
    assert (sig is not None) is hit

def test_velocity_not_dominant_over_large_amount():
    """F8 验收单元：velocity 贡献 ≤ large_amount 贡献（评分不再被失明信号主导）
    ——velocity burst（12 笔 CNP）22 分 ≤ 大额偏离 32 分；热通道保留高加分为设计"""

    v = {"velocity_1h": {"count": 12, "amount": 600.0}, "velocity_24h": {"count": 12, "amount": 600.0}}
    burst = build_tx_signal("C", v, REASON, NOW)
    baseline = {"ewma_amount": 200.0, "p95_amount": 800.0, "hour_histogram": [0] * 24, "tx_count": 60}
    large = build_large_amount_signal("C", [{"amount": 3000.0, "ts": NOW}], baseline, REASON, NOW)
    assert burst is not None and large is not None
    assert score_signals([burst], v) <= score_signals([large], ZERO_VELOCITY)

