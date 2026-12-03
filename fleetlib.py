#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fleetd.py —— Agent 舰队控制台（聚合端，仅跑在主力机）。

  fleetd
    ├── 轮询各机 agentd，合并会话状态
    ├── 手机可用的网页面板（http://<tailscale-ip>:8791/）
    ├── 飞书 DM 指令：/fleet /s <id> /r <id> <话> /run <host> <cwd> <活>
    └── 飞书卡片：状态看板 + 按钮（刷新 / 详情 / 回话指引）

零第三方依赖（仅标准库）。
"""

import gzip
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "hosts.json")
POLL_SECONDS = 20
HTTP_TIMEOUT = 12

STATE = {"hosts": {}, "updated_at": 0}
STATE_LOCK = threading.Lock()
NOTIFIED = set()
NOTIFY_LOCK = threading.Lock()


# ---------------------------------------------------------------- 配置

def load_config():
    """读 hosts.json；敏感项可用环境变量覆盖（便于不入库部署）。"""
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    if os.environ.get("FLEET_TOKEN"):
        cfg["fleet_token"] = os.environ["FLEET_TOKEN"]
    if os.environ.get("FLEET_FEISHU_OPEN_ID"):
        cfg["feishu_open_id"] = os.environ["FLEET_FEISHU_OPEN_ID"]
    return cfg


def resolve_cli(name):
    """定位 lark-cli / codex 的可执行文件（Windows 下 npm 装的是 .cmd shim）。"""
    cands = []
    exts = [".cmd", ".exe", ".bat"] if os.name == "nt" else [""]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        for e in exts:
            cands.append(os.path.join(d, name + e))
    for base in ("D:\\npm-global", "/usr/local/bin", "/usr/bin",
                 os.path.expanduser("~/.npm-global")):
        for e in exts:
            cands.append(os.path.join(base, name + e))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return name


# ---------------------------------------------------------------- 飞书发送

class Feishu(object):
    def __init__(self, cfg):
        self.cli = resolve_cli("lark-cli")
        self.open_id = cfg.get("feishu_open_id", "")
        self.tmp = os.path.join(BASE_DIR, ".tmp")
        os.makedirs(self.tmp, exist_ok=True)

    def _send(self, msg_type, payload):
        path = os.path.join(self.tmp, "msg-%d.json" % int(time.time() * 1000))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        cmd = [self.cli, "im", "+messages-send", "--as", "bot",
               "--user-id", self.open_id, "--msg-type", msg_type, "--content", "@" + path]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=90,
                               encoding="utf-8", errors="replace",
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
            out = (p.stdout or "") + (p.stderr or "")
            try:
                os.remove(path)
            except OSError:
                pass
            if p.returncode != 0:
                return {"ok": False, "error": out.strip()[-400:]}
            return {"ok": True, "raw": out.strip()[-400:]}
        except Exception as e:
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}

    def text(self, text):
        return self._send("text", {"text": text})

    def card(self, card):
        return self._send("interactive", card)

    def run_api(self, method, path, data=None):
        cmd = [self.cli, "api", method, path]
        if data is not None:
            cmd += ["--data", json.dumps(data, ensure_ascii=False)]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=90,
                               encoding="utf-8", errors="replace",
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
            return {"ok": p.returncode == 0, "raw": ((p.stdout or "") + (p.stderr or "")).strip()[-800:]}
        except Exception as e:
            return {"ok": False, "raw": "%s: %s" % (type(e).__name__, e)}


# ---------------------------------------------------------------- 聚合

def _read_body(resp):
    """读响应体；若为 gzip 则解压。"""
    raw = resp.read()
    if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8", "replace"))


def fetch_sessions(host, token):
    """拉取会话列表。compact=2 为极简载荷（弱网链路用），支持重试。"""
    compact = str(host.get("compact", "1"))
    url = host["url"].rstrip("/") + "/sessions?compact=" + compact
    if compact == "2":
        url += "&limit=%d" % int(host.get("limit", 10))
    timeout = float(host.get("timeout", HTTP_TIMEOUT))
    retries = int(host.get("retries", 1))
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"X-Fleet-Token": token, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = _read_body(resp)
            return data.get("sessions", [])
        except Exception as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise last


def post(host, token, path, body):
    url = host["url"].rstrip("/") + path
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "X-Fleet-Token": token},
                                 method="POST")
    # 超时认主机配置（hosts.json 的 timeout），不再硬编码 12 秒：
    # 2026-12-02 实测本地 /prompt 单轮要 6~12 秒，12 秒硬超时正好卡在边界，
    # 面板「发送」于是时灵时不灵（超时→500，用户看不到任何反应）。
    timeout = max(float(host.get("timeout", HTTP_TIMEOUT)), HTTP_TIMEOUT)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def get_session_detail(host, token, sid):
    url = host["url"].rstrip("/") + "/session/" + sid
    req = urllib.request.Request(url, headers={"X-Fleet-Token": token, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return _read_body(resp)


def host_by_name(name):
    with STATE_LOCK:
        for h in STATE["hosts"].values():
            if h["name"] == name:
                return h
    return None


def all_sessions():
    out = []
    with STATE_LOCK:
        for h in STATE["hosts"].values():
            for s in h.get("sessions", []):
                item = dict(s)
                item["host"] = h["name"]
                out.append(item)
    out.sort(key=lambda x: x.get("last_activity") or 0, reverse=True)
    return out


def short(sid):
    return (sid or "")[:8]


def notify(feishu, text):
    r = feishu.text(text)
    if not r.get("ok"):
        sys.stderr.write("[fleetd] 飞书发送失败: %s\n" % r.get("error"))
    return r


# ---------------------------------------------------------------- 状态看板

def build_card(feishu, cfg):
    sessions = all_sessions()
    lines = []
    by_host = {}
    for s in sessions:
        by_host.setdefault(s["host"], []).append(s)
    with STATE_LOCK:
        hosts = [(h["name"], h.get("ok"), h.get("error")) for h in STATE["hosts"].values()]
    for name, ok, err in hosts:
        rows = by_host.get(name, [])
        run = [r for r in rows if r["status"] == "running"]
        done = [r for r in rows if r["status"] == "done"]
        head = "**%s** %s" % (name, "🟢 在线" if ok else "🔴 离线")
        if err:
            head += "（%s）" % err[:60]
        lines.append(head)
        if not rows:
            lines.append("- 暂无会话")
        for r in rows[:6]:
            icon = {"running": "🔄", "done": "✅", "stalled": "⚠️", "aborted": "⛔"}.get(r["status"], "•")
            lines.append("- %s `%s` %s · %s" % (icon, short(r["id"]), r.get("cwd_short", ""),
                                                _ago(r.get("age_sec", 0))))
            if r["status"] == "done" and r.get("last_message"):
                lines.append("  > " + r["last_message"].strip().replace("\n", " ")[:160])
        lines.append("")
    body = "\n".join(lines).strip()
    panel = cfg.get("panel_url", "")
    if panel:
        body += "\n\n[打开控制台面板](" + panel + ")"
    total_run = len([s for s in sessions if s["status"] == "running"])
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue" if total_run else "grey",
            "title": {"tag": "plain_text", "content": "Agent 舰队 · %d 个在跑 / 共 %d 会话" % (total_run, len(sessions))},
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": "回话与派活请用控制台面板：" + panel}]},
        ],
    }
    return card


def _ago(sec):
    sec = int(sec or 0)
    if sec < 60:
        return "%d 秒前" % sec
    if sec < 3600:
        return "%d 分钟前" % (sec // 60)
    if sec < 86400:
        return "%d 小时前" % (sec // 3600)
    return "%d 天前" % (sec // 86400)

