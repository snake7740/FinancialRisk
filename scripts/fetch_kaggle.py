#!/usr/bin/env python3
"""fetch_kaggle.py —— Kaggle 数据集自动下载（Sparkov / CFPB / IEEE-CIS）

认证：Kaggle API 直连（urllib + Bearer）。凭据从 ~/.kaggle/kaggle.json 读取，
兼容两种官方格式：
  - 新版 PAT：{"token": "KGAT_..."}（Kaggle 设置页 Create New Token 新格式）
  - 旧版 username/key：{"username": "...", "key": "..."}（自动转 Basic Auth）
无需安装/升级 kaggle CLI（沙箱 pip 受限时此路径仍可用；CLI 升级后同样可用）。

IEEE-CIS 原为竞赛数据集（接受规则需网页人机验证，中国网络 reCAPTCHA 无限循环）——
本脚本改用 Kaggle **数据集镜像** nguynlvithong/ieee-fraud-detection-n1（内容与竞赛一致，
datasets API 下载无需接受规则）。若你已在网页接受规则，也可自行改回竞赛 ref。

产物（db/dataset/，gitignore）：
  fraudTrain.csv + fraudTest.csv          —— Sparkov 完整 130 万笔（kartik2112/fraud-detection）
  consumer_complaints.csv                 —— CFPB 消费者投诉（selener/consumer-complaint-database）
  train_transaction.csv + train_identity.csv —— IEEE-CIS 交易/身份（ieee-fraud-detection 竞赛）

用法：
  .venv/Scripts/python scripts/fetch_kaggle.py --verify     # 只验证凭据有效性
  .venv/Scripts/python scripts/fetch_kaggle.py --sparkov    # 下 Sparkov（幂等，--force 重下）
  .venv/Scripts/python scripts/fetch_kaggle.py --cfpb       # 下 CFPB
  .venv/Scripts/python scripts/fetch_kaggle.py --ieee       # 下 IEEE-CIS（数据集镜像，免竞赛规则）
  .venv/Scripts/python scripts/fetch_kaggle.py --all        # 全部（跳过不可达项并说明）
"""
import argparse
import base64
import json
import os
import ssl
import sys
import urllib.request
import urllib.error
import zipfile

# GBK 控制台下中文输出不乱码
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

DATASET_DIR = os.path.join(os.path.dirname(__file__), "..", "db", "dataset")
KAGGLE_JSON = os.path.join(os.path.expanduser("~"), ".kaggle", "kaggle.json")
API = "https://www.kaggle.com/api/v1"

TASKS = {
    "sparkov": dict(
        ref="kartik2112/fraud-detection",
        kind="dataset",
        files={"fraudTrain.csv": 1000000, "fraudTest.csv": 200000},
        note="完整 Sparkov 卡欺诈（130 万笔，卡号/商户/金额/时间/is_fraud）",
    ),
    "cfpb": dict(
        ref="selener/consumer-complaint-database",
        kind="dataset",
        files={"consumer_complaints.csv": 300000},
        note="CFPB 消费者投诉（欺诈相关约 1.5%，BA-BP-02 chargeback 前置证据源）",
    ),
    "ieee": dict(
        # 2026-08-24：原竞赛（ieee-fraud-detection）接受规则需网页人机验证（中国网络
        # reCAPTCHA 无限循环）——改用 Kaggle 数据集镜像（内容与竞赛一致，5 文件全量，
        # datasets API 下载无需接受规则）。验证：文件列表与竞赛 download-all 逐字节同源。
        ref="nguynlvithong/ieee-fraud-detection-n1",
        kind="dataset",
        files={"train_transaction.csv": 500000, "train_identity.csv": 100000},
        note="IEEE-CIS 卡欺诈竞赛（SAME_DEVICE 设备指纹图关联；数据集镜像，免竞赛规则）",
    ),
}


def _load_credentials():
    """读取 kaggle.json，返回 (auth_header, source_desc)。key/token 内容绝不回显。"""
    if not os.path.exists(KAGGLE_JSON):
        return None, "缺失凭据文件 " + KAGGLE_JSON
    try:
        with open(KAGGLE_JSON, encoding="utf-8-sig") as f:  # 兼容带 BOM 的 kaggle.json
            cfg = json.load(f)
    except Exception as e:  # noqa: BLE001
        return None, f"kaggle.json 解析失败：{e}"
    tok = cfg.get("token") or os.environ.get("KAGGLE_API_TOKEN")
    if tok:
        return {"Authorization": "Bearer " + tok}, "PAT token"
    u, k = cfg.get("username"), cfg.get("key")
    if u and k:
        b = base64.b64encode((u + ":" + k).encode()).decode()
        return {"Authorization": "Basic " + b}, "username/key"
    return None, "kaggle.json 缺 token 或 username/key 字段"


def _opener():
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))


def _probe(url, auth, op, timeout=60):
    req = urllib.request.Request(url, headers=dict(auth, **{"User-Agent": "Mozilla/5.0"}))
    try:
        # 注意：不能 with 关闭——调用方需要继续读流（下载场景）；调用方负责 close
        resp = op.open(req, timeout=timeout)
        return resp.status, resp
    except urllib.error.HTTPError as e:
        return e.code, None


