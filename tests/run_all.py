#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""trae2api-hub 全量离线测试入口（纯标准库，不联网、不读真实凭证）。

用法：
    python3 tests/run_all.py          # 全量
    python3 tests/run_all.py -q       # 只打印失败项摘要
    python3 tests/run_all.py --only test_features

包含：
  · tests/test_features.py   本仓吸收特性（26 例）
  · tests/ 下全部既有回归套件（基础项目 320+ 例）
  · tests/*.js 面板静态回归（有 node 时执行）
"""

import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

SCRIPT_TESTS = (
    ("test_features.py", [sys.executable, os.path.join(HERE, "test_features.py")]),
    ("_test_trae.py", [sys.executable, os.path.join(HERE, "_test_trae.py")]),
    ("_test_issue_usage.py", [sys.executable, os.path.join(HERE, "_test_issue_usage.py")]),
    ("test_issue_http.py", [sys.executable, os.path.join(HERE, "test_issue_http.py")]),
    ("test_issue_solo.py", [sys.executable, os.path.join(HERE, "test_issue_solo.py")]),
    ("test_issue_packaging.py", [sys.executable, os.path.join(HERE, "test_issue_packaging.py")]),
)

UNITTEST_MODULES = (
    "test_issue_context", "test_issue_desktop", "test_issue_scheduling",
    "test_issue_solo_groups", "test_issue_stream_usage",
    "test_issue_solo_images", "test_solo_chat_streaming", "test_oauth_core",
    "test_oauth_http", "test_issue_enterprise", "test_startup_probe",
    "test_session_affinity", "test_account_probe", "test_agent_opencode",
    "test_issue_risk", "test_qoder_adapter", "test_qoder_http",
    "test_live_catalog",
)

NODE_TESTS = ("test_issue_dashboard.js", "test_oauth_dashboard.js")


def _env():
    env = dict(os.environ)
    paths = [ROOT, HERE]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["TRAE_QUIET"] = env.get("TRAE_QUIET", "1")
    return env


def _run(cmd, timeout=300):
    try:
        proc = subprocess.run(cmd, cwd=ROOT, env=_env(), timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", errors="replace")
        return proc.returncode, proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, out + "\n[TIMEOUT after %ss]" % timeout


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    quiet = False
    only = ""
    if "-q" in argv:
        quiet = True
        argv.remove("-q")
    if "--only" in argv:
        idx = argv.index("--only")
        only = argv[idx + 1] if idx + 1 < len(argv) else ""
    started = time.time()
    jobs = []
    for name, cmd in SCRIPT_TESTS:
        jobs.append((name, cmd))
    for mod in UNITTEST_MODULES:
        jobs.append((mod, [sys.executable, "-m", "unittest", "-q", mod]))
    node = shutil.which("node")
    if node:
        for js in NODE_TESTS:
            jobs.append((js, [node, os.path.join(HERE, js)]))
    if only:
        jobs = [job for job in jobs if only in job[0]]
    failed = []
    for name, cmd in jobs:
        t0 = time.time()
        code, out = _run(cmd)
        took = time.time() - t0
        ok = code == 0
        if not ok:
            failed.append((name, code, out))
        if not quiet or not ok:
            print("[%s] %s (%.2fs)" % ("PASS" if ok else "FAIL", name, took))
        if not ok:
            tail = "\n".join(out.strip().splitlines()[-25:])
            print("----- %s output (tail) -----" % name)
            print(tail)
            print("----- end %s -----" % name)
    total = len(jobs)
    print("=" * 60)
    print("汇总: %d/%d 套件通过，%d 失败，用时 %.1fs"
          % (total - len(failed), total, len(failed), time.time() - started))
    if failed:
        print("失败套件：" + ", ".join(name for name, _c, _o in failed))
    return 1 if failed or not total else 0


if __name__ == "__main__":
    sys.exit(main())
