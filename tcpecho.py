import socket

s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("100.75.42.122", 8890))
s.listen(5)
while True:
    c, a = s.accept()
    try:
        c.sendall(b"A" * 10240)
    finally:
        c.close()
