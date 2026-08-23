#!/usr/bin/env python3
"""fetch_sparkov.py —— 完整 Sparkov 卡欺诈数据集自动获取 + 解压 + 校验（自动化闭环）

来源：Kaggle API 匿名下载（kartik2112/fraud-detection，CC0）
  https://www.kaggle.com/api/v1/datasets/download/kartik2112/fraud-detection
外网经代理 127.0.0.1:7078（Python/OpenSSL；curl/schannel 在沙箱不可用）。
产物：db/dataset/fraudTrain.csv + db/dataset/fraudTest.csv（完整 130 万笔，含客户 30 天历史）。

用法：
  .venv/Scripts/python scripts/fetch_sparkov.py
  幂等：已存在完整文件则跳过；--force 强制重下。
"""
import argparse
import os
import sys
import zipfile
import urllib.request

DATASET_DIR = os.path.join(os.path.dirname(__file__), "..", "db", "dataset")
KAGGLE_ZIP_URL = "https://www.kaggle.com/api/v1/datasets/download/kartik2112/fraud-detection"
PROXY = "http://127.0.0.1:7078"
TRAIN = "fraudTrain.csv"
TEST = "fraudTest.csv"
MIN_TRAIN_ROWS = 1000000   # 完整 fraudTrain ~129 万笔；低于此视为不完整/超时截断
MIN_TEST_ROWS = 200000     # 完整 fraudTest ~55 万笔


def _opener():
    ph = urllib.request.ProxyHandler({"http": PROXY, "https": PROXY})
    return urllib.request.build_opener(ph)


def download_zip(dest: str) -> None:
    print(f"[fetch] 下载 {KAGGLE_ZIP_URL}")
    op = _opener()
    req = urllib.request.Request(KAGGLE_ZIP_URL, headers={"User-Agent": "Mozilla/5.0"})
    with op.open(req, timeout=300) as resp, open(dest, "wb") as f:
        total = 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
    print(f"[fetch] 已下载 ZIP {total/1024/1024:.1f} MB -> {dest}")


def extract(zip_path: str) -> None:
    with zipfile.ZipFile(zip_path) as z:
        for name in (TRAIN, TEST):
            if name not in z.namelist():
                print(f"[fetch] 错误：ZIP 内缺 {name}（列: {z.namelist()}）")
                sys.exit(1)
        print("[fetch] ZIP 内含:", ", ".join(z.namelist()))
        for name in (TRAIN, TEST):
            out = os.path.join(DATASET_DIR, name)
            print(f"[fetch] 解压 {name} ...")
            with z.open(name) as src, open(out, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)


def verify() -> bool:
    ok = True
    for name, min_rows in ((TRAIN, MIN_TRAIN_ROWS), (TEST, MIN_TEST_ROWS)):
        p = os.path.join(DATASET_DIR, name)
        if not os.path.exists(p):
            print(f"[fetch] 缺失 {name}")
            ok = False
            continue
        with open(p, encoding="utf-8", errors="replace") as f:
            header = f.readline().strip()
            rows = sum(1 for _ in f)
        print(f"[fetch] {name}: {rows:,} 行；表头: {header[:90]}...")
        if rows < min_rows:
            print(f"[fetch] 警告：{name} 行数 {rows:,} < 预期 {min_rows:,}（可能不完整）")
            ok = False
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="强制重下")
    a = ap.parse_args()
    os.makedirs(DATASET_DIR, exist_ok=True)
    train_p, test_p = (os.path.join(DATASET_DIR, n) for n in (TRAIN, TEST))
    if not a.force and os.path.exists(train_p) and os.path.exists(test_p):
        print("[fetch] 已存在完整文件，跳过下载（--force 重下）")
        return 0 if verify() else 1
    zip_path = os.path.join(DATASET_DIR, "sparkov_raw.zip")
    try:
        download_zip(zip_path)
        extract(zip_path)
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)
            print("[fetch] 已清理 ZIP 临时文件")
    return 0 if verify() else 1


if __name__ == "__main__":
    sys.exit(main())
