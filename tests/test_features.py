# -*- coding: utf-8 -*-
"""trae2api-hub 新能力单元/集成回归（纯标准库，不联网、不读真实凭证）。

覆盖本仓相对基础项目新增/吸收的能力：
  SOCKS5/SOCKS5H 出口 · 流式复读守卫 · Webhook 告警 · 实时指标 · 账号节拍
  · 自动续写（含非流式端到端） · model=auto 路由 · 随机签到排程
  · 9074 设备代际 · settings.features/alerts 读写
"""

import datetime
import json
import os
import random
import select
import socket
import struct
import tempfile
import threading
import time
import unittest
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import trae2api as P
import trae_accounts
import trae_alerts
import trae_automodel
import trae_checkin_plan
import trae_client
import trae_continue
import trae_fingerprint
import trae_live
import trae_loopguard
import trae_pacing
import trae_settings
import trae_socks5
import trae_tasks


# ---------------------------------------------------------------------------
# 公用装置
# ---------------------------------------------------------------------------
def sse_lines(events):
    lines = []
    for name, payload in events:
        if name:
            lines.append(("event: %s" % name).encode("utf-8"))
        lines.append(("data: %s" % json.dumps(payload, ensure_ascii=False)).encode("utf-8"))
        lines.append(b"")
    return lines


class FakeUpstream(object):
    def __init__(self, lines):
        self._lines = list(lines)
        self.closed = False

    def __iter__(self):
        return iter(self._lines)

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def raw_chat_events(reasoning=None, content=None, finish="stop",
                    usage=(10, 4, 14)):
    events = [("metadata", {"session_id": "fixture-session", "model": "glm-5.3"})]
    if reasoning:
        events.append(("output", {"reasoning_content": reasoning}))
    if content:
        events.append(("output", {"response": content}))
    if usage:
        events.append(("token_usage", {
            "prompt_tokens": usage[0], "completion_tokens": usage[1],
            "total_tokens": usage[2]}))
    events.append(("done", {"finish_reason": finish}))
    return sse_lines(events)


class FixtureHandler(P.Handler):
    """绕过真实鉴权/网络，直接驱动 Handler 的真实业务方法。"""

    def __init__(self, path, payload):
        self.path = path
        self.payload = payload
        self.headers = Message()
        self.client_address = ("127.0.0.1", 0)
        self.frames = []
        self.result = None
        self.status = None
        self.ended = False
        self.solo_calls = []

    def log_message(self, fmt, *args):
        pass

    def _authorized(self):
        return True

    def _panel_ok(self):
        return True

    def _payload_or_error(self, **kwargs):
        return self.payload

    def _effective_realm(self, *args):
        return "cn"

    def _prepare_degrade(self, *args):
        return None

    def _model_precheck(self, *args):
        return None

    def _key_id_for_usage(self):
        return ""

    def _json(self, status, obj):
        self.status, self.result = status, obj

    def _sse_begin(self):
        self.status = 200

    def _sse_write(self, frame):
        self.frames.append(frame)

    def _sse_end(self):
        self.ended = True

    def _handle_agent_solo(self, payload):
        self.solo_calls.append(dict(payload))
        return self._json(200, {"ok": True, "model": payload.get("model")})

    def stream_chunks(self):
        out = []
        for frame in self.frames:
            for line in frame.decode("utf-8", "replace").splitlines():
                if line.startswith("data: ") and line != "data: [DONE]":
                    out.append(json.loads(line[6:]))
        return out


