"""Run inside the web service, under its actual unprivileged UID."""

import json
import os
import socket
from pathlib import Path

assert os.getuid() == 11001
assert not Path("/run/secrets").exists()
assert not Path("/policy").exists()
assert not Path("/var/run/docker.sock").exists()
try:
    assert not Path("/root/.ssh").exists()
except PermissionError:
    pass
active = Path("/runtime/active.yml")
assert active.is_file()
try:
    fd = os.open(active, os.O_WRONLY)
except OSError:
    pass
else:
    os.close(fd)
    raise AssertionError("Web can write active config")
with socket.socket(socket.AF_UNIX) as channel:
    channel.settimeout(5)
    channel.connect("/ipc/activate.sock")
    channel.sendall(b'{"job":"shell","path":"/bin/sh"}')
    channel.shutdown(socket.SHUT_WR)
    result = json.loads(channel.recv(512))
    assert result == {"ok": False, "error_code": "activation_blocked"}
# The internal management network must not reach the queue or worker loopback.
for port in (2525, 2526):
    with socket.socket() as channel:
        channel.settimeout(1)
        assert channel.connect_ex(("127.0.0.1", port)) != 0
print(
    "PASS: real UI UID, no secrets/policy/socket, active read-only, fixed IPC, isolated SMTP loopback"
)
