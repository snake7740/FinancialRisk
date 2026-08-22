#!/usr/bin/env python3
"""independent_eval.py —— 检测内核独立评估（脱离项目自评体系）

目标：用「已知真值」的受控合成数据 + 本地 ULB 公开数据，独立检验
TradeGuard 检测内核（velocity_bonus/build_tx_signal/score_signals/triage）
能否区分欺诈与正常，并暴露评分逻辑缺陷。

与项目自评（scripts/dataset_replay.py / demo_playbook / kpi_report）完全解耦：
本脚本直接 import app.skills.aggregation 的真实纯函数，不依赖 DB/服务/MCP。

用法：
  .venv/Scripts/python scripts/independent_eval.py
"""
import os
import sys
import random
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services", "web-api"))
from app.skills.aggregation import (
    build_tx_signal, compute_velocity, score_signals, triage,
    baseline_deviation, baseline_bonus, AUTO_SCORE_MAX,
    build_large_amount_signal, build_payee_conc_signal,
)

random.seed(42)
NOW = datetime.now(timezone.utc)


def gen_subject(kind: str) -> tuple[str, list[dict]]:
    """生成一个主体的 24h 流水（fraud/benign 已知真值）"""
    txs = []
    if kind == "benign":
        n = random.randint(2, 6)
        for _ in range(n):
            txs.append({"amount": round(random.uniform(10, 200), 2),
                        "ts": NOW - timedelta(hours=random.uniform(1, 24)),
                        "merchant": f"M{random.randint(1, 50)}"})
    elif kind == "velocity_burst":
        for _ in range(15):
            txs.append({"amount": round(random.uniform(30, 120), 2),
                        "ts": NOW - timedelta(minutes=random.uniform(0, 55)),
                        "merchant": f"M{random.randint(1, 8)}"})
    elif kind == "large_amount":
        for _ in range(2):
            txs.append({"amount": round(random.uniform(1500, 3000), 2),
                        "ts": NOW - timedelta(hours=random.uniform(1, 20)),
                        "merchant": f"M{random.randint(1, 20)}"})
    else:
        m = f"M{random.randint(1, 5)}"
        for _ in range(8):
            txs.append({"amount": round(random.uniform(100, 400), 2),
                        "ts": NOW - timedelta(hours=random.uniform(1, 24)),
                        "merchant": m})
    # 每个主体带 30 天正常历史基线（p95 反映其日常金额档，供相对大额判定）
    hist = [round(random.uniform(10, 200), 2) for _ in range(30)]
    baseline = {"ewma_amount": round(sum(hist) / len(hist), 2),
                "p95_amount": round(sorted(hist)[int(29 * 0.95)], 2),
                "hour_histogram": [0] * 24, "tx_count": 30}
    return kind, txs, baseline


def score_subject(txs: list[dict], baseline=None) -> dict:
    """跑真实内核：velocity + 大额 + 收款方集中三种 tx 信号 → score → triage"""
    vel = compute_velocity(txs, NOW)
    signals = []
    sig = build_tx_signal("CASE", vel, "independent-eval", NOW)
    if sig:
        signals.append(sig)
    large = build_large_amount_signal("CASE", txs, baseline, "independent-eval", NOW)
    if large:
        signals.append(large)
    # 收款方集中：从流水按 merchant 聚合（等价 _fetch_payee_concentration）
    from collections import Counter
    cnt = Counter()
    total = Counter()
    for t in txs:
        m = t.get("merchant", "?")
        cnt[m] += 1
        total[m] += float(t["amount"])
    if cnt:
        m, c = cnt.most_common(1)[0]
        payee_top = {"payee": m, "cnt": c, "total": total[m]}
    else:
        payee_top = None
    pc = build_payee_conc_signal("CASE", payee_top, "independent-eval", NOW)
    if pc:
        signals.append(pc)
    score = score_signals(signals, vel)
    amount = vel["velocity_24h"]["amount"]
    route = triage(score, amount, signals, auto_score_max=AUTO_SCORE_MAX)
    return {"score": score, "route": route, "vel": vel, "signals": [s["type"] for s in signals]}