# ---------------------------------------------------------------------------
# [1] SOCKS5 / SOCKS5H 出口
# ---------------------------------------------------------------------------
class _EchoHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        body = ("ok:" + self.path).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _recv_exact(conn, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise EOFError("eof")
        buf.extend(chunk)
    return bytes(buf)


def _relay(a, b):
    try:
        while True:
            ready, _, _ = select.select([a, b], [], [], 5.0)
            for src in ready:
                data = src.recv(4096)
                if not data:
                    return
                (b if src is a else a).sendall(data)
    except Exception:
        pass
    finally:
        for sock in (a, b):
            try:
                sock.close()
            except Exception:
                pass


class MockSocks5Server(object):
    def __init__(self, target_host, target_port, auth=None, fail_rep=0):
        self.target_host = target_host
        self.target_port = target_port
        self.auth = auth
        self.fail_rep = fail_rep
        self.seen = []
        self._stop = threading.Event()
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(32)
        self._srv.settimeout(0.2)
        self.port = self._srv.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                client, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client,),
                             daemon=True).start()

    def _handle(self, client):
        upstream = None
        try:
            ver, nmethods = _recv_exact(client, 2)
            methods = _recv_exact(client, nmethods)
            if ver != 5:
                return
            if self.auth is not None:
                if 2 not in methods:
                    client.sendall(b"\x05\xff")
                    return
                client.sendall(b"\x05\x02")
                aver, ulen = _recv_exact(client, 2)
                user = _recv_exact(client, ulen).decode("utf-8", "replace")
                plen = _recv_exact(client, 1)[0]
                pw = _recv_exact(client, plen).decode("utf-8", "replace")
                if aver != 1 or (user, pw) != self.auth:
                    client.sendall(b"\x01\x01")
                    return
                client.sendall(b"\x01\x00")
            else:
                client.sendall(b"\x05\x00")
            rver, cmd, _rsv, atyp = _recv_exact(client, 4)
            if rver != 5 or cmd != 1:
                client.sendall(b"\x05\x07\x00\x01" + b"\x00" * 6)
                return
            if atyp == 1:
                dest = socket.inet_ntop(socket.AF_INET, _recv_exact(client, 4))
            elif atyp == 3:
                dlen = _recv_exact(client, 1)[0]
                dest = _recv_exact(client, dlen).decode("ascii", "replace")
            else:
                dest = socket.inet_ntop(socket.AF_INET6, _recv_exact(client, 16))
            dport = struct.unpack("!H", _recv_exact(client, 2))[0]
            self.seen.append((atyp, dest, dport))
            if self.fail_rep:
                client.sendall(bytes((5, self.fail_rep, 0, 1)) + b"\x00" * 6)
                return
            upstream = socket.create_connection(
                (self.target_host, self.target_port), timeout=5.0)
            client.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            _relay(client, upstream)
        except Exception:
            pass
        finally:
            for sock in (client, upstream):
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass

    def close(self):
        self._stop.set()
        try:
            self._srv.close()
        except Exception:
            pass


