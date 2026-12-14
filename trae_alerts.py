# -*- coding: utf-8 -*-
"""风控 / 额度事件 Webhook 告警。

吸收自 workbuddy2api-hub / raccoon2api-hub 的 `_alert_webhook`：
  · 事件：risk（4015/4019 风控）、quota_exhausted（4008）、rate_limited（4011）、
    account_disabled（会话失效被停用）、webhook_test。
  · 载荷格式：json（原文）/ feishu（飞书机器人）/ wecom（企业微信机器人）。
  · 同一 (event, uid) 在去重窗口内只发一次；异步入队发送，不阻塞推理请求。
  · 配置来自 settings.json 的 `alerts`（或环境变量 TRAE_ALERT_WEBHOOK_URL）。
"""

import datetime
import json
import threading
import time
import urllib.request

try:
    import trae_socks5
except Exception:                                   # pragma: no cover
    trae_socks5 = None

_LOCK = threading.Lock()
_SENT = {}
_DEFAULT_DEDUP = 1800.0
_MAX_DEDUP_ENTRIES = 512


def _kind(value):
    kind = str(value or "").strip().lower()
    return kind if kind in ("json", "feishu", "wecom") else "json"


def reset_dedup():
    with _LOCK:
        _SENT.clear()


def build_payload(kind, event, message, uid=""):
    kind = _kind(kind)
    text = "[trae2api-hub] %s%s\n%s" % (event,
                                       (" uid=" + str(uid)) if uid else "",
                                       str(message or "")[:500])
    if kind == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if kind == "wecom":
        return {"msgtype": "text", "text": {"content": text}}
    return {
        "source": "trae2api-hub",
        "event": str(event),
        "uid": str(uid or ""),
        "message": str(message or "")[:500],
        "text": text,
        "time": datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
    }


def _post(url, payload, proxy="", timeout=8):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    opener = (trae_socks5.build_opener(proxy) if proxy and trae_socks5
              else None)
    if opener is not None:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(4096)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read(4096)


def emit(event, message, uid="", config=None, log=None, transport=None,
         background=True):
    """发送告警；同事件同账号在去重窗口内只发一次。返回是否真正入队发送。"""
    cfg = config or {}
    url = str(cfg.get("webhook_url") or cfg.get("alert_webhook_url") or "").strip()
    if not url:
        return False
    if event == "risk" and cfg.get("on_risk") is False:
        return False
    if event in ("quota_exhausted", "rate_limited") \
            and cfg.get("on_quota") is False:
        return False
    if event == "account_disabled" and cfg.get("on_disable") is False:
        return False
    try:
        dedup = float(cfg.get("dedup_seconds", _DEFAULT_DEDUP) or 0.0)
    except (TypeError, ValueError):
        dedup = _DEFAULT_DEDUP
    key = "%s|%s" % (event, uid or "-")
    now = time.time()
    with _LOCK:
        if dedup > 0.0 and now - float(_SENT.get(key, 0.0)) < dedup:
            return False
        _SENT[key] = now
        if len(_SENT) > _MAX_DEDUP_ENTRIES:
            for old in list(_SENT)[:len(_SENT) // 2]:
                _SENT.pop(old, None)
    payload = build_payload(cfg.get("webhook_kind"), event, message, uid)
    proxy = str(cfg.get("proxy") or "").strip()
    sender = transport or _post

    def _send():
        try:
            sender(url, payload, proxy) if transport is None \
                else sender(url, payload)
        except Exception as exc:                    # noqa: BLE001
            if log:
                try:
                    log("webhook 告警发送失败：%r" % exc, level="WARN",
                        tag="alerts")
                except Exception:
                    pass

    if background:
        threading.Thread(target=_send, daemon=True).start()
    else:
        _send()
    return True
