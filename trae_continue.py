# -*- coding: utf-8 -*-
"""非流式自动续写（auto-continue）。

吸收自 wangqi233/trae2api 的 auto-continue 设计（MIT）：一轮回复如果只产出
了思考、正文被截断/疑似中断（未闭合代码块、最大 token、结尾停在半句），
网关自动追加一次「请继续」请求并把正文/思考拼回同一条响应，避免客户端
拿到一条空正文或半截答案。工具调用轮次永不续写（必须交给客户端执行）。

边界（如实）：
  · 只作用于**非流式**聚合路径；流式响应已经逐帧发给客户端，无法重拼。
  · 最多续写 max_continues 次（默认 3），纯函数判定可单测。
  · 短回答连续两次高度相似时停手（防模型复读）。
"""

import re

MSG_REASONING_ONLY = (
    "Your previous response contained only thinking/reasoning with no actual "
    "output. Please provide your actual response now — either the final answer "
    "text or a tool call. Do not stop after thinking.")
MSG_TRUNCATED = "请继续输出，从你中断的地方继续。不要重复已输出内容，直接接着写。"
MSG_MAX_TOKENS = (
    "Your previous response was cut off (max tokens). Continue exactly from "
    "where you stopped. Do not restart.")

DEFAULT_MAX_CONTINUES = 3
DEFAULT_TEXT_THRESHOLD = 200
DEFAULT_SIMILARITY_THRESHOLD = 0.5

_TRUNCATED_ENDINGS = (
    re.compile(r",\s*$"), re.compile(r"\|\s*$"), re.compile(r"\.\.\.\s*$"),
    re.compile(r"\\\s*$"), re.compile(r"//\s*$"), re.compile(r"#\s*$"),
    re.compile(r"-\s*$"), re.compile(r":\s*$"),
    re.compile(r"：\s*$"), re.compile(r"，\s*$"), re.compile(r"；\s*$"),
    re.compile(r"、\s*$"),
    re.compile(r"(?:^|\n)\s*(?:function|const|let|var|class|if|for|while|"
               r"return|import|export|def|async)\s*$", re.I),
)
_CLEAN_END_RE = re.compile(r"[。.!？?…）」』】>]$")


def is_likely_truncated_text(text):
    """启发式：可见正文是否像被从中间截断。"""
    if not isinstance(text, str):
        return False
    t = text.strip()
    if not t:
        return False
    if t.count("```") % 2 != 0:
        return True
    last100 = t[-100:].strip()
    opens = len(re.findall(r"[\[{(]", last100))
    closes = len(re.findall(r"[\]})]", last100))
    if opens > closes + 2:
        return True
    return any(p.search(last100) for p in _TRUNCATED_ENDINGS)


def normalize_turn_state(raw):
    """把 OpenAI chat.completion / chat message 归一成 turn state。"""
    raw = raw if isinstance(raw, dict) else {}
    message = raw.get("message") if isinstance(raw.get("message"), dict) else raw
    text = message.get("content")
    if isinstance(text, list):
        text = "".join(p.get("text", "") if isinstance(p, dict) else str(p)
                       for p in text)
    text = str(text or "")
    reasoning = str(message.get("reasoning_content")
                    or message.get("reasoning") or "")
    tools = message.get("tool_calls") or []
    finish = raw.get("finish_reason")
    has_tools = bool(tools) or finish == "tool_calls"
    return {
        "text": text,
        "reasoning": reasoning,
        "has_tool_use": has_tools,
        "finish_reason": finish,
        "message_started": bool(text or reasoning or has_tools),
    }


