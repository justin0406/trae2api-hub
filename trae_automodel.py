# -*- coding: utf-8 -*-
"""`model=auto` 自动任务路由（吸收 autumnsentiment/Trae2api-cn 的设计）。

客户端只发 `model: "auto"`（或完全不传 model）时，按请求形态挑一个具体模型：
  · 带工具 / 图片 / 长上下文 / 代码或排障关键词 → complex（默认 Doubao-Seed-2.1-Pro）
  · 其余短对话 → simple（默认 deepseek-v4.1-flash）
显式模型请求永远原样透传，不做任何改写。两个默认模型都在 CN SOLO 目录里，
因此走 `_routed_solo_key` 对应的 SOLO 通道；可在 settings.features.auto_model
里改成任意模型名（包括国际版模型）。
"""

import json
import re

AUTO_NAMES = frozenset(("auto", "trae-auto", "trae_auto", "auto-model"))

_COMPLEX_RE = re.compile(
    r"(```|^\s*(?:def|class|function|func|import|from|const|let|var|SELECT|"
    r"CREATE\s+TABLE|package|#include)\b|traceback|stack\s*trace|"
    r"重构|报错|异常|编译|算法|架构|单元测试|leetcode|debug|refactor)",
    re.IGNORECASE | re.MULTILINE)


def is_auto_model(name):
    return str(name or "").strip().lower() in AUTO_NAMES


def _payload_chars(payload):
    try:
        blob = payload.get("messages")
        if blob is None:
            blob = payload.get("input")
        if blob is None:
            blob = payload.get("prompt")
        return len(json.dumps(blob or "", ensure_ascii=False))
    except Exception:
        return 0


def _has_image(payload):
    try:
        blob = json.dumps(payload.get("messages") or payload.get("input") or "",
                          ensure_ascii=False)
    except Exception:
        return False
    return ('"image_url"' in blob or '"type": "image"' in blob
            or '"type":"image"' in blob or "data:image/" in blob)


def _text_of(payload):
    try:
        return json.dumps(payload.get("messages") or payload.get("input") or "",
                          ensure_ascii=False)
    except Exception:
        return ""


def classify(payload, config=None):
    """只做分类，不改 payload。返回 {tier, model, reason, chars, has_tools, has_image}。"""
    cfg = config if isinstance(config, dict) else {}
    simple = str(cfg.get("simple") or "deepseek-v4.1-flash").strip()
    complex_model = str(cfg.get("complex") or "Doubao-Seed-2.1-Pro").strip()
    try:
        long_chars = max(1000, int(cfg.get("long_chars") or 12000))
    except (TypeError, ValueError):
        long_chars = 12000
    payload = payload if isinstance(payload, dict) else {}
    has_tools = bool(payload.get("tools")) or bool(payload.get("functions"))
    has_image = _has_image(payload)
    chars = _payload_chars(payload)
    has_code = bool(_COMPLEX_RE.search(_text_of(payload)))
    signals = []
    if has_tools:
        signals.append("tools")
    if has_image:
        signals.append("image")
    if chars >= long_chars:
        signals.append("long_context")
    if has_code:
        signals.append("code_or_debug")
    if signals:
        return {"tier": "complex", "model": complex_model,
                "reason": "+".join(signals), "chars": chars,
                "has_tools": has_tools, "has_image": has_image}
    return {"tier": "simple", "model": simple, "reason": "short_chat",
            "chars": chars, "has_tools": False, "has_image": False}


def resolve_auto_model(payload, config=None):
    """若 payload 的 model 是 auto/缺失则改写为具体模型并返回决策，否则返回 None。"""
    if not isinstance(payload, dict):
        return None
    raw_model = payload.get("model")
    if raw_model not in (None, "") and not is_auto_model(raw_model):
        return None
    cfg = config if isinstance(config, dict) else {}
    if cfg.get("enabled") is False:
        return None
    decision = classify(payload, cfg)
    if not decision.get("model"):
        return None
    payload["model"] = decision["model"]
    return decision