def run_controlled_experiment():
    kinds = ["benign"] * 1500 + ["velocity_burst"] * 200 + ["large_amount"] * 150 + ["payee_conc"] * 150
    random.shuffle(kinds)
    rows = []
    for k in kinds:
        _, txs, bl = gen_subject(k)
        r = score_subject(txs, bl)
        rows.append((k, r["route"], r["score"]))

    base_fraud = sum(1 for k, *_ in rows if k != "benign") / len(rows)
    alerted = [(k, r) for k, r, s in rows if r == "investigate"]
    alerted_fraud = sum(1 for k, _ in alerted if k != "benign")
    caught = sum(1 for k, r, s in rows if k != "benign" and r == "investigate")
    total_fraud = sum(1 for k, *_ in rows if k != "benign")
    prec = alerted_fraud / len(alerted) if alerted else 0.0
    rec = caught / total_fraud if total_fraud else 0.0
    print("=== 受控合成实验（2000 主体：500 欺诈种子 + 1500 正常）===")
    print(f"基础欺诈率: {base_fraud:.1%}")
    print(f"告警(route=investigate)数: {len(alerted)}，其中欺诈: {alerted_fraud}（精度 {prec:.1%}）")
    print(f"欺诈召回: {caught}/{total_fraud} = {rec:.1%}")
    print(f"Lift(告警精度/基础率): {prec / base_fraud:.2f}x" if base_fraud else "Lift: n/a")
    by_kind = {}
    for k, r, s in rows:
        if k != "benign":
            by_kind.setdefault(k, [0, 0])
            by_kind[k][1] += 1
            if r == "investigate":
                by_kind[k][0] += 1
    for k, (c, t) in sorted(by_kind.items()):
        print(f"  {k}: 召回 {c}/{t} = {c/t:.1%}")
    fp = sum(1 for k, r, s in rows if k == "benign" and r == "investigate")
    print(f"正常主体误报: {fp}/1500 = {fp/1500:.1%}")
    return rows


def run_bug_probes():
    print("\n=== 缺陷探针 ===")
    baseline = {"ewma_amount": 30.0, "p95_amount": 50.0,
                "hour_histogram": [0] * 24, "tx_count": 100}
    dev = baseline_deviation(baseline, [{"amount": 500.0, "ts": NOW}])
    bonus = baseline_bonus(dev)
    print(f"探针B 单笔大额偏离: dev={dev} bonus={bonus} {'⚠️ 误报(单笔触发)' if bonus else 'OK'}")
    txs = [{"amount": 500.0, "ts": NOW - timedelta(minutes=5 * i)} for i in range(10)]
    vel = compute_velocity(txs, NOW)
    sig = build_tx_signal("C", vel, "r", NOW)
    score = score_signals([sig] if sig else [], vel)
    sig_contrib = sig["confidence"] * 0.4 * 100 if sig else 0
    print(f"探针A velocity临界(1h=10): tx信号贡献={sig_contrib:.0f} + bonus=30 → score={score}（同一证据计两次）")


def run_paysim(csv_path: str = os.path.join(
        os.path.dirname(__file__), "..", "db", "dataset", "paysim.csv")) -> None:
    """PaySim 真实分布验证：每个 nameOrig=一个案件主体（subject_ref），
    isFraud 任一交易为真即案件为欺诈；step=小时粒度→1h/24h velocity。
    暴露：绝对阈值（LARGE_AMOUNT_MIN=2000）在资金移动分布上的误报问题。"""
    import csv as _csv
    from collections import defaultdict
    subs: dict[str, list[dict]] = defaultdict(list)
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in _csv.DictReader(f):
            subs[row["nameOrig"]].append({
                "step": int(row["step"]), "amount": float(row["amount"]),
                "payee": row["nameDest"], "type": row["type"],
                "fraud": int(row["isFraud"]),
            })
    print(f"\n=== PaySim 真实分布（{len(subs)} 主体，{sum(len(v) for v in subs.values())} 笔）===")
    n_fraud = sum(1 for t in subs.values() if any(x["fraud"] for x in t))
    print(f"欺诈主体: {n_fraud}/{len(subs)} = {n_fraud/len(subs):.1%}")
    rows = []
    for orig, txns in subs.items():
        mx = max(t["step"] for t in txns)
        # step→时间：主体最后交易为 NOW，其余按小时回退
        case_txs = [{"amount": t["amount"], "merchant": t["payee"],
                     "ts": NOW - timedelta(hours=mx - t["step"])} for t in txns]
        is_fraud = any(t["fraud"] for t in txns)
        r = score_subject(case_txs)
        rows.append((is_fraud, r["route"], r["score"], orig, len(case_txs)))
    base = n_fraud / len(rows)
    alerted = [(f, r) for f, r, *_ in rows if r == "investigate"]
    if not alerted:
        print(f"案件数: {len(rows)}，零告警——全部路由 noise/auto_release（内核无信号触发）")
    if alerted:
        af = sum(1 for f, _ in alerted if f)
        print(f"告警数: {len(alerted)}，欺诈精度: {af/len(alerted):.1%}")
        print(f"欺诈召回: {sum(1 for f, r, *_ in rows if f and r=='investigate')}/{n_fraud} = "
              f"{sum(1 for f, r, *_ in rows if f and r=='investigate')/n_fraud:.1%}")
        print(f"Lift: {af/len(alerted)/base:.2f}x")
        print(f"正常误报: {sum(1 for f, r, *_ in rows if not f and r=='investigate')}/"
              f"{len(rows)-n_fraud} = {sum(1 for f, r, *_ in rows if not f and r=='investigate')/(len(rows)-n_fraud):.1%}")
        # 按欺诈交易类型分列召回
        from collections import Counter
        typ = Counter()
        for f, r, s, orig, n in rows:
            if f:
                typ[(r == "investigate")] += 1
        print(f"欺诈主体中告警: {typ.get(True, 0)}，未告警(漏检): {typ.get(False, 0)}")


