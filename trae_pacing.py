# -*- coding: utf-8 -*-
"""账号级出站节拍控制（最小间隔 + 随机抖动）。

吸收自 liaohuiwen666/TRAE2API 的「轻量聊天节奏控制」（同一账号的请求串行 +
约 400ms 间隔 + 随机抖动，限流后加大间隔）与 workbuddy2api-hub 的「账号级
出站最小间隔与抖动」。实现上只预约**发起时刻**，不占着锁等待，也不限制
base 账号池已有的并发闸门（max_inflight）。

默认间隔 0（关闭）：是否开启由 settings.features.account_pacing 决定。
"""

import random
import threading
import time


class AccountPacer(object):
    def __init__(self, clock=None, sleep=None, rng=None):
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._rng = rng if rng is not None else random.Random()
        self._lock = threading.Lock()
        self._next_at = {}

    def reset(self):
        with self._lock:
            self._next_at.clear()

    def snapshot(self):
        now = self._clock()
        with self._lock:
            return {uid: round(max(0.0, at - now), 3)
                    for uid, at in self._next_at.items() if at > now}

    def wait(self, uid, min_interval_ms=0, jitter_ms=0):
        """预约并等待到该账号的下一个允许发起时刻；返回实际等待秒数。"""
        uid = str(uid or "")
        try:
            base = max(0.0, float(min_interval_ms or 0.0) / 1000.0)
            jitter = max(0.0, float(jitter_ms or 0.0) / 1000.0)
        except (TypeError, ValueError):
            base, jitter = 0.0, 0.0
        if base <= 0.0 and jitter <= 0.0:
            return 0.0
        extra = 0.0
        if jitter > 0.0:
            uniform = getattr(self._rng, "uniform", None)
            extra = (float(uniform(0.0, jitter)) if callable(uniform)
                     else float(self._rng()) * jitter)
        gap = base + max(0.0, extra)
        with self._lock:
            now = self._clock()
            start = max(now, float(self._next_at.get(uid, 0.0)))
            self._next_at[uid] = start + gap
            if len(self._next_at) > 2048:
                cutoff = now - 60.0
                for old in [k for k, v in self._next_at.items() if v <= cutoff
                            and k != uid]:
                    self._next_at.pop(old, None)
        delay = max(0.0, start - now)
        if delay > 0.0:
            self._sleep(delay)
        return delay


PACER = AccountPacer()
