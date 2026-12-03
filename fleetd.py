#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fleetd.py —— Agent 舰队控制台主程序（仅跑在主力机）。

  · 轮询各机 agentd，合并会话状态（poll_loop）
  · 手机可用的网页面板（WebHandler + webui.HTML）
  · 飞书通知与卡片看板（cmd_fleet + fleetlib.build_card）
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fleetlib import (NOTIFIED, NOTIFY_LOCK, STATE, STATE_LOCK, Feishu, all_sessions,
                      build_card, fetch_sessions, get_session_detail, load_config,
                      notify, post, resolve_cli, short)
from webui import HTML

HELP = ("【Agent 舰队】指令\n"
        "/fleet            状态看板\n"
        "/s <会话id>       看会话详情\n"
        "/r <会话id> <话>  给会话回话\n"
        "/run <host> <目录> <任务>  派新活\n"
        "/help             本帮助\n"
        "面板：%s")


def _host_map(cfg):
    """主机名 -> 主机配置；别名同映射。"""
    out = {}
    for x in cfg.get("hosts", []):
        out[x["name"]] = x
        if x.get("alias"):
            out[x["alias"]] = x
    return out


# ---------------------------------------------------------------- 指令

def cmd_fleet(cfg, feishu, _rest, _chat_id=None):
    card = build_card(feishu, cfg)
    r = feishu.card(card)
    if not r.get("ok"):
        lines = []
        for s in all_sessions()[:12]:
            lines.append("%s %s %s · %s" % (
                {"running": "[跑]", "done": "[完]", "stalled": "[挂]", "aborted": "[停]"}.get(s["status"], "[?]"),
                s["host"], short(s["id"]), s.get("cwd_short", "")))
        feishu.text("【Agent 舰队】共 %d 会话\n%s\n面板：%s"
                    % (len(all_sessions()), "\n".join(lines) or "-", cfg.get("panel_url", "")))
    return r


def cmd_detail(cfg, feishu, sid):
    sid = (sid or "").strip()
    if not sid:
        return feishu.text("用法：/s <会话id>")
    for h in list(cfg.get("hosts", [])):
        try:
            data = get_session_detail(h, cfg.get("fleet_token", ""), sid)
        except Exception:
            continue
        if not data.get("ok"):
            continue
        s = data["session"]
        out = ["【%s】%s  状态 %s" % (h["name"], short(sid), s.get("status")),
               "目录：%s" % s.get("cwd", ""), ""]
        for m in s.get("messages", [])[-6:]:
            who = "我" if m["role"] == "user" else "Agent"
            out.append("%s：%s" % (who, (m.get("text") or "").strip()[:400]))
        out.append("")
        out.append("回话：/r %s <你的话>" % short(sid))
        return feishu.text("\n".join(out))
    return feishu.text("未找到会话 %s" % sid)


def cmd_prompt(cfg, feishu, sid, text):
    sid = (sid or "").strip()
    if not text or not text.strip():
        return feishu.text("用法：/r <会话id> <你要说的话>")
    for h in list(cfg.get("hosts", [])):
        try:
            r = post(h, cfg.get("fleet_token", ""), "/prompt",
                     {"session_id": sid, "text": text.strip()})
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            return feishu.text("投递失败（%s）：%s" % (h["name"], body[:200]))
        except Exception:
            continue
        if r.get("ok"):
            return feishu.text("已投递至 %s 会话 %s，任务 %s" % (h["name"], short(sid), r["task"]["id"]))
    return feishu.text("投递失败：未找到会话 %s" % sid)


def cmd_run(cfg, feishu, argv):
    if len(argv) < 3:
        return feishu.text("用法：/run <host> <cwd> <任务>")
    host_name, cwd = argv[0], argv[1]
    text = " ".join(argv[2:])
    for h in list(cfg.get("hosts", [])):
        if host_name not in (h["name"], h.get("alias")):
            continue
        try:
            r = post(h, cfg.get("fleet_token", ""), "/run", {"cwd": cwd, "text": text})
        except urllib.error.HTTPError as e:
            return feishu.text("派活失败：%s" % e.read().decode("utf-8", "replace")[:200])
        except Exception as e:
            return feishu.text("派活失败：%s" % e)
        if r.get("ok"):
            return feishu.text("已在 %s 的 %s 派出新活，任务 %s" % (host_name, cwd, r["task"]["id"]))
    return feishu.text("派活失败：未知主机 %s" % host_name)