def run_sparkov(path: str = os.path.join(
        os.path.dirname(__file__), "..", "db", "dataset", "sparkov_test.txt")) -> None:
    """Sparkov 卡欺诈测试集（namebrandon/Sparkov_Data_Generation tests/data 合并）：
    customer=subject_ref、unix_ts→1h/24h velocity、category≈mcc、fraud 标签。
    案件口径：客户最后 24h 为裁决窗口，其前历史为基线（对齐 _refresh_baseline 语义）。"""
    from collections import defaultdict
    subs: dict[str, list[dict]] = defaultdict(list)
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("|")
            if len(p) < 9 or p[0] == "customer":
                continue
            subs[p[0]].append({"ts": int(p[3]), "amount": float(p[5]),
                               "fraud": p[6] == "1", "category": p[4]})
    print(f"\n=== Sparkov 卡欺诈测试集（{len(subs)} 客户）===")
    n_fraud = sum(1 for t in subs.values() if any(x["fraud"] for x in t))
    print(f"欺诈客户: {n_fraud}/{len(subs)}")
    rows = []
    for cust, txns in subs.items():
        mx = max(t["ts"] for t in txns)
        base_txs = [t for t in txns if t["ts"] < mx - 86400]
        case_txs = [t for t in txns if t["ts"] >= mx - 86400]
        if not case_txs:
            continue
        bl = None
        if len(base_txs) >= 20:
            amts = sorted(t["amount"] for t in base_txs)
            bl = {"ewma_amount": sum(amts) / len(amts),
                  "p95_amount": amts[int(len(amts) * 0.95)],
                  "hour_histogram": [0] * 24, "tx_count": len(amts)}
        ccase = [{"amount": t["amount"], "merchant": t["category"],
                  "ts": NOW - timedelta(seconds=mx - t["ts"])} for t in case_txs]
        is_fraud = any(t["fraud"] for t in txns)
        r = score_subject(ccase, bl)
        rows.append((is_fraud, r["route"], r["score"], cust, len(case_txs)))
    if not rows:
        print("无有效案件窗口")
        return
    base = sum(1 for f, *_ in rows if f) / len(rows)
    alerted = [(f, r) for f, r, *_ in rows if r == "investigate"]
    if not alerted:
        print(f"案件数: {len(rows)}，零告警——全部路由 noise/auto_release（内核无信号触发）")
    if alerted:
        af = sum(1 for f, _ in alerted if f)
        caught = sum(1 for f, r, *_ in rows if f and r == "investigate")
        print(f"案件数: {len(rows)}，告警: {len(alerted)}，欺诈精度: {af/len(alerted):.1%}")
        print(f"欺诈召回: {caught}/{sum(1 for f,*_ in rows if f)} = {caught/max(sum(1 for f,*_ in rows if f),1):.1%}")
        print(f"Lift: {af/len(alerted)/base:.2f}x")
        print(f"正常误报: {sum(1 for f, r, *_ in rows if not f and r=='investigate')}/"
              f"{len(rows)-sum(1 for f,*_ in rows if f)}")
        for f, r, s, cust, n in rows:
            if f and r != "investigate":
                print(f"  漏检欺诈客户: {cust[:12]} 分数={s} 窗口笔数={n}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="PaySim csv 路径")
    a = ap.parse_args()
    run_controlled_experiment()
    run_bug_probes()
    if os.path.exists(os.path.join(os.path.dirname(__file__), "..", "db", "dataset", "paysim.csv")):
        run_paysim(a.csv if a.csv else os.path.join(
            os.path.dirname(__file__), "..", "db", "dataset", "paysim.csv"))
    if os.path.exists(os.path.join(os.path.dirname(__file__), "..", "db", "dataset", "sparkov_test.txt")):
        run_sparkov()