class Socks5Tests(unittest.TestCase):
    def setUp(self):
        self.target = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
        threading.Thread(target=self.target.serve_forever, daemon=True).start()

    def tearDown(self):
        self.target.shutdown()
        self.target.server_close()

    def _get(self, proxy, url="http://fixture.example/hello"):
        req = urllib_request(url)
        with trae_client._opener(proxy).open(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")

    def test_socks5h_remote_dns_and_account_auth(self):
        srv = MockSocks5Server("127.0.0.1",
                               self.target.server_address[1],
                               auth=("alice", "s3cret"))
        try:
            proxy = "socks5h://alice:s3cret@127.0.0.1:%d" % srv.port
            self.assertTrue(trae_socks5.is_socks5_proxy(proxy))
            status, body = self._get(proxy)
            self.assertEqual((status, body), (200, "ok:/hello"))
            self.assertEqual(srv.seen[0][0], 3)          # 域名远程解析
            self.assertEqual(srv.seen[0][1], "fixture.example")
        finally:
            srv.close()

    def test_socks5_auth_failure_surfaces_as_error(self):
        srv = MockSocks5Server("127.0.0.1",
                               self.target.server_address[1],
                               auth=("alice", "right"))
        try:
            proxy = "socks5://alice:wrong@127.0.0.1:%d" % srv.port
            with self.assertRaises(Exception):
                self._get(proxy)
        finally:
            srv.close()

    def test_socks5_connect_refused_and_url_parser(self):
        info = trae_socks5.parse_socks5_url("socks5://u%40x:p%3A1@[::1]:1081")
        self.assertEqual(info["host"], "::1")
        self.assertEqual(info["port"], 1081)
        self.assertEqual(info["user"], "u@x")
        self.assertEqual(info["password"], "p:1")
        self.assertIsNone(trae_socks5.parse_socks5_url("http://127.0.0.1:8080"))
        srv = MockSocks5Server("127.0.0.1", self.target.server_address[1],
                               fail_rep=5)
        try:
            with self.assertRaises(Exception):
                self._get("socks5://127.0.0.1:%d" % srv.port)
        finally:
            srv.close()


def urllib_request(url):
    import urllib.request
    return urllib.request.Request(url, method="GET")


# ---------------------------------------------------------------------------
# [2] 流式复读守卫
# ---------------------------------------------------------------------------
class LoopGuardTests(unittest.TestCase):
    def test_unit_conservative_thresholds(self):
        guard = trae_loopguard.LoopGuard()
        self.assertFalse(any(guard.feed(line + "\n")
                             for line in ["短行"] * 3))
        guard = trae_loopguard.LoopGuard()
        tripped = False
        for _ in range(10):
            tripped = guard.feed("这是一行会重复出现的长句子用于检测复读\n")
            if tripped:
                break
        self.assertTrue(tripped)
        guard = trae_loopguard.LoopGuard()
        self.assertFalse(guard.feed("abc" * 10))
        self.assertFalse(guard.feed("普通的一段正常输出。" * 5))

    def test_reasoning_loop_terminates_stream(self):
        events = [("metadata", {"session_id": "s", "model": "glm-5.3"})]
        repeated = "重复思考内容这一行会一直出现直到被守卫截断为止\n"
        for _ in range(12):
            events.append(("output", {"reasoning_content": repeated}))
        events.append(("output", {"response": "不应到达的正文"}))
        events.append(("done", {"finish_reason": "stop"}))
        holder = {"requested_model": "glm-5.3", "loop_guard": True}
        frames = list(P.iter_inner_sse(FakeUpstream(sse_lines(events)),
                                       holder=holder))
        chunks = []
        for frame in frames:
            line = frame.decode("utf-8").strip()[len("data: "):]
            chunks.append(json.loads(line))
        reasoning_text = "".join(
            (c["choices"][0]["delta"] or {}).get("reasoning_content") or ""
            for c in chunks if c.get("choices"))
        self.assertLess(reasoning_text.count("重复思考内容"),
                        len(repeated) * 12 // len(repeated))
        self.assertEqual(holder.get("loop_guard"), "tripped")
        finishes = [c["choices"][0].get("finish_reason") for c in chunks
                    if c.get("choices")]
        self.assertEqual(finishes[-1], "stop")
        self.assertNotIn("不应到达的正文", json.dumps(chunks, ensure_ascii=False))

    def test_disabled_guard_passes_everything(self):
        events = [("metadata", {"session_id": "s", "model": "glm-5.3"})]
        repeated = "重复思考内容这一行会一直出现直到被守卫截断为止\n"
        for _ in range(12):
            events.append(("output", {"reasoning_content": repeated}))
        events.append(("done", {"finish_reason": "stop"}))
        holder = {"requested_model": "glm-5.3", "loop_guard": False}
        frames = list(P.iter_inner_sse(FakeUpstream(sse_lines(events)),
                                       holder=holder))
        self.assertNotEqual(holder.get("loop_guard"), "tripped")
        self.assertGreaterEqual(len(frames), 13)


# ---------------------------------------------------------------------------
# [3] Webhook 告警 + 设置层
# ---------------------------------------------------------------------------
class _Capture(BaseHTTPRequestHandler):
    received = []

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        _Capture.received.append(json.loads(body.decode("utf-8")))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")


class FeatureSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_features_defaults_merge_and_validation(self):
        d = self.tmp.name
        cfg = trae_settings.features(d)
        self.assertTrue(cfg["loop_guard"])
        self.assertTrue(cfg["auto_continue"]["enabled"])
        self.assertEqual(cfg["auto_model"]["simple"], "deepseek-v4.1-flash")
        self.assertFalse(cfg["random_checkin"]["enabled"])
        out = trae_settings.set_features(d, {
            "auto_continue": {"max_continues": 5},
            "account_pacing": {"min_interval_ms": 400, "jitter_ms": 120},
            "random_checkin": {"enabled": True, "window_start": "8:05",
                               "window_minutes": 600, "min_gap_minutes": 5},
            "loop_guard": False,
        })
        self.assertFalse(out["loop_guard"])
        self.assertEqual(out["auto_continue"]["max_continues"], 5)
        self.assertTrue(out["auto_continue"]["enabled"])
        self.assertEqual(out["account_pacing"]["min_interval_ms"], 400)
        self.assertEqual(out["random_checkin"]["window_start"], "08:05")
        self.assertTrue(out["random_checkin"]["enabled"])
        reloaded = trae_settings.features(d)
        self.assertEqual(reloaded["account_pacing"]["jitter_ms"], 120)
        with self.assertRaises(ValueError):
            trae_settings.set_features(d, {"auto_continue": "bad"})
        with mock.patch.dict(os.environ, {"TRAE_LOOP_GUARD": "0"}):
            self.assertFalse(trae_settings.loop_guard_enabled(d))
        with mock.patch.dict(os.environ, {"TRAE_LOOP_GUARD": "1"}):
            self.assertTrue(trae_settings.loop_guard_enabled(d))

    def test_alerts_env_fallback_and_kind_validation(self):
        d = os.path.join(self.tmp.name, "fresh")
        os.makedirs(d)
        with mock.patch.dict(os.environ, {
                "TRAE_ALERT_WEBHOOK_URL": "https://hooks.example/x",
                "TRAE_ALERT_WEBHOOK_KIND": "feishu"}):
            cfg = trae_settings.alerts(d)
            self.assertEqual(cfg["webhook_url"], "https://hooks.example/x")
            self.assertEqual(cfg["webhook_kind"], "feishu")
            self.assertEqual(cfg["source"], "env")
        saved = trae_settings.set_alerts(d, {
            "webhook_url": "https://hooks.example/y",
            "webhook_kind": "invalid", "dedup_seconds": 60})
        self.assertEqual(saved["webhook_kind"], "json")
        self.assertEqual(trae_settings.alerts(d)["webhook_url"],
                         "https://hooks.example/y")


class AlertTests(unittest.TestCase):
    def setUp(self):
        _Capture.received = []
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Capture)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/hook" % self.srv.server_port
        trae_alerts.reset_dedup()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_payload_kinds_and_dedup(self):
        cfg = {"webhook_url": self.url, "webhook_kind": "json",
               "dedup_seconds": 600}
        self.assertTrue(trae_alerts.emit("risk", "4019 风控", uid="u1",
                                         config=cfg, background=False))
        self.assertFalse(trae_alerts.emit("risk", "4019 风控", uid="u1",
                                          config=cfg, background=False))
        self.assertTrue(trae_alerts.emit("risk", "4019 风控", uid="u2",
                                         config=cfg, background=False))
        self.assertEqual(len(_Capture.received), 2)
        self.assertEqual(_Capture.received[0]["event"], "risk")
        self.assertEqual(_Capture.received[0]["source"], "trae2api-hub")

        trae_alerts.reset_dedup()
        trae_alerts.emit("quota_exhausted", "4008", uid="u1",
                         config=dict(cfg, webhook_kind="feishu"),
                         background=False)
        self.assertEqual(_Capture.received[-1]["msg_type"], "text")
        trae_alerts.reset_dedup()
        trae_alerts.emit("quota_exhausted", "4008", uid="u1",
                         config=dict(cfg, webhook_kind="wecom"),
                         background=False)
        self.assertEqual(_Capture.received[-1]["msgtype"], "text")

    def test_event_toggles_and_empty_url(self):
        self.assertFalse(trae_alerts.emit("risk", "x", config={}, background=False))
        cfg = {"webhook_url": self.url, "on_risk": False}
        self.assertFalse(trae_alerts.emit("risk", "x", uid="a", config=cfg,
                                          background=False))
        self.assertTrue(trae_alerts.emit("quota_exhausted", "x", uid="a",
                                         config=cfg, background=False))

    def test_gateway_alerts_test_endpoint(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(P, "ACCOUNTS_DIR", tmp.name), \
             mock.patch.object(P, "log"):
            handler = FixtureHandler("/alerts/test", {
                "webhook_url": self.url, "webhook_kind": "feishu"})
            handler.do_POST()
            self.assertEqual(handler.status, 200, handler.result)
            self.assertTrue(handler.result["ok"])
            self.assertEqual(_Capture.received[-1]["msg_type"], "text")


# ---------------------------------------------------------------------------
# [4] 实时指标 / 账号节拍
# ---------------------------------------------------------------------------
class LiveAndPacingTests(unittest.TestCase):
    def test_live_usage_ring_window_and_active(self):
        now = [1000.0]
        live = trae_live.LiveUsage(window=60, clock=lambda: now[0])
        live.begin_chat()
        live.begin_chat()
        live.add_completed(120)
        live.add_completed(80)
        live.add_error()
        snap = live.snapshot()
        self.assertEqual((snap["rpm"], snap["tpm"], snap["failed"]), (2, 200, 1))
        self.assertEqual(snap["active_chats"], 2)
        live.end_chat()
        self.assertEqual(live.snapshot()["active_chats"], 1)
        now[0] += 61
        snap = live.snapshot()
        self.assertEqual((snap["rpm"], snap["tpm"], snap["failed"]), (0, 0, 0))

    def test_pacer_spaces_starts_per_account(self):
        clock = {"now": 100.0}
        sleeps = []

        def sleep(sec):
            sleeps.append(sec)
            clock["now"] += sec

        pacer = trae_pacing.AccountPacer(
            clock=lambda: clock["now"], sleep=sleep,
            rng=random.Random(1))
        self.assertEqual(pacer.wait("u1", 400, 160), 0.0)
        delay = pacer.wait("u1", 400, 160)
        self.assertGreaterEqual(delay, 0.4)
        self.assertLessEqual(delay, 0.56 + 1e-6)
        self.assertEqual(pacer.wait("u2", 400, 0), 0.0)
        self.assertEqual(pacer.wait("u1", 0, 0), 0.0)
        self.assertEqual(len(sleeps), 1)


# ---------------------------------------------------------------------------
# [5] 自动续写（纯函数 + 非流式端到端）
# ---------------------------------------------------------------------------
class AutoContinueUnitTests(unittest.TestCase):
    def test_decision_matrix(self):
        sc = trae_continue.should_auto_continue
        self.assertEqual(sc({"message": {"content": "ok"}, "finish_reason": "stop"})["reason"],
                         "complete")
        self.assertFalse(sc({"message": {"content": "ok", "tool_calls": [{"id": "c"}]},
                             "finish_reason": "stop"})["should_continue"])
        r = sc({"message": {"reasoning_content": "think"}, "finish_reason": "stop"})
        self.assertTrue(r["should_continue"])
        self.assertEqual(r["reason"], "reasoning_only")
        r = sc({"message": {"content": "半截"}, "finish_reason": "length"})
        self.assertTrue(r["should_continue"])
        self.assertEqual(r["reason"], "max_tokens")
        r = sc({"message": {"content": "```python\nprint(1)"}, "finish_reason": "stop"})
        self.assertTrue(r["should_continue"])
        self.assertEqual(r["reason"], "truncated_text")
        r = sc({"message": {"content": "x"}, "finish_reason": "stop"},
               continue_count=3, max_continues=3)
        self.assertFalse(r["should_continue"])
        self.assertEqual((r["reason"], r["finish_reason"]), ("cap_reached", "length"))
        r = sc({"message": {"content": "好的"}, "finish_reason": "stop"},
               last_short_text="好的呀")
        self.assertFalse(r["should_continue"])
        self.assertTrue(r["similarity_stop"])

    def test_merge_results_and_usage(self):
        a = {"choices": [{"message": {"content": "前半", "reasoning_content": "r1"},
                          "finish_reason": "length"}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
        b = {"choices": [{"message": {"content": "后半", "reasoning_content": "r2"},
                          "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}}
        trae_continue.merge_results(a, b)
        self.assertEqual(a["choices"][0]["message"]["content"], "前半后半")
        self.assertEqual(a["choices"][0]["message"]["reasoning_content"], "r1r2")
        self.assertEqual(a["choices"][0]["finish_reason"], "stop")
        self.assertEqual(a["usage"]["total_tokens"], 27)
        msgs = [{"role": "user", "content": "hi"}]
        self.assertTrue(trae_continue.append_continue_turn(
            msgs, {"message": {"reasoning_content": "x"}, "finish_reason": "stop"},
            trae_continue.MSG_REASONING_ONLY))
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user"])


class AutoContinueGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patches = [
            mock.patch.object(P, "ACCOUNTS_DIR", self.tmp.name),
            mock.patch.object(P, "record_usage"),
            mock.patch.object(P, "record_error"),
            mock.patch.object(P, "log"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        trae_settings.set_features(self.tmp.name, {
            "auto_continue": {"enabled": True, "max_continues": 3},
            "auto_model": {"enabled": True},
        })

    def _run_chat(self, payload, responses):
        calls = []
        queue = list(responses)

        def fake_open(payload, session_key=None, target_realm=None,
                      usage_ctx=None, **kwargs):
            calls.append({"payload": json.loads(json.dumps(payload)),
                          "session_key": session_key,
                          "realm": target_realm})
            account = SimpleNamespace(uid="fixture-account")
            return FakeUpstream(queue.pop(0)), account, b""

        with mock.patch.object(P, "open_upstream", side_effect=fake_open):
            handler = FixtureHandler("/v1/chat/completions", payload)
            handler.do_POST()
        return handler, calls

    def test_reasoning_only_nonstream_is_continued_and_merged(self):
        payload = {"model": "claude-sonnet-4", "stream": False,
                   "messages": [{"role": "user", "content": "介绍一下你自己"}]}
        handler, calls = self._run_chat(payload, [
            raw_chat_events(reasoning="先想一想。", finish="stop",
                            usage=(10, 4, 14)),
            raw_chat_events(content="最终答案", finish="stop",
                            usage=(12, 6, 18)),
        ])
        self.assertEqual(handler.status, 200, handler.result)
        self.assertEqual(len(calls), 2)
        msg = handler.result["choices"][0]["message"]
        self.assertEqual(msg["content"], "最终答案")
        self.assertEqual(msg["reasoning_content"], "先想一想。")
        self.assertEqual(handler.result["choices"][0]["finish_reason"], "stop")
        self.assertEqual(handler.result["usage"]["total_tokens"], 32)
        cont_msgs = calls[1]["payload"]["messages"]
        self.assertEqual([m["role"] for m in cont_msgs],
                         ["user", "assistant", "user"])
        self.assertEqual(cont_msgs[-1]["content"],
                         trae_continue.MSG_REASONING_ONLY)

    def test_clean_answer_and_tool_calls_never_continue(self):
        handler, calls = self._run_chat(
            {"model": "claude-sonnet-4", "stream": False,
             "messages": [{"role": "user", "content": "say hi"}]},
            [raw_chat_events(content="你好！", finish="stop")])
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(calls), 1)
        self.assertEqual(handler.result["choices"][0]["message"]["content"], "你好！")

    def test_max_continues_cap(self):
        trae_settings.set_features(self.tmp.name, {
            "auto_continue": {"enabled": True, "max_continues": 2}})
        handler, calls = self._run_chat(
            {"model": "claude-sonnet-4", "stream": False,
             "messages": [{"role": "user", "content": "long"}]},
            [raw_chat_events(content="第一段", finish="length"),
             raw_chat_events(content="第二段", finish="length"),
             raw_chat_events(content="第三段", finish="length")])
        self.assertEqual(handler.status, 200)
        self.assertEqual(len(calls), 3)     # 初次 + 2 次续写
        self.assertEqual(handler.result["choices"][0]["finish_reason"], "length")
        self.assertEqual(handler.result["choices"][0]["message"]["content"],
                         "第一段第二段第三段")

    def test_auto_continue_disabled(self):
        trae_settings.set_features(self.tmp.name, {
            "auto_continue": {"enabled": False}})
        handler, calls = self._run_chat(
            {"model": "claude-sonnet-4", "stream": False,
             "messages": [{"role": "user", "content": "x"}]},
            [raw_chat_events(reasoning="only thinking", finish="stop")])
        self.assertEqual(len(calls), 1)
        self.assertEqual(handler.result["choices"][0]["message"]["content"], "")


# ---------------------------------------------------------------------------
# [6] model=auto 自动任务路由
# ---------------------------------------------------------------------------
class AutoModelTests(unittest.TestCase):
    def test_classify_and_resolve(self):
        cfg = {"enabled": True, "simple": "deepseek-v4.1-flash",
               "complex": "Doubao-Seed-2.1-Pro", "long_chars": 12000}
        self.assertTrue(trae_automodel.is_auto_model("AUTO"))
        self.assertFalse(trae_automodel.is_auto_model("gpt-5"))
        simple = {"model": "auto", "messages": [{"role": "user", "content": "你好"}]}
        res = trae_automodel.resolve_auto_model(simple, cfg)
        self.assertEqual(simple["model"], "deepseek-v4.1-flash")
        self.assertEqual(res["tier"], "simple")
        tools = {"model": "auto", "tools": [{"type": "function"}],
                 "messages": [{"role": "user", "content": "hi"}]}
        trae_automodel.resolve_auto_model(tools, cfg)
        self.assertEqual(tools["model"], "Doubao-Seed-2.1-Pro")
        code = {"model": "auto",
                "messages": [{"role": "user", "content": "```python\nprint(1)\n```"}]}
        res = trae_automodel.resolve_auto_model(code, cfg)
        self.assertEqual((res["tier"], res["model"]),
                         ("complex", "Doubao-Seed-2.1-Pro"))
        long_ctx = {"model": "auto",
                    "messages": [{"role": "user", "content": "字" * 13000}]}
        res = trae_automodel.resolve_auto_model(long_ctx, cfg)
        self.assertIn("long_context", res["reason"])
        explicit = {"model": "GLM-5.3", "messages": []}
        self.assertIsNone(trae_automodel.resolve_auto_model(explicit, cfg))
        self.assertEqual(explicit["model"], "GLM-5.3")
        off = {"model": "auto", "messages": []}
        self.assertIsNone(trae_automodel.resolve_auto_model(
            off, dict(cfg, enabled=False)))
        self.assertEqual(off["model"], "auto")

    def test_chat_handler_routes_auto_to_solo_models(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(P, "ACCOUNTS_DIR", tmp.name), \
             mock.patch.object(P, "log"):
            trae_settings.set_features(tmp.name, {"auto_model": {"enabled": True}})
            h1 = FixtureHandler("/v1/chat/completions",
                                {"model": "auto", "stream": False,
                                 "messages": [{"role": "user", "content": "hi"}]})
            h1.do_POST()
            self.assertEqual(len(h1.solo_calls), 1)
            self.assertEqual(h1.solo_calls[0]["model"], "deepseek-v4.1-flash")
            h2 = FixtureHandler("/v1/chat/completions", {
                "model": "auto", "stream": False,
                "tools": [{"type": "function", "function": {"name": "f"}}],
                "messages": [{"role": "user", "content": "hi"}]})
            h2.do_POST()
            self.assertEqual(h2.solo_calls[0]["model"], "Doubao-Seed-2.1-Pro")


# ---------------------------------------------------------------------------
# [7] 随机签到排程
# ---------------------------------------------------------------------------
class CheckinPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_build_plan_window_gaps_and_compression(self):
        now = time.mktime((2026, 12, 15, 0, 0, 0, 0, 0, -1))  # local noon-ish irrelevant
        plan = trae_checkin_plan.build_plan(
            ["u1", "u2", "u3"], now=now, window_start="06:00",
            window_minutes=900, min_gap_minutes=10,
            rng=random.Random(7))
        self.assertEqual(len(plan["entries"]), 3)
        self.assertFalse(plan["compressed"])
        self.assertEqual(plan["timezone"], "Asia/Shanghai")
        times = [e["at"] for e in plan["entries"]]
        self.assertEqual(times, sorted(times))
        for a, b in zip(times, times[1:]):
            self.assertGreaterEqual(b - a, 600 - 1e-6)
        start = trae_checkin_plan._beijing_now(now).replace(
            hour=6, minute=0, second=0, microsecond=0).timestamp()
        self.assertGreaterEqual(times[0], start - 1e-6)
        self.assertLessEqual(times[-1], start + 900 * 60 + 1e-6)
        compressed = trae_checkin_plan.build_plan(
            ["u%d" % i for i in range(150)], now=now, window_start="06:00",
            window_minutes=60, min_gap_minutes=10, rng=random.Random(3))
        self.assertTrue(compressed["compressed"])
        self.assertAlmostEqual(compressed["effective_gap_seconds"],
                               3600 / 149.0, places=5)
        one_a = trae_checkin_plan.build_plan(["only"], now=now,
                                             rng=random.Random(1))["entries"][0]["at"]
        one_b = trae_checkin_plan.build_plan(["only"], now=now,
                                             rng=random.Random(2))["entries"][0]["at"]
        self.assertNotEqual(one_a, one_b)
        self.assertGreater(one_a, start)

    def test_today_plan_freezes_entries_and_defers_new_accounts(self):
        now = time.mktime((2026, 12, 15, 2, 0, 0, 0, 0, -1))
        schedule = {"enabled": True, "window_start": "06:00",
                    "window_minutes": 900, "min_gap_minutes": 10}
        plan = trae_checkin_plan.today_plan(["u1", "u2"], self.tmp.name,
                                            schedule, now=now,
                                            rng=random.Random(5))
        first = trae_checkin_plan.load_plan(self.tmp.name)
        again = trae_checkin_plan.today_plan(["u1", "u2", "u3"], self.tmp.name,
                                             schedule, now=now,
                                             rng=random.Random(9))
        self.assertEqual([e["at"] for e in first["entries"]],
                         [e["at"] for e in again["entries"]])
        self.assertEqual(again["deferred_account_ids"], ["u3"])
        status = trae_checkin_plan.plan_status(again)
        self.assertEqual(status["total"], 2)
        self.assertEqual(status["deferred"], ["u3"])

    def test_run_due_claims_once_and_retries_failed_after_gap(self):
        class FakeAccount(object):
            def __init__(self, uid):
                self.uid = uid
                self.realm = "cn"
                self.token = "tok"
                self.enabled = True
                self.checkin_when_disabled = False

        pool = SimpleNamespace(accounts=[FakeAccount("u1"), FakeAccount("u2")])
        calls = []

        def claim(account):
            calls.append(account.uid)
            if account.uid == "u2" and len([c for c in calls if c == "u2"]) == 1:
                return {"ok": False, "message": "temporary"}
            return {"ok": True, "already": account.uid == "u1"}

        schedule = {"enabled": True, "window_start": "00:00",
                    "window_minutes": 1440, "min_gap_minutes": 0}
        beijing = datetime.timezone(datetime.timedelta(hours=8))
        plan = trae_checkin_plan.build_plan(
            ["u1", "u2"],
            now=datetime.datetime(2026, 12, 15, 0, 0, 1,
                                  tzinfo=beijing).timestamp(),
            window_start="00:00", window_minutes=1440, min_gap_minutes=0,
            rng=random.Random(4))
        trae_checkin_plan.save_plan(self.tmp.name, plan)
        # 与服务器本地时区无关：用北京时间同一天 23:00，确保所有条目都已到点
        due_now = datetime.datetime(2026, 12, 15, 23, 0, 0,
                                    tzinfo=beijing).timestamp()
        first = trae_checkin_plan.run_due(pool, self.tmp.name, schedule,
                                          claim_fn=claim, now=due_now,
                                          retry_gap_seconds=600)
        self.assertEqual((first["ok"], first["already"], first["failed"]),
                         (0, 1, 1))
        self.assertEqual(sorted(calls), ["u1", "u2"])
        second = trae_checkin_plan.run_due(pool, self.tmp.name, schedule,
                                           claim_fn=claim, now=due_now + 60,
                                           retry_gap_seconds=600)
        self.assertEqual(second["ran"], [])          # 未过退避窗口
        third = trae_checkin_plan.run_due(pool, self.tmp.name, schedule,
                                          claim_fn=claim, now=due_now + 700,
                                          retry_gap_seconds=600)
        self.assertEqual(third["ok"], 1)
        self.assertEqual([c for c in calls if c == "u2"], ["u2", "u2"])
        saved = trae_checkin_plan.load_plan(self.tmp.name)
        self.assertTrue(all(e["done"] for e in saved["entries"]))


# ---------------------------------------------------------------------------
# [8] 9074 设备代际
# ---------------------------------------------------------------------------
class DeviceGenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fingerprint_generation_is_stable_and_isolated(self):
        base_dev = trae_fingerprint.trae_device_id("10086")
        base_mid = trae_fingerprint.trae_machine_id("10086")
        self.assertEqual(base_dev, "10086")
        gen_dev = trae_fingerprint.trae_device_id("10086", generation=1)
        gen_mid = trae_fingerprint.trae_machine_id("10086", generation=1)
        self.assertNotEqual(base_dev, gen_dev)
        self.assertNotEqual(base_mid, gen_mid)
        self.assertEqual(gen_dev, trae_fingerprint.trae_device_id("10086", generation=1))
        self.assertNotEqual(trae_fingerprint.trae_device_id("10086", generation=1),
                            trae_fingerprint.trae_device_id("10086", generation=2))
        self.assertEqual(trae_fingerprint.trae_machine_id("10086", 0), base_mid)
        headers = trae_fingerprint.trae_device_headers("10086", generation=2)
        self.assertEqual(headers["X-Device-Id"],
                         trae_fingerprint.trae_device_id("10086", 2))
        account = {"uid": "10086", "realm": "cn", "token": "tok",
                   "extra": {"device_generation": 2}}
        auth = trae_client.auth_headers(account, "cn")
        self.assertEqual(auth["X-Device-Id"],
                         trae_fingerprint.trae_device_id("10086", 2))
        self.assertEqual(auth["X-Machine-Id"],
                         trae_fingerprint.trae_machine_id("10086", 2))

    def test_rotate_device_generation_only_touches_one_account(self):
        a = trae_accounts.Account({"uid": "1001", "realm": "cn",
                                   "token": "tok"}, directory=self.tmp.name)
        a.save(self.tmp.name)
        b = trae_accounts.Account({"uid": "1002", "realm": "cn",
                                   "token": "tok"}, directory=self.tmp.name)
        b.save(self.tmp.name)
        before = time.time()
        info = trae_accounts.rotate_device_generation(a, cooldown_seconds=120)
        self.assertEqual(info["generation"], 1)
        self.assertEqual(a.extra["device_generation"], 1)
        self.assertGreater(a.cooldown_until, before + 60)
        with open(a.path, encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["extra"]["device_generation"], 1)
        self.assertNotIn("device_generation", b.extra or {})
        self.assertTrue(trae_accounts.is_risk_9074("trae 9074 too many attempts"))
        self.assertFalse(trae_accounts.is_risk_9074("session expired"))
        self.assertIsNone(trae_tasks._maybe_rotate_checkin_device(
            a, RuntimeError("normal failure")))
        rotated = trae_tasks._maybe_rotate_checkin_device(
            a, RuntimeError("upstream 9074 risk"))
        self.assertEqual(rotated["generation"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
