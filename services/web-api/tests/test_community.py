# -*- coding: utf-8 -*-
"""NFR-G-04 社区检测纯函数测试（mcp-core.server.community_detect，无 DB）

标签传播社区检测：合成三角/星型图验证社区发现、确定性、空图降级。
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "mcp-core"))


def _edge(a, b, etype="SAME_PAYEE"):
    return {"src_node": a, "dst_node": b, "edge_type": etype}


_COMMUNITY_CACHE = {}


def _import_community():
    """模块级单例加载（避免 importlib 重复 exec 副作用——mcp-core server.py 顶层
    有 FastMCP 实例化，重复加载会累积全局状态干扰确定性）"""
    if "cd" not in _COMMUNITY_CACHE:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "mcp_core_server", os.path.join(
                os.path.dirname(__file__), "..", "..", "mcp-core", "server.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _COMMUNITY_CACHE["cd"] = mod.community_detect
    return _COMMUNITY_CACHE["cd"]


def test_community_two_cliques():
    """两个分离团伙 → 2 个社区，各 3 成员（标签传播正确划分）"""
    cd = _import_community()
    rows = [
        _edge("A1", "A2"), _edge("A2", "A3"), _edge("A3", "A1"),   # 三角 1
        _edge("B1", "B2"), _edge("B2", "B3"), _edge("B3", "B1"),   # 三角 2
    ]
    out = cd(rows, iterations=50)
    assert out["community_count"] == 2
    assert out["largest_size"] == 3
    assert out["top3"] == [3, 3]


def test_community_star_center():
    """星型（1 中心 5 叶）→ 1 社区 6 成员"""
    cd = _import_community()
    rows = [_edge("C", f"L{i}") for i in range(5)]
    out = cd(rows, iterations=50)
    assert out["community_count"] == 1
    assert out["largest_size"] == 6


def test_community_empty_degraded():
    cd = _import_community()
    out = cd([])
    assert out["degraded"] is False
    assert out["community_count"] == 0


def test_community_deterministic():
    """确定性种子：同输入两次结果一致（可复现）"""
    cd = _import_community()
    rows = [_edge("X", "Y"), _edge("Y", "Z"), _edge("Z", "X"),
            _edge("P", "Q"), _edge("Q", "R")]
    a = cd(rows, iterations=30)
    b = cd(rows, iterations=30)
    assert a == b


def test_community_chain_connected():
    """链状（无环）：标签传播可能沿链分裂（算法特性，社区数 ≤3），
    但最大社区须含 ≥3/4 节点（连通性大体保持）"""
    cd = _import_community()
    rows = [_edge("N1", "N2"), _edge("N2", "N3"), _edge("N3", "N4")]
    out = cd(rows, iterations=60)
    assert out["largest_size"] >= 3, "链状图最大社区应含至少 3 节点（连通性保持）"
    assert out["community_count"] <= 3, "链分裂至多 3 社区（标签传播特性）"
