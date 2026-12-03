import socket, time, sys, json, os


def _load_token():
    """token 不写死在代码里：环境变量优先，否则读本目录 hosts.json。"""
    tok = os.environ.get("FLEET_TOKEN")
    if tok:
        return tok
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hosts.json")
    with open(cfg_path, "r", encoding="utf-8") as f:
        return json.load(f).get("fleet_token", "")


TOK = _load_token()


def fetch(host, port, path, timeout=15, keep=False):
    t0 = time.time()
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except Exception as e:
        print("  connect failed: %s" % e)
        return
    req = ("GET %s HTTP/1.1\r\nHost: %s\r\nX-Fleet-Token: %s\r\nConnection: %s\r\n\r\n"
           % (path, host, TOK, "keep-alive" if keep else "close"))
    s.sendall(req.encode())
    total, chunks = 0, []
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            total += len(b)
            chunks.append((len(b), round(time.time() - t0, 2)))
            if total > 200000:
                break
    except Exception as e:
        print("  recv error after %d bytes: %s (t=%.2f)" % (total, e, time.time() - t0))
    s.close()
    print("  %s:%d%s -> total=%d bytes chunks=%s elapsed=%.2fs" % (host, port, path, total, chunks[:8], time.time() - t0))


print("1) direct Tailscale /health")
fetch("100.75.42.122", 8790, "/health", timeout=12)
print("2) direct Tailscale /sessions")
fetch("100.75.42.122", 8790, "/sessions", timeout=25)
print("3) SSH tunnel /health")
fetch("127.0.0.1", 8799, "/health", timeout=12)
print("4) SSH tunnel /sessions")
fetch("127.0.0.1", 8799, "/sessions", timeout=25)
print("5) windows-local agentd /sessions")
fetch("127.0.0.1", 8790, "/sessions", timeout=25)