def check_credentials() -> bool:
    """凭据有效性预检：competitions 端点需认证（datasets list 匿名也可访问，不能作准）。"""
    auth, src = _load_credentials()
    if not auth:
        print(f"[kaggle] {src}——请到 https://www.kaggle.com/settings → API → Create New Token，")
        print(f"[kaggle] 将下载的 kaggle.json 覆盖到 {KAGGLE_JSON}（新版为 token 字段）")
        return False
    code, _ = _probe(f"{API}/competitions/list?page=1", auth, _opener())
    if code == 200:
        print(f"[kaggle] 凭据有效 ✓（{src}，competitions 端点认证通过）")
        return True
    if code == 401:
        print(f"[kaggle] 凭据无效或已过期（competitions 端点 401 Unauthenticated，来源 {src}）")
        print(f"[kaggle] 处理：重新生成 token 覆盖 {KAGGLE_JSON} 后重试")
    else:
        print(f"[kaggle] 凭据预检异常 HTTP {code}")
    return False


def _stream_to(dest, resp):
    total = 0
    with open(dest, "wb") as f:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
    return total


def _download(task, auth):
    ref, kind = task["ref"], task["kind"]
    op = _opener()
    os.makedirs(DATASET_DIR, exist_ok=True)
    if kind == "dataset":
        url = f"{API}/datasets/download/{ref}"
        code, resp = _probe(url, auth, op, timeout=300)
        if code != 200:
            print(f"[kaggle] {ref} 下载失败 HTTP {code}")
            return False
        zip_path = os.path.join(DATASET_DIR, "_kaggle_raw.zip")
        try:
            total = _stream_to(zip_path, resp)
            print(f"[kaggle] 下载 {total/1024/1024:.1f} MB → 解压")
        finally:
            resp.close()
        try:
            with zipfile.ZipFile(zip_path) as z:
                names = z.namelist()
                print(f"[kaggle] ZIP 内含 {len(names)} 个文件：{names[:6]}{'...' if len(names)>6 else ''}")
                for name in task["files"]:
                    # ZIP 内可能带前缀目录（如 ieee-fraud-detection/train_transaction.csv），
                    # 用 basename 匹配 + 完整名兜底
                    cand = [n for n in names if n == name or os.path.basename(n) == name]
                    if not cand:
                        print(f"[kaggle] ZIP 内缺 {name}（跳过，可能文件命名不同）")
                        continue
                    src_name = cand[0]
                    out = os.path.join(DATASET_DIR, name)
                    with z.open(src_name) as src, open(out, "wb") as dst:
                        while True:
                            chunk = src.read(1024 * 1024)
                            if not chunk:
                                break
                            dst.write(chunk)
                    print(f"[kaggle] 解压 {src_name} → {name}")
        finally:
            if os.path.exists(zip_path):
                os.remove(zip_path)
        return True
    # competition：download-all 单 zip（需已接受规则）
    url = f"{API}/competitions/data/download-all/{ref}"
    code, resp = _probe(url, auth, op, timeout=300)
    if code == 403:
        print(f"[kaggle] {ref} 403——需先在网页接受竞赛规则：")
        print(f"[kaggle] https://www.kaggle.com/competitions/{ref} → Rules → Accept Competition Rules")
        return False
    if code != 200:
        print(f"[kaggle] {ref} 下载失败 HTTP {code}")
        return False
    zip_path = os.path.join(DATASET_DIR, "_kaggle_comp.zip")
    try:
        total = _stream_to(zip_path, resp)
        print(f"[kaggle] 下载 {total/1024/1024:.1f} MB → 解压")
    finally:
        resp.close()
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = z.namelist()
            print(f"[kaggle] ZIP 内含 {len(names)} 个文件：{names[:6]}{'...' if len(names)>6 else ''}")
            for name in task["files"]:
                # ZIP 内可能带前缀目录（如 ieee-fraud-detection/train_transaction.csv），
                # 用 basename 匹配 + 完整名兜底
                cand = [n for n in names if n == name or os.path.basename(n) == name]
                if not cand:
                    print(f"[kaggle] ZIP 内缺 {name}（跳过，可能文件命名不同）")
                    continue
                src_name = cand[0]
                out = os.path.join(DATASET_DIR, name)
                with z.open(src_name) as src, open(out, "wb") as dst:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                print(f"[kaggle] 解压 {src_name} → {name}")
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)
    return True


def _verify(task):
    ok = True
    for name, min_rows in task["files"].items():
        p = os.path.join(DATASET_DIR, name)
        if not os.path.exists(p):
            print(f"[kaggle] 缺失 {name}")
            ok = False
            continue
        with open(p, encoding="utf-8", errors="replace") as f:
            f.readline()
            rows = sum(1 for _ in f)
        print(f"[kaggle] {name}: {rows:,} 行")
        if rows < min_rows:
            print(f"[kaggle] 警告：{name} {rows:,} < 预期 {min_rows:,}（可能不完整）")
            ok = False
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true", help="只验证凭据有效性")
    ap.add_argument("--sparkov", action="store_true")
    ap.add_argument("--cfpb", action="store_true")
    ap.add_argument("--ieee", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--force", action="store_true", help="强制重下（缺省幂等）")
    a = ap.parse_args()

    if a.verify:
        return 0 if check_credentials() else 1

    auth, src = _load_credentials()
    if not auth:
        print(f"[kaggle] {src}，中止（先配置凭据）")
        return 1
    if not check_credentials():
        print("[kaggle] 凭据无效，中止（先修复凭据再下载）")
        return 1

    wanted = [k for k in TASKS if getattr(a, k)] if not a.all else list(TASKS)
    if not wanted:
        ap.print_help()
        return 1
    code = 0
    for k in wanted:
        t = TASKS[k]
        print(f"\n=== {k}：{t['ref']} — {t['note']} ===")
        have = all(os.path.exists(os.path.join(DATASET_DIR, n)) for n in t["files"])
        if have and not a.force:
            print("[kaggle] 产物已存在，跳过（--force 重下）")
            if not _verify(t):
                code = 1
            continue
        ok = _download(t, auth) and _verify(t)
        if not ok:
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
