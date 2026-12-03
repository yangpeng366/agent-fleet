import socket, time, sys

host = sys.argv[1]
port = int(sys.argv[2])
n = int(sys.argv[3]) if len(sys.argv) > 3 else 10240

t0 = time.time()
try:
    s = socket.create_connection((host, port), timeout=20)
except Exception as e:
    print("connect failed:", e)
    sys.exit(1)
print("connected in %.2f" % (time.time() - t0), flush=True)
total = 0
try:
    while True:
        b = s.recv(65536)
        if not b:
            break
        total += len(b)
        if len(total) and total % 4096 == 0:
            print("  %d bytes t=%.2f" % (total, time.time() - t0), flush=True)
        if total >= n * 4:
            break
except Exception as e:
    print("recv error after %d bytes: %s (t=%.2f)" % (total, e, time.time() - t0))
print("TOTAL %d bytes in %.2fs" % (total, time.time() - t0))
s.close()

