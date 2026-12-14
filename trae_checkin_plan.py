# -*- coding: utf-8 -*-
"""随机签到排程（每账号每日随机时刻、账号间最小间隔）。

吸收自 liaohuiwen666/TRAE2API v1.1.0 / v1.2.0 的随机签到设计（MIT）：
  · 默认关闭（opt-in），开启后在窗口内为每个账号分配一个随机时刻，任意两个
    账号的间隔不小于 min_gap（窗口装不下时自动压缩间隔并在计划里如实标记）。
  · 每日计划落盘 `checkin_plan.json`；当天中途新增的账号顺延到次日，不移动
    已有账号的时刻。
  · 失败的条目保持 pending，下次轮询按 retry_gap 退避补签；已签到的标记 done。
  · 窗口按北京时间（UTC+8）计算，与服务器本地时区无关。
"""

import datetime
import json
import os
import random
import threading
import time

_BEIJING = datetime.timezone(datetime.timedelta(hours=8))
DEFAULT_WINDOW_START = "06:00"
DEFAULT_WINDOW_MINUTES = 900
DEFAULT_MIN_GAP_MINUTES = 10
DEFAULT_RETRY_GAP_SECONDS = 600
PLAN_FILE_NAME = "checkin_plan.json"


def normalize_hhmm(value, default=DEFAULT_WINDOW_START):
    text = str(value or "").strip()
    parts = text.split(":")
    try:
        if len(parts) != 2:
            raise ValueError
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
        return "%02d:%02d" % (hour, minute)
    except (TypeError, ValueError):
        return default


def _hhmm_minutes(text):
    hour, minute = (int(x) for x in text.split(":", 1))
    return hour * 60 + minute


def _minutes_hhmm(minutes):
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def _beijing_now(now=None):
    ts = time.time() if now is None else float(now)
    return datetime.datetime.fromtimestamp(ts, _BEIJING)


def effective_gap(count, window_seconds, min_gap_seconds):
    """返回 (effective_gap, compressed)；窗口放不下时压缩到最大可行间隔。"""
    if count <= 1:
        return float(min_gap_seconds), False
    maximum = window_seconds / float(count - 1)
    if min_gap_seconds > maximum:
        return maximum, True
    return float(min_gap_seconds), False


def build_plan(account_ids, now=None, window_start=DEFAULT_WINDOW_START,
               window_minutes=DEFAULT_WINDOW_MINUTES,
               min_gap_minutes=DEFAULT_MIN_GAP_MINUTES, rng=None):
    """生成某一天的随机签到计划（纯函数 + 可注入 rng，便于单测）。"""
    current = _beijing_now(now)
    start = normalize_hhmm(window_start)
    start_min = _hhmm_minutes(start)
    try:
        window_minutes = max(1, int(window_minutes))
    except (TypeError, ValueError):
        window_minutes = DEFAULT_WINDOW_MINUTES
    end_min = min(24 * 60, start_min + window_minutes)
    window_seconds = max(0, (end_min - start_min) * 60)
    try:
        min_gap_seconds = max(0.0, float(min_gap_minutes) * 60.0)
    except (TypeError, ValueError):
        min_gap_seconds = DEFAULT_MIN_GAP_MINUTES * 60.0
    ids = list(dict.fromkeys(str(x) for x in (account_ids or []) if str(x)))
    count = len(ids)
    rnd = rng or random.SystemRandom()
    uniform = getattr(rnd, "uniform", None)

    def _rand():
        if callable(uniform):
            return float(uniform(0.0, 1.0))
        return float(rnd())

    entries = []
    gap, compressed = effective_gap(count, window_seconds, min_gap_seconds)
    if count:
        slack = max(0.0, window_seconds - (count - 1) * gap)
        weights = [_rand() for _ in range(count + 1)]
        total = sum(weights) or 1.0
        base = int(current.replace(hour=0, minute=0, second=0,
                                   microsecond=0).timestamp()) + start_min * 60
        if count == 1:
            offsets = [weights[0] / total * window_seconds]
        else:
            offsets = []
            acc = 0.0
            for idx in range(count):
                acc += weights[idx] / total * slack
                offsets.append(acc + idx * gap)
        shuffled = list(ids)
        try:
            rnd.shuffle(shuffled)
        except AttributeError:
            random.Random(int(_rand() * 1e9)).shuffle(shuffled)
        for account_id, offset in zip(shuffled, offsets):
            at = base + offset
            entries.append({
                "account_id": account_id,
                "at": at,
                "time": _beijing_now(at).strftime("%H:%M:%S"),
                "done": False,
                "result": "",
            })
        entries.sort(key=lambda row: row["at"])
    return {
        "date": current.date().isoformat(),
        "timezone": "Asia/Shanghai",
        "window_start": start,
        "window_end": _minutes_hhmm(end_min),
        "window_minutes": window_minutes,
        "min_gap_seconds": min_gap_seconds,
        "effective_gap_seconds": gap,
        "compressed": compressed,
        "entries": entries,
        "deferred_account_ids": [],
        "generated_at": int(time.time()),
    }