def handle_text(cfg, feishu, text):
    raw = (text or "").strip()
    if not raw:
        return
    for token in ("@_user_1", "@_all"):
        raw = raw.replace(token, "").strip()
    parts = raw.split()
    cmd = parts[0].lower()
    rest = raw[len(parts[0]):].strip()
    if cmd in ("/fleet", "fleet", "状态", "看板", "status"):
        cmd_fleet(cfg, feishu, rest)
    elif cmd in ("/s", "s", "看"):
        cmd_detail(cfg, feishu, rest.split()[0] if rest.split() else "")
    elif cmd in ("/r", "r", "回"):
        bits = rest.split(None, 1)
        if not bits:
            feishu.text("用法：/r <会话id> <你要说的话>")
        else:
            cmd_prompt(cfg, feishu, bits[0], bits[1] if len(bits) > 1 else "")
    elif cmd in ("/run", "run", "派"):
        cmd_run(cfg, feishu, rest.split())
    elif cmd in ("/help", "help", "帮助"):
        feishu.text(HELP % cfg.get("panel_url", ""))
    else:
        feishu.text("未识别的指令。发送 /help 查看用法。")


# ---------------------------------------------------------------- 事件

def on_message(cfg, feishu, evt):
    handle_text(cfg, feishu, evt.get("content") or "")


def on_card(cfg, feishu, evt):
    if evt.get("action_tag") != "button":
        return
    raw = evt.get("action_value") or "{}"
    try:
        val = json.loads(raw)
    except Exception:
        val = {"cmd": str(raw)}
    cmd = val.get("cmd", "")
    if cmd == "refresh":
        cmd_fleet(cfg, feishu, "", evt.get("chat_id"))
    elif cmd == "panel":
        feishu.text("面板：%s" % cfg.get("panel_url", ""))
    elif cmd == "detail":
        cmd_detail(cfg, feishu, val.get("id", ""))
    elif cmd == "reply":
        sid = val.get("id", "")
        feishu.text("回话请发：/r %s <你的话>\n会话 %s" % (short(sid), sid))


def consume_events(cfg, feishu, key, handler):
    cli = resolve_cli("lark-cli")
    cmd = [cli, "event", "consume", key, "--as", "bot"]
    while True:
        sys.stderr.write("[fleetd] 订阅 %s\n" % key)
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, encoding="utf-8", errors="replace", bufsize=1,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        except Exception as e:
            sys.stderr.write("[fleetd] 订阅失败 %s: %s\n" % (key, e))
            time.sleep(10)
            continue
        try:
            for line in p.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except Exception:
                    continue
                try:
                    handler(cfg, feishu, evt)
                except Exception as e:
                    sys.stderr.write("[fleetd] 事件处理异常 %s: %s\n" % (key, e))
        except Exception:
            pass
        finally:
            try:
                p.kill()
            except Exception:
                pass
        time.sleep(5)


def poll_loop(cfg, feishu):
    token = cfg.get("fleet_token", "")
    while True:
        for host_cfg in cfg.get("hosts", []):
            name = host_cfg["name"]
            with STATE_LOCK:
                prev = dict(STATE["hosts"].get(name, {}))
            try:
                sessions = fetch_sessions(host_cfg, token)
                err, ok = None, True
            except Exception as e:
                sessions, err, ok = [], "%s: %s" % (type(e).__name__, e), False
            prev_map = {s["id"]: s for s in (prev.get("sessions") or [])}
            with STATE_LOCK:
                STATE["hosts"][name] = {"name": name, "url": host_cfg["url"], "ok": ok,
                                        "error": err, "sessions": sessions}
                STATE["updated_at"] = time.time()
            if not ok:
                if prev.get("ok") is not False:
                    notify(feishu, "【Agent 舰队】%s 失联：%s" % (name, err))
                continue
            if prev.get("ok") is False:
                notify(feishu, "【Agent 舰队】%s 已恢复在线" % name)
            for s in sessions:
                old = prev_map.get(s["id"])
                key = (name, s["id"], "done")
                with NOTIFY_LOCK:
                    seen = key in NOTIFIED
                if s["status"] == "done" and old and old.get("status") in ("running", "stalled") and not seen:
                    with NOTIFY_LOCK:
                        NOTIFIED.add(key)
                    excerpt = (s.get("last_message") or "").strip().replace("\n", " ")[:200]
                    notify(feishu, "【Agent 舰队】%s 会话 %s 已完成\n目录：%s\n末条：%s\n面板回话：%s"
                            % (name, short(s["id"]), s.get("cwd_short", ""), excerpt,
                               cfg.get("panel_url", "")))
        time.sleep(int(cfg.get("poll_seconds", 20)))


