#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agentd.py —— fleetd 的单机被控端。

职责：
  1. 枚举本机 Codex 会话（读 ~/.codex/sessions/**/rollout-*.jsonl），判定状态；
  2. 按需向既有会话续接指令（codex exec resume），或新起一活（codex exec）；
  3. 追踪任务状态与末条回复，供聚合端展示。

零第三方依赖（仅标准库），Windows / Linux 通用。

接口（除 /health 外均需头 X-Fleet-Token）：
  GET  /health                    本机概况
  GET  /sessions                  会话清单
  GET  /session/<id>              会话详情（近若干条消息）
  POST /prompt  {session_id,text} 续接既有会话
  POST /run     {cwd,text}        新起一活
  GET  /task/<id>                 任务状态与结果
  POST /task/<id>/kill            终止任务
"""

import argparse
import gzip
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TAIL_BYTES = 32768         # 列表扫描：只读尾部 32K，够判定状态
DETAIL_BYTES = 524288      # 详情：读尾部 512K 取更多消息
MAX_SESSIONS = 60          # 最多扫描/回传的会话数
SCAN_TTL = 8.0            # 扫描结果缓存秒数
STALE_SECONDS = 900        # 超过此时间无写入即视为「疑似挂起」
DETAIL_MESSAGES = 40       # 详情返回的消息条数
INDEX_TTL = 60.0          # 会话文件索引缓存秒数（避免每个请求都 os.walk 整棵树）


# ---------------------------------------------------------------- 会话解析

def _read_head(path, n=16384):
    with open(path, "rb") as f:
        return f.read(n)


def _read_tail(path, n=None):
    n = n or TAIL_BYTES
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > n:
            f.seek(size - n)
            data = f.read()
        else:
            data = f.read()
    return data


def _iter_json_lines(raw):
    """把字节块切成完整 JSON 行；首行可能被截断，丢弃之。"""
    text = raw.decode("utf-8", errors="replace")
    lines = text.split("\n")
    if not text.endswith("\n"):
        lines = lines[1:]
    else:
        lines = lines[:-1]
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except Exception:
            continue


def _text_of_content(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for item in content:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "".join(parts)


def parse_meta(path):
    """取首行 session_meta（首行可能很长，须整行读）。"""
    try:
        with open(path, "rb") as f:
            first = f.readline()
    except OSError:
        return None
    try:
        obj = json.loads(first.decode("utf-8", "replace"))
    except Exception:
        return None
    if obj.get("type") == "session_meta":
        return obj.get("payload") or {}
    return None


def parse_tail(path, limit=None):
    """从尾部判定状态并抽取消息。返回 (marker, messages)。"""
    marker = None
    has_events = False
    messages = []
    try:
        raw = _read_tail(path, limit)
    except OSError:
        return marker, has_events, messages
    for obj in _iter_json_lines(raw):
        otype = obj.get("type")
        payload = obj.get("payload") or {}
        if otype in ("event_msg", "response_item"):
            has_events = True
        if otype == "event_msg":
            ptype = payload.get("type")
            if ptype in ("task_started", "task_complete", "turn_aborted"):
                marker = ptype
            elif ptype == "item_completed":
                item = payload.get("item") or {}
                itype = item.get("type")
                if itype in ("AgentMessage", "UserMessage"):
                    text = _text_of_content(item.get("content"))
                    if text.strip():
                        role = "assistant" if itype == "AgentMessage" else "user"
                        if not (messages and messages[-1]["role"] == role
                                and messages[-1]["text"] == text):
                            messages.append({
                                "role": role,
                                "text": text,
                                "ts": payload.get("completed_at_ms"),
                            })
        elif otype == "response_item":
            if payload.get("type") == "message" and payload.get("role") in ("user", "assistant"):
                text = _text_of_content(payload.get("content"))
                if text.strip():
                    role = payload.get("role")
                    if not (messages and messages[-1]["role"] == role
                            and messages[-1]["text"] == text):
                        messages.append({
                            "role": role,
                            "text": text,
                            "ts": obj.get("timestamp"),
                        })
    return marker, has_events, messages[-DETAIL_MESSAGES:]


def status_of(marker, has_events, mtime, now):
    if marker == "task_complete":
        return "done"
    if marker == "turn_aborted":
        return "aborted"
    if marker == "task_started":
        return "running" if (now - mtime) <= STALE_SECONDS else "stalled"
    if has_events:
        return "running" if (now - mtime) <= STALE_SECONDS else "stalled"
    return "idle"


def short_cwd(cwd, limit=42):
    if not cwd:
        return ""
    cwd = cwd.replace("\\\\?\\", "")
    return cwd if len(cwd) <= limit else "…" + cwd[-(limit - 1):]


_UUID_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_INDEX = {"ts": 0.0, "root": None, "files": [], "by_id": {}}
_INDEX_LOCK = threading.Lock()


def _build_index(root):
    """扫一次会话根，建「文件名里的 uuid → 路径」索引与文件清单。"""
    files = []
    by_id = {}
    if root and os.path.isdir(root):
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                if not (name.startswith("rollout-") and name.endswith(".jsonl")):
                    continue
                p = os.path.join(dirpath, name)
                try:
                    mtime = os.path.getmtime(p)
                except OSError:
                    continue
                files.append((mtime, p))
                m = _UUID_RE.search(name)
                if m:
                    by_id[m.group(1).lower()] = p
    files.sort(reverse=True)
    return {"files": files, "by_id": by_id}


def _get_index(root, force=False):
    """索引缓存：INDEX_TTL 内复用；miss 时强制重建一次（兼顾刚建的会话）。"""
    now = time.time()
    with _INDEX_LOCK:
        if (not force and _INDEX["root"] == root and _INDEX["ts"]
                and (now - _INDEX["ts"]) < INDEX_TTL):
            return _INDEX
    built = _build_index(root)
    with _INDEX_LOCK:
        _INDEX["ts"] = now
        _INDEX["root"] = root
        _INDEX["files"] = built["files"]
        _INDEX["by_id"] = built["by_id"]
        return _INDEX


def _find_file_by_id(root, sid):
    """按会话 id 定位 rollout 文件；走索引，不再每个请求都 os.walk 整棵树。
    2026-12-02 实测：原来每请求全树扫描要 6~12 秒，正好撞上聚合端的 12 秒超时，
    面板「发送」于是时灵时不灵。"""
    if not root or not os.path.isdir(root):
        return None
    low = (sid or "").lower()
    if not low:
        return None
    for attempt in (0, 1):
        idx = _get_index(root, force=(attempt == 1))
        hit = idx["by_id"].get(low)
        if hit:
            return hit
        for uid, path in idx["by_id"].items():
            if uid.startswith(low):
                return path
    return None


def scan_sessions(root, now, only_id=None):
    """扫描会话根目录，返回会话列表（新的在前）。"""
    if not root or not os.path.isdir(root):
        return []
    if only_id:
        path = _find_file_by_id(root, only_id)
        if not path:
            return []
        files = [(os.path.getmtime(path), path)]
    else:
        # 全量清单也走索引（30 秒缓存），别再每次 os.walk 整棵树。
        files = list(_get_index(root)["files"])
    out = []
    for mtime, path in files[:MAX_SESSIONS]:
        meta = parse_meta(path)
        if not meta:
            continue
        sid = meta.get("session_id") or meta.get("id")
        if not sid:
            continue
        if only_id and sid != only_id:
            continue
        marker, has_events, messages = parse_tail(path)
        st = status_of(marker, has_events, mtime, now)
        last = None
        for m in reversed(messages):
            if m["role"] == "assistant":
                last = m["text"]
                break
        if last is None and messages:
            last = messages[-1]["text"]
        out.append({
            "id": sid,
            "file": path,
            "cwd": meta.get("cwd", ""),
            "cwd_short": short_cwd(meta.get("cwd", "")),
            "started_at": meta.get("timestamp", ""),
            "originator": meta.get("originator", ""),
            "cli_version": meta.get("cli_version", ""),
            "model_provider": meta.get("model_provider", ""),
            "status": st,
            "last_activity": mtime,
            "age_sec": int(now - mtime),
            "last_message": (last or "")[:1200],
            "message_count": len(messages),
        })
        if only_id:
            break
    return out


_LIST_CACHE = {"ts": 0.0, "rows": None}
_LIST_LOCK = threading.Lock()


def list_sessions(root, now):
    """带短缓存的会话列表（X240 等慢机上避免重复扫描）。"""
    with _LIST_LOCK:
        cached = _LIST_CACHE["rows"]
        if cached is not None and (now - _LIST_CACHE["ts"]) < SCAN_TTL:
            return cached
    rows = scan_sessions(root, now)
    with _LIST_LOCK:
        _LIST_CACHE["ts"] = now
        _LIST_CACHE["rows"] = rows
    return rows


# ---------------------------------------------------------------- 任务执行

class TaskRunner(object):
    def __init__(self, state_dir, codex_bin, allow_roots):
        self.state_dir = state_dir
        self.codex_bin = codex_bin
        self.allow_roots = [os.path.normcase(os.path.abspath(r)) for r in allow_roots]
        self.tasks = {}
        self.lock = threading.Lock()
        os.makedirs(state_dir, exist_ok=True)

    # ---- 目录白名单
    def cwd_allowed(self, cwd):
        if not self.allow_roots:
            return True
        try:
            target = os.path.normcase(os.path.abspath(cwd))
        except Exception:
            return False
        for root in self.allow_roots:
            if target == root or target.startswith(root + os.sep):
                return True
        return False

    def _spawn(self, args, cwd, tag, msg_path=None):
        tid = uuid.uuid4().hex[:12]
        log_path = os.path.join(self.state_dir, "task-%s.log" % tid)
        if msg_path is None:
            msg_path = os.path.join(self.state_dir, "task-%s.msg" % tid)
        env = dict(os.environ)
        env["CODEX_UNSAFE_ALLOW_NO_SANDBOX"] = "0"
        kwargs = dict(cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.Popen(args, **kwargs)
        rec = {
            "id": tid,
            "kind": tag,
            "pid": proc.pid,
            "argv": args,
            "cwd": cwd,
            "started_at": time.time(),
            "state": "running",
            "exit_code": None,
            "log": log_path,
            "msg_file": msg_path,
            "output": "",
        }
        with self.lock:
            self.tasks[tid] = rec

        def pump():
            try:
                with open(log_path, "wb") as lf:
                    for line in proc.stdout:
                        lf.write(line)
                        lf.flush()
                        try:
                            with self.lock:
                                self.tasks[tid]["output"] = (self.tasks[tid]["output"] + line.decode("utf-8", "replace"))[-8000:]
                        except KeyError:
                            break
            except Exception:
                pass
            code = proc.wait()
            with self.lock:
                if tid in self.tasks:
                    self.tasks[tid]["state"] = "done"
                    self.tasks[tid]["exit_code"] = code
                    self.tasks[tid]["finished_at"] = time.time()

        threading.Thread(target=pump, daemon=True).start()
        return rec

    def resume_session(self, sid, text, cwd=None):
        msg_path = os.path.join(self.state_dir, "task-%s.msg" % uuid.uuid4().hex[:12])
        args = [self.codex_bin, "exec", "resume", sid, text,
                "--json", "--all", "--skip-git-repo-check", "-o", msg_path]
        return self._spawn(args, cwd or os.getcwd(), "resume", msg_path)

    def run_new(self, cwd, text, model=None):
        args = [self.codex_bin, "exec", "-C", cwd, "--skip-git-repo-check"]
        if model:
            args += ["-m", model]
        msg_path = os.path.join(self.state_dir, "task-%s.msg" % uuid.uuid4().hex[:12])
        args += [text, "--json", "-o", msg_path]
        return self._spawn(args, cwd, "run", msg_path)

    def get(self, tid):
        with self.lock:
            rec = self.tasks.get(tid)
            if not rec:
                return None
            rec = dict(rec)
        msg = ""
        try:
            with open(rec["msg_file"], "r", encoding="utf-8", errors="replace") as f:
                msg = f.read()[-4000:]
        except OSError:
            pass
        rec["last_message"] = msg
        return rec

    def kill(self, tid):
        with self.lock:
            rec = self.tasks.get(tid)
        if not rec:
            return None
        pid = rec.get("pid")
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            else:
                os.kill(pid, 15)
        except Exception:
            pass
        with self.lock:
            if tid in self.tasks:
                self.tasks[tid]["state"] = "killed"
        return True


# ---------------------------------------------------------------- HTTP 层

class Handler(BaseHTTPRequestHandler):
    server_version = "agentd/1.0"
    runner = None
    sessions_root = None
    token = None

    def log_message(self, fmt, *args):
        sys.stderr.write("[agentd] %s - %s\n" % (self.address_string(), fmt % args))

    def _auth_ok(self):
        if not self.token:
            return True
        got = self.headers.get("X-Fleet-Token", "")
        return got == self.token

    def _send(self, code, payload, gz=False):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if gz and len(body) > 400:
            body = gzip.compress(body, 6)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if body[:2] == b"\x1f\x8b":
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return {}

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True, "host": self.server.host_name,
                                    "pid": os.getpid(), "sessions_root": self.sessions_root,
                                    "codex_bin": self.runner.codex_bin,
                                    "ts": time.time()})
        if not self._auth_ok():
            return self._send(401, {"ok": False, "error": "bad token"})
        now = time.time()
        if self.path.startswith("/sessions"):
            rows = list_sessions(self.sessions_root, now)
            if "compact=2" in self.path:
                limit = 8
                if "limit=" in self.path:
                    try:
                        limit = int(self.path.split("limit=")[1].split("&")[0])
                    except Exception:
                        limit = 8
                rows = [{"id": r["id"][:8], "status": r["status"], "age_sec": r["age_sec"],
                         "cwd_short": (r.get("cwd_short") or "")[:24],
                         "last_message": (r.get("last_message") or "")[:80]} for r in rows[:limit]]
            elif "compact=1" in self.path:
                rows = [{"id": r["id"], "status": r["status"], "age_sec": r["age_sec"],
                         "last_activity": r["last_activity"], "cwd_short": r["cwd_short"],
                         "last_message": (r.get("last_message") or "")[:200]} for r in rows]
            gz = "gzip" in (self.headers.get("Accept-Encoding") or "")
            return self._send(200, {"ok": True, "sessions": rows}, gz=gz)
        if self.path.startswith("/session/"):
            sid = self.path.split("/session/", 1)[1].split("?")[0]
            full = resolve_session_id(self.sessions_root, sid)
            if full:
                sid = full
            rows = scan_sessions(self.sessions_root, now, only_id=sid)
            if not rows:
                return self._send(404, {"ok": False, "error": "session not found"})
            row = rows[0]
            _marker, _has, messages = parse_tail(row["file"], DETAIL_BYTES)
            row["messages"] = messages
            gz = "gzip" in (self.headers.get("Accept-Encoding") or "")
            return self._send(200, {"ok": True, "session": row}, gz=gz)
        if self.path.startswith("/task/"):
            tid = self.path.split("/task/", 1)[1].split("?")[0]
            rec = self.runner.get(tid)
            if not rec:
                return self._send(404, {"ok": False, "error": "task not found"})
            return self._send(200, {"ok": True, "task": rec})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._auth_ok():
            return self._send(401, {"ok": False, "error": "bad token"})
        body = self._body()
        if self.path == "/prompt":
            sid = (body.get("session_id") or "").strip()
            text = (body.get("text") or "").strip()
            full = resolve_session_id(self.sessions_root, sid)
            if full:
                sid = full
            if not sid or not text:
                return self._send(400, {"ok": False, "error": "session_id and text required"})
            now = time.time()
            rows = scan_sessions(self.sessions_root, now, only_id=sid)
            if not rows:
                return self._send(404, {"ok": False, "error": "session not found"})
            row = rows[0]
            if row["status"] == "running" and not body.get("force"):
                # 中文提示（手机面板直接弹给用户看）：运行中的会话不能并发投递。
                return self._send(409, {"ok": False,
                                        "error": "该会话正在运行（多半在桌面端或另一处开着），不能并发投递；"
                                                "请先在那里结束，或换一条已结束的会话",
                                        "status": row["status"]})
            cwd = row.get("cwd") or os.getcwd()
            if not os.path.isdir(cwd):
                cwd = os.getcwd()
            rec = self.runner.resume_session(sid, text, cwd)
            return self._send(200, {"ok": True, "task": {k: rec[k] for k in ("id", "pid", "state", "cwd")}})
        if self.path == "/run":
            text = (body.get("text") or "").strip()
            cwd = (body.get("cwd") or "").strip()
            if not text:
                return self._send(400, {"ok": False, "error": "text required"})
            if not cwd:
                return self._send(400, {"ok": False, "error": "cwd required"})
            cwd = os.path.abspath(cwd)
            if not os.path.isdir(cwd):
                return self._send(400, {"ok": False, "error": "cwd not a directory"})
            if not self.runner.cwd_allowed(cwd):
                return self._send(403, {"ok": False, "error": "cwd not in allow list"})
            rec = self.runner.run_new(cwd, text, body.get("model"))
            return self._send(200, {"ok": True, "task": {k: rec[k] for k in ("id", "pid", "state", "cwd")}})
        if self.path.startswith("/task/") and self.path.endswith("/kill"):
            tid = self.path.split("/task/", 1)[1].split("/")[0]
            ok = self.runner.kill(tid)
            return self._send(200 if ok else 404, {"ok": bool(ok)})
        return self._send(404, {"ok": False, "error": "not found"})


def main():
    ap = argparse.ArgumentParser(description="Codex 会话代理（fleetd 被控端）")
    ap.add_argument("--host-name", default=os.environ.get("FLEET_HOST_NAME") or os.environ.get("COMPUTERNAME") or "host")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--sessions-root", default=os.path.join(os.path.expanduser("~"), ".codex", "sessions"))
    ap.add_argument("--codex-bin", default=os.environ.get("CODEX_BIN") or "codex")
    ap.add_argument("--token", default=os.environ.get("FLEET_TOKEN", ""))
    ap.add_argument("--state-dir", default=os.path.join(os.path.expanduser("~"), ".fleetd"))
    ap.add_argument("--allow-root", action="append", default=[],
                    help="允许派活的目录白名单，可重复")
    args = ap.parse_args()

    handler = type("BoundHandler", (Handler,), {
        "runner": TaskRunner(args.state_dir, args.codex_bin, args.allow_root),
        "sessions_root": os.path.abspath(args.sessions_root),
        "token": args.token,
    })
    httpd = ThreadingHTTPServer((args.bind, args.port), handler)
    httpd.host_name = args.host_name
    # 预热索引：冷盘首次遍历要二十多秒（771 个 rollout 文件），
    # 放到后台做，别让第一个来请求的（多半是面板轮询）替它买单。
    def _warm():
        try:
            _get_index(handler.sessions_root, force=True)
        except Exception:
            pass
    threading.Thread(target=_warm, daemon=True).start()
    sys.stderr.write("[agentd] %s listening on %s:%d sessions=%s codex=%s\n"
                     % (args.host_name, args.bind, args.port, handler.sessions_root, args.codex_bin))
    httpd.serve_forever()


def resolve_session_id(root, sid):
    """sid 可为完整 id 或其前缀（前 8 位即可），返回完整 id。"""
    if not sid:
        return None
    if len(sid) >= 32:
        return sid
    path = _find_file_by_id(root, sid)
    if path:
        meta = parse_meta(path)
        if meta:
            return meta.get("session_id") or meta.get("id") or None
    return None


if __name__ == "__main__":
    main()