def plan_path(usage_dir):
    explicit = os.environ.get("TRAE_CHECKIN_PLAN_FILE")
    if explicit:
        return explicit
    return os.path.join(usage_dir or ".", PLAN_FILE_NAME)


def load_plan(usage_dir):
    try:
        with open(plan_path(usage_dir), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except Exception:
        pass
    return None


def save_plan(usage_dir, plan):
    path = plan_path(usage_dir)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def today_plan(account_ids, usage_dir, schedule, now=None, rng=None,
               persist=True):
    """取今天计划；缺失/过期则重新生成，新账号记入 deferred（次日生效）。"""
    current = _beijing_now(now)
    today = current.date().isoformat()
    plan = load_plan(usage_dir)
    if not plan or plan.get("date") != today:
        plan = build_plan(
            account_ids, now=now,
            window_start=(schedule or {}).get("window_start", DEFAULT_WINDOW_START),
            window_minutes=(schedule or {}).get("window_minutes",
                                                DEFAULT_WINDOW_MINUTES),
            min_gap_minutes=(schedule or {}).get("min_gap_minutes",
                                                 DEFAULT_MIN_GAP_MINUTES),
            rng=rng)
        if persist:
            save_plan(usage_dir, plan)
        return plan
    known = {str(e.get("account_id")) for e in plan.get("entries") or []}
    deferred = {str(x) for x in (plan.get("deferred_account_ids") or [])}
    missing = [str(a) for a in (account_ids or [])
               if str(a) not in known and str(a) not in deferred]
    if missing:
        plan["deferred_account_ids"] = sorted(deferred.union(missing))
        if persist:
            save_plan(usage_dir, plan)
    return plan


def plan_status(plan):
    """看板/接口用的脱敏摘要。"""
    plan = plan or {}
    entries = plan.get("entries") or []
    due_done = sum(1 for e in entries if e.get("done"))
    return {
        "date": plan.get("date") or "",
        "timezone": plan.get("timezone") or "Asia/Shanghai",
        "window_start": plan.get("window_start") or "",
        "window_end": plan.get("window_end") or "",
        "min_gap_seconds": plan.get("min_gap_seconds") or 0,
        "effective_gap_seconds": plan.get("effective_gap_seconds") or 0,
        "compressed": bool(plan.get("compressed")),
        "entries": [
            {"uidHash": e.get("account_id", "")[:8], "time": e.get("time"),
             "done": bool(e.get("done")), "result": e.get("result") or ""}
            for e in entries
        ],
        "done": due_done,
        "total": len(entries),
        "deferred": list(plan.get("deferred_account_ids") or []),
    }


def run_due(pool, usage_dir, schedule, claim_fn=None, now=None, log=None,
            save=True, retry_gap_seconds=DEFAULT_RETRY_GAP_SECONDS):
    """执行今天所有到点且未完成的签到条目；返回本轮摘要。"""
    import trae_tasks
    import trae_accounts
    current_ts = time.time() if now is None else float(now)
    claim = claim_fn or trae_tasks.run_checkin
    accounts = list(getattr(pool, "accounts", []) or [])
    by_uid = {str(a.uid): a for a in accounts}
    eligible = []
    for a in accounts:
        try:
            if trae_accounts.is_enterprise_account(a):
                continue
        except Exception:
            pass
        try:
            if getattr(a, "realm", "cn") != "cn":
                continue
            if trae_tasks.checkin_enabled(a):
                eligible.append(str(a.uid))
        except Exception:
            continue
    plan = today_plan(eligible, usage_dir, schedule, now=current_ts,
                      persist=save)
    summary = {"date": plan.get("date"), "ran": [], "ok": 0, "already": 0,
               "failed": 0, "disabled": 0, "pending": 0, "skipped": 0}
    dirty = False
    now_label = _beijing_now(current_ts).strftime("%Y-%m-%d %H:%M:%S")
    for entry in plan.get("entries") or []:
        if entry.get("done") or float(entry.get("at") or 0) > current_ts:
            continue
        uid = str(entry.get("account_id") or "")
        account = by_uid.get(uid)
        if account is None:
            entry["done"] = True
            entry["result"] = "disabled"
            summary["disabled"] += 1
            dirty = True
            continue
        try:
            enabled = trae_tasks.checkin_enabled(account)
        except Exception:
            enabled = False
        if not enabled:
            entry["done"] = True
            entry["result"] = "disabled"
            summary["disabled"] += 1
            dirty = True
            continue
        last_attempt = float(entry.get("last_attempt_at") or 0)
        if last_attempt and current_ts - last_attempt < retry_gap_seconds:
            summary["pending"] += 1
            continue
        entry["last_attempt_at"] = current_ts
        entry["attempts"] = int(entry.get("attempts") or 0) + 1
        dirty = True
        try:
            res = claim(account)
        except Exception as exc:                    # noqa: BLE001
            res = {"ok": False, "message": str(exc)[:200]}
        summary["ran"].append(uid[:8])
        if res.get("ok"):
            entry["done"] = True
            entry["result"] = "ok"
            if res.get("already"):
                summary["already"] += 1
            else:
                summary["ok"] += 1
        else:
            entry["result"] = "failed"
            entry["error"] = str(res.get("message") or res.get("error")
                                 or "failed")[:200]
            summary["failed"] += 1
            if log:
                log("随机签到失败 %s: %s" % (uid[:8], entry["error"]),
                    level="WARN", tag="tasks")
        if log:
            log("随机签到 %s（计划 %s）-> %s"
                % (uid[:8], entry.get("time"), entry.get("result")),
                tag="tasks")
    if dirty and save:
        save_plan(usage_dir, plan)
    summary["pending"] += sum(
        1 for e in (plan.get("entries") or [])
        if not e.get("done") and float(e.get("at") or 0) <= current_ts
        and not (str(e.get("account_id")) in summary["ran"]))
    summary["plan"] = plan_status(plan)
    return summary


class CheckinPlanWorker(object):
    """后台轮询线程：开启随机签到后逐条执行到点条目。"""

    def __init__(self, pool_getter, usage_dir_getter, features_getter,
                 log=None, poll_seconds=30.0, claim_fn=None, now_fn=None):
        self._pool_getter = pool_getter
        self._usage_dir_getter = usage_dir_getter
        self._features_getter = features_getter
        self._log = log
        self.poll_seconds = max(1.0, float(poll_seconds))
        self._claim_fn = claim_fn
        self._now_fn = now_fn
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.last_run = 0.0
        self.last_summary = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def tick(self):
        features = self._features_getter() or {}
        schedule = features.get("random_checkin") or {}
        if not schedule.get("enabled"):
            return {"enabled": False, "ran": []}
        if not self._lock.acquire(blocking=False):
            return {"enabled": True, "skipped": "busy"}
        try:
            now = self._now_fn() if self._now_fn else None
            summary = run_due(self._pool_getter(), self._usage_dir_getter(),
                              schedule, claim_fn=self._claim_fn, now=now,
                              log=self._log)
            self.last_run = time.time()
            self.last_summary = summary
            return summary
        except Exception as exc:                    # noqa: BLE001
            if self._log:
                self._log("随机签到轮询异常: %s" % exc, level="WARN",
                          tag="tasks")
            return {"enabled": True, "error": str(exc)}
        finally:
            self._lock.release()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                pass
            self._stop.wait(self.poll_seconds)