def should_auto_continue(raw_state, continue_count=0, last_short_text=None,
                         enabled=True, max_continues=DEFAULT_MAX_CONTINUES,
                         text_threshold=DEFAULT_TEXT_THRESHOLD,
                         similarity_threshold=DEFAULT_SIMILARITY_THRESHOLD):
    """决定是否续写；返回与 JS 原版同形的 dict（纯函数）。"""
    def _no(reason):
        return {"should_continue": False, "reason": reason,
                "continue_message": None, "finish_reason": None,
                "is_short_response": False, "similarity_stop": False}

    if not enabled:
        return _no("disabled")
    state = normalize_turn_state(raw_state)
    try:
        continue_count = int(continue_count or 0)
        max_continues = int(max_continues)
    except (TypeError, ValueError):
        continue_count, max_continues = 0, DEFAULT_MAX_CONTINUES
    if not state["message_started"]:
        return _no("no_output")
    if state["has_tool_use"]:
        return _no("has_tool_use")
    if continue_count >= max_continues:
        out = _no("cap_reached")
        out["finish_reason"] = "length"
        return out

    text = (state["text"] or "").strip()
    reasoning = state["reasoning"] or ""
    is_short = bool(text) and len(text) < text_threshold

    if is_short and last_short_text:
        overlap = min(len(last_short_text), len(text))
        same = sum(1 for i in range(overlap) if last_short_text[i] == text[i])
        similarity = (same / overlap) if overlap else 0.0
        if similarity > similarity_threshold:
            out = _no("short_repeat")
            out["is_short_response"] = True
            out["similarity_stop"] = True
            return out

    if not text and reasoning:
        return {"should_continue": True, "reason": "reasoning_only",
                "continue_message": MSG_REASONING_ONLY, "finish_reason": None,
                "is_short_response": True, "similarity_stop": False}

    if reasoning and len(reasoning) >= text_threshold and text \
            and len(text) < text_threshold:
        ends_clean = bool(_CLEAN_END_RE.search(text))
        tiny = len(text) < 40
        if is_likely_truncated_text(text) or (tiny and not ends_clean):
            return {"should_continue": True, "reason": "short_after_reasoning",
                    "continue_message": MSG_TRUNCATED, "finish_reason": None,
                    "is_short_response": True, "similarity_stop": False}

    if str(state.get("finish_reason") or "").lower() in ("length", "max_tokens"):
        return {"should_continue": True, "reason": "max_tokens",
                "continue_message": MSG_MAX_TOKENS, "finish_reason": None,
                "is_short_response": False, "similarity_stop": False}

    if text and is_likely_truncated_text(text):
        return {"should_continue": True, "reason": "truncated_text",
                "continue_message": MSG_TRUNCATED, "finish_reason": None,
                "is_short_response": is_short, "similarity_stop": False}
    return _no("complete")


def build_assistant_history_content(raw_state):
    state = normalize_turn_state(raw_state)
    if state["text"] and state["text"].strip():
        return state["text"]
    if state["reasoning"] and state["reasoning"].strip():
        return "[Previous turn ended after reasoning with no user-visible answer.]"
    return ""


def append_continue_turn(messages, raw_state, continue_message):
    """把上一轮 assistant 历史 + 续写指令追加到 messages（原地修改）。"""
    if not isinstance(messages, list) or not continue_message:
        return False
    content = build_assistant_history_content(raw_state)
    if content:
        messages.append({"role": "assistant", "content": content})
    messages.append({"role": "user", "content": continue_message})
    return True


def merge_usage(first, second):
    """合并两轮 usage（按 token 累加；保留其他字段的最新值）。"""
    if not isinstance(first, dict):
        return dict(second or {})
    out = dict(first)
    if isinstance(second, dict):
        for key, value in second.items():
            if isinstance(value, int) and isinstance(out.get(key), int):
                out[key] = out[key] + value
            elif key not in out:
                out[key] = value
    return out


def merge_results(accum, turn):
    """把续写轮产生的 chat.completion 合并进第一轮结果（原地修改）。"""
    if not isinstance(accum, dict) or not isinstance(turn, dict):
        return accum
    try:
        a_msg = accum["choices"][0]["message"]
        a_choice = accum["choices"][0]
    except (KeyError, IndexError, TypeError):
        return accum
    try:
        t_choice = turn["choices"][0]
        t_msg = t_choice["message"]
    except (KeyError, IndexError, TypeError):
        return accum
    a_msg["content"] = (a_msg.get("content") or "") + (t_msg.get("content") or "")
    if t_msg.get("reasoning_content"):
        a_msg["reasoning_content"] = ((a_msg.get("reasoning_content") or "")
                                      + t_msg["reasoning_content"])
    a_choice["finish_reason"] = t_choice.get("finish_reason") or "stop"
    if turn.get("usage") is not None:
        accum["usage"] = merge_usage(accum.get("usage"), turn.get("usage"))
    return accum
