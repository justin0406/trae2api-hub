# -*- coding: utf-8 -*-
"""进程内实时流量指标（60 秒环形桶）。

吸收自 workbuddy2api-hub / raccoon2api-hub 的 `_LiveUsage`（niyou 上游改造）：
只保留网关/看板真正需要的四个数——RPM、TPM、进行中对话数、窗口内失败数。
不读日志、不带账号标识、不落盘，纯内存 O(窗口) 计算。
"""

import threading
import time


class LiveUsage(object):
    WINDOW = 60

    def __init__(self, window=WINDOW, clock=None):
        self.window = max(2, int(window))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._slots = [None] * self.window
        self._active = 0

    def _slot(self, now):
        idx = int(now) % self.window
        slot = self._slots[idx]
        if not slot or slot[0] != int(now):
            slot = self._slots[idx] = [int(now), 0, 0, 0]
        return slot

    def add_completed(self, tokens=0):
        """记录一次成功完成的推理请求及其总 token 数。"""
        count = max(0, int(tokens or 0))
        with self._lock:
            slot = self._slot(self._clock())
            slot[1] += 1
            slot[2] += count

    # 兼容别名（raccoon 命名）
    note_request = add_completed

    def add_error(self):
        """记录一次失败请求（仅计入失败桶，不计入 RPM）。"""
        with self._lock:
            slot = self._slot(self._clock())
            slot[3] += 1

    def begin_chat(self):
        with self._lock:
            self._active += 1

    def end_chat(self):
        with self._lock:
            self._active = max(0, self._active - 1)

    def chat_delta(self, delta):
        """兼容 raccoon _LiveUsage 命名：active 计数增减。"""
        with self._lock:
            self._active = max(0, self._active + int(delta))

    def snapshot(self):
        now = int(self._clock())
        with self._lock:
            recent = [b for b in self._slots
                      if b and 0 <= now - b[0] < self.window]
            return {
                "rpm": sum(b[1] for b in recent),
                "tpm": sum(b[2] for b in recent),
                "failed": sum(b[3] for b in recent),
                "active_chats": self._active,
                "window_seconds": self.window,
            }

    def reset(self):
        with self._lock:
            self._slots = [None] * self.window
            self._active = 0


LIVE = LiveUsage()