# ---------------------------------------------------------------- Web

class WebHandler(BaseHTTPRequestHandler):
    server_version = "fleetd/1.0"
    cfg = None

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, HTML, "text/html; charset=utf-8")
        if self.path == "/api/notify":
            try:
                r = cmd_fleet(self.cfg, Feishu(self.cfg), "")
                return self._send(200, {"ok": True, "sent": bool(r.get("ok"))})
            except Exception as e:
                return self._send(500, {"ok": False, "error": str(e)})
        if self.path == "/api/state":
            with STATE_LOCK:
                snap = {"hosts": [dict(h) for h in STATE["hosts"].values()],
                        "updated_at": STATE["updated_at"]}
            return self._send(200, snap)
        if self.path.startswith("/api/session"):
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            host = q.get("host", [""])[0]
            sid = q.get("id", [""])[0]
            cfg_hosts = _host_map(self.cfg)
            if host in cfg_hosts:
                try:
                    return self._send(200, get_session_detail(cfg_hosts[host], self.cfg.get("fleet_token", ""), sid))
                except Exception as e:
                    return self._send(500, {"ok": False, "error": str(e)})
            return self._send(404, {"ok": False, "error": "unknown host"})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            body = {}
        cfg_hosts = _host_map(self.cfg)
        if self.path == "/api/prompt":
            host = body.get("host")
            sid = body.get("session_id")
            text = body.get("text", "")
            if host not in cfg_hosts:
                return self._send(400, {"ok": False, "error": "unknown host"})
            try:
                r = post(cfg_hosts[host], self.cfg.get("fleet_token", ""), "/prompt",
                         {"session_id": sid, "text": text})
                return self._send(200, r)
            except urllib.error.HTTPError as e:
                return self._send(409, {"ok": False, "error": e.read().decode("utf-8", "replace")[:300]})
            except Exception as e:
                return self._send(500, {"ok": False, "error": str(e)})
        if self.path == "/api/run":
            host = body.get("host")
            if host not in cfg_hosts:
                return self._send(400, {"ok": False, "error": "unknown host"})
            try:
                r = post(cfg_hosts[host], self.cfg.get("fleet_token", ""), "/run",
                         {"cwd": body.get("cwd", ""), "text": body.get("text", "")})
                return self._send(200, r)
            except urllib.error.HTTPError as e:
                return self._send(403, {"ok": False, "error": e.read().decode("utf-8", "replace")[:300]})
            except Exception as e:
                return self._send(500, {"ok": False, "error": str(e)})
        return self._send(404, {"ok": False, "error": "not found"})


def main():
    cfg = load_config()
    feishu = Feishu(cfg)
    threads = [
        threading.Thread(target=poll_loop, args=(cfg, feishu), daemon=True),
        threading.Thread(target=consume_events, args=(cfg, feishu, "im.message.receive_v1", on_message), daemon=True),
        threading.Thread(target=consume_events, args=(cfg, feishu, "card.action.trigger", on_card), daemon=True),
    ]
    for t in threads:
        t.start()
    handler = type("BoundWeb", (WebHandler,), {"cfg": cfg})
    bind = cfg.get("bind", "0.0.0.0")
    port = int(cfg.get("port", 8791))
    httpd = ThreadingHTTPServer((bind, port), handler)
    sys.stderr.write("[fleetd] 控制台监听 %s:%d  面板 %s\n" % (bind, port, cfg.get("panel_url", "")))
    httpd.serve_forever()


if __name__ == "__main__":
    main()
