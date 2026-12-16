"""The network guard runs in a child process: audit hooks cannot be removed once installed."""

import subprocess
import sys

import pytest

from icloud_mail_mcp.readonly_imap import ConnectionFailed, open_session
from icloud_mail_mcp.settings import FolderPolicy


def run(code: str) -> str:
    prelude = "from icloud_mail_mcp.readonly_imap import install_network_guard\ninstall_network_guard()\n"
    p = subprocess.run([sys.executable, "-c", prelude + code], capture_output=True, text=True, timeout=30)
    return p.stdout + p.stderr


def test_other_host_lookup_blocked():
    out = run("import socket\ntry:\n    socket.getaddrinfo('example.com', 443)\nexcept PermissionError as e:\n    print('BLOCKED', e)\n")
    assert "BLOCKED Network access blocked: only imap.mail.me.com is allowed, not example.com" in out


def test_ip_literal_blocked():
    out = run("import socket\ntry:\n    socket.create_connection(('1.1.1.1', 443), timeout=2)\nexcept PermissionError:\n    print('BLOCKED')\n")
    assert "BLOCKED" in out


def test_raw_connect_without_lookup_blocked():
    code = ("import socket\ns = socket.socket()\ntry:\n    s.connect(('1.1.1.1', 443))\n"
            "except PermissionError:\n    print('BLOCKED')\n")
    assert "BLOCKED" in run(code)


def test_unix_socket_not_blocked():
    code = ("import socket\ns = socket.socket(socket.AF_UNIX)\ntry:\n    s.connect('/nonexistent.sock')\n"
            "except PermissionError:\n    print('BLOCKED')\nexcept OSError:\n    print('ALLOWED')\n")
    assert "ALLOWED" in run(code)


def test_icloud_lookup_allowed():
    # Raise the audit event directly: same hook path, no real DNS query.
    out = run("import sys\nfrom icloud_mail_mcp.readonly_imap import HOST\n"
              "for name in (HOST, HOST.upper() + '.', HOST.encode()):\n"
              "    sys.audit('socket.getaddrinfo', name, 993, 0, 0, 0)\nprint('ALLOWED')\n")
    assert "ALLOWED" in out


def test_login_timeout_is_connection_failed():
    class SlowLogin:
        def login(self, *a):
            raise TimeoutError()

        def logout(self):
            pass

    with pytest.raises(ConnectionFailed) as e:
        with open_session("a@b.c", "pw", FolderPolicy(frozenset(), frozenset()),
                          _imap_factory=lambda *a: SlowLogin()):
            pass
    assert e.value.kind == "TimeoutError"


def run_raw(code: str) -> str:
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    return p.stdout + p.stderr


NORMAL_PATH = """
import socket
from icloud_mail_mcp import readonly_imap as r
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen()
port = srv.getsockname()[1]
r.PORT = port
# Stand-in resolver: HOST resolves to the local listener, no real DNS.
socket.getaddrinfo = lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
r.install_network_guard()
socket.create_connection((r.HOST, port), timeout=2).close()
print("CONNECTED")
try:
    socket.socket().connect(("127.0.0.1", port + 1))
except PermissionError:
    print("OTHER PORT BLOCKED")
"""


def test_normal_path_connects_and_other_port_blocked():
    out = run_raw(NORMAL_PATH)
    assert "CONNECTED" in out
    assert "OTHER PORT BLOCKED" in out


def test_reverse_lookup_blocked():
    out = run("import socket\ntry:\n    socket.getnameinfo(('17.0.0.1', 993), 0)\nexcept PermissionError:\n    print('BLOCKED')\n")
    assert "BLOCKED" in out


def test_sendmsg_on_connected_socket_allowed():
    # sendmsg without an address only works on a socket that already passed the connect check.
    out = run("import socket, sys\ns = socket.socket()\nsys.audit('socket.sendmsg', s, None)\nprint('ALLOWED')\n")
    assert "ALLOWED" in out
