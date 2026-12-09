"""The read-only trust boundary.

This is the only module that talks IMAP. Every rule that keeps the tool read-only
lives here, in two layers:

1. ReadOnlySession exposes only read methods and validates their arguments.
2. _GuardedIMAP overrides imaplib's single low-level send path (_command), so any
   command outside READ_COMMANDS fails before it reaches the network, even if a
   future edit calls imaplib directly.

Audit this file to audit the read-only guarantee.
"""

import base64
import imaplib
import re
import socket
import ssl
import sys
from contextlib import contextmanager
from typing import Callable, Iterator

from .settings import FolderPolicy

HOST = "imap.mail.me.com"
PORT = 993
TIMEOUT_SECONDS = 30

READ_COMMANDS = frozenset({"LOGIN", "CAPABILITY", "LIST", "STATUS", "EXAMINE", "NOOP", "LOGOUT"})
READ_UID_COMMANDS = frozenset({"SEARCH", "FETCH"})
_FETCH_ITEM = re.compile(r"BODY\.PEEK\[(HEADER\.FIELDS \([A-Z0-9 -]+\))?\]")
_FETCH_ARG = re.compile(r"\(UID (" + _FETCH_ITEM.pattern + r")\)")
_UID_SET = re.compile(r"[0-9]+(,[0-9]+)*")
_FORBIDDEN_CHARS = ("\r", "\n", "\0")


class ReadOnlyViolation(Exception):
    """A request would change mail or is not provably read-only."""


class AccessDenied(Exception):
    """The user's settings do not allow this folder."""


class LoginFailed(Exception):
    pass


class ConnectionFailed(Exception):
    def __init__(self, kind: str):
        super().__init__(f"Could not reach iCloud mail: {kind}")
        self.kind = kind


class ImapError(Exception):
    """The server refused a read request (e.g. folder does not exist)."""


def _check_arg(arg) -> None:
    text = arg.decode("latin-1") if isinstance(arg, bytes) else str(arg)
    if any(c in text for c in _FORBIDDEN_CHARS):
        raise ReadOnlyViolation("CR, LF and NUL are not allowed in IMAP arguments")


class _GuardedIMAP(imaplib.IMAP4_SSL):
    """imaplib with an allowlist on its one send path. Layer 2 of the guard."""

    def _command(self, name, *args):
        if name not in READ_COMMANDS and not (
            name == "UID" and args and str(args[0]).upper() in READ_UID_COMMANDS
        ):
            sub = f" {args[0]}" if name == "UID" and args else ""
            raise ReadOnlyViolation(f"IMAP command not allowed: {name}{sub}")
        if name == "UID" and str(args[0]).upper() == "FETCH" and not (
            len(args) == 3 and _UID_SET.fullmatch(str(args[1])) and _FETCH_ARG.fullmatch(str(args[2]))
        ):
            raise ReadOnlyViolation("UID FETCH allows only a UID list and BODY.PEEK items")
        if self.literal is not None:
            self.literal = None
            raise ReadOnlyViolation("IMAP literals are not allowed")
        for arg in args:
            if arg is not None:
                _check_arg(arg)
        return super()._command(name, *args)


def quote(text: str) -> str:
    """IMAP quoted string. Rejects CR, LF and NUL."""
    _check_arg(text)
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def utf7_encode(name: str) -> str:
    """Unicode folder name to IMAP modified UTF-7 (RFC 3501 5.1.3)."""
    out, pending = [], []

    def flush():
        if pending:
            b64 = base64.b64encode("".join(pending).encode("utf-16-be")).decode()
            out.append("&" + b64.rstrip("=").replace("/", ",") + "-")
            pending.clear()

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            pending.append(ch)
    flush()
    return "".join(out)


def utf7_decode(name: str) -> str:
    """IMAP modified UTF-7 folder name to Unicode. Invalid input is returned unchanged."""
    try:
        parts = re.split(r"&([^-]*)-", name)
        out = []
        for i, part in enumerate(parts):
            if i % 2 == 0:
                out.append(part)
            elif part == "":
                out.append("&")
            else:
                b64 = part.replace(",", "/")
                out.append(base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-16-be"))
        return "".join(out)
    except ValueError:
        return name


def _unquote(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return re.sub(r'\\(.)', r"\1", text[1:-1])
    return text


def _ok(response):
    typ, data = response
    if typ != "OK":
        detail = data[0].decode("utf-8", "replace") if data and isinstance(data[0], bytes) else ""
        raise ImapError(f"Server refused: {typ} {detail}".strip())
    return data


_LIST_LINE = re.compile(r'^\((?P<flags>[^)]*)\) (?P<delim>"[^"]*"|NIL) (?P<name>.+)$')
_UID = re.compile(rb"UID (\d+)")


class ReadOnlySession:
    """Layer 1 of the guard: only read methods exist, and each validates its input."""

    def __init__(self, imap: _GuardedIMAP, policy: FolderPolicy):
        self._imap = imap
        self._policy = policy

    def _folder(self, folder: str) -> str:
        """folder is a Unicode name, as list_folders returns it."""
        _check_arg(folder)
        quoted = quote(utf7_encode(folder))
        if not self._policy.allows(folder):
            raise AccessDenied(f"Folder not allowed by your settings: {folder}")
        return quoted

    def list_folders(self) -> list[str]:
        data = _ok(self._imap.list())
        names = []
        for item in data:
            if not isinstance(item, bytes):
                continue  # literal-encoded names are skipped
            m = _LIST_LINE.match(item.decode("utf-8", "replace"))
            if not m or "\\noselect" in m.group("flags").lower():
                continue
            name = utf7_decode(_unquote(m.group("name")))
            if self._policy.allows(name):
                names.append(name)
        return names

    def message_count(self, folder: str) -> int:
        data = _ok(self._imap.status(self._folder(folder), "(MESSAGES)"))
        m = re.search(rb"MESSAGES (\d+)", data[0] or b"")
        return int(m.group(1)) if m else 0

    def examine(self, folder: str) -> None:
        _ok(self._imap.select(self._folder(folder), readonly=True))

    def uid_search(self, criteria: list[str]) -> list[int]:
        for c in criteria:
            _check_arg(c)
        data = _ok(self._imap.uid("SEARCH", *criteria))
        return [int(u) for u in (data[0] or b"").split()]

    def uid_fetch(self, uids: list[int], item: str) -> dict[int, bytes]:
        if not uids or not all(type(u) is int and u > 0 for u in uids):
            raise ReadOnlyViolation("UIDs must be a non-empty list of positive integers")
        if not _FETCH_ITEM.fullmatch(item):
            raise ReadOnlyViolation(f"Fetch item not allowed: {item}")
        uid_set = ",".join(str(u) for u in uids)
        data = _ok(self._imap.uid("FETCH", uid_set, f"(UID {item})"))
        result: dict[int, bytes] = {}
        for i, part in enumerate(data):
            if not isinstance(part, tuple):
                continue
            header, payload = part
            m = _UID.search(header)
            if not m and i + 1 < len(data) and isinstance(data[i + 1], bytes):
                m = _UID.search(data[i + 1])  # UID sent after the literal
            if m:
                result[int(m.group(1))] = payload
        return result


def _tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


@contextmanager
def open_session(
    account: str,
    password: str,
    policy: FolderPolicy,
    *,
    _imap_factory: Callable[..., _GuardedIMAP] | None = None,
) -> Iterator[ReadOnlySession]:
    """TLS connect, log in, yield a read-only session, always log out."""
    factory = _imap_factory or (
        lambda host, port, ssl_context, timeout: _GuardedIMAP(
            host, port, ssl_context=ssl_context, timeout=timeout
        )
    )
    try:
        imap = factory(HOST, PORT, _tls_context(), TIMEOUT_SECONDS)
    except (OSError, imaplib.IMAP4.error) as e:
        raise ConnectionFailed(type(e).__name__) from None
    try:
        try:
            imap.login(account, password)
        except (imaplib.IMAP4.abort, OSError) as e:
            raise ConnectionFailed(type(e).__name__) from None
        except imaplib.IMAP4.error:
            raise LoginFailed("iCloud login failed") from None
        try:
            yield ReadOnlySession(imap, policy)
        except imaplib.IMAP4.abort as e:
            raise ConnectionFailed(type(e).__name__) from None
        except OSError as e:
            raise ConnectionFailed(type(e).__name__) from None
        except imaplib.IMAP4.error as e:
            raise ImapError(str(e)) from None
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def _host_name(host) -> str:
    return (host.decode() if isinstance(host, bytes) else str(host)).lower().rstrip(".")


def install_network_guard() -> None:
    """Allow this process to reach HOST:PORT and nothing else, for the rest of its life.

    A Python audit hook (it cannot be removed) blocks DNS lookups of any other name, all
    reverse lookups, and any TCP/UDP connection except to PORT on an address that came from
    looking up HOST. It covers Python's socket module only; native code that skips it is
    out of reach. Unix sockets and pipes are not network and are not affected.
    """
    allowed_ips: set[str] = set()
    real_getaddrinfo = socket.getaddrinfo

    def recording_getaddrinfo(host, *args, **kwargs):
        results = real_getaddrinfo(host, *args, **kwargs)
        if _host_name(host) == HOST:
            allowed_ips.update(r[4][0] for r in results)
        return results

    def hook(event: str, args: tuple) -> None:
        if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex",
                     "socket.gethostbyaddr"):
            if _host_name(args[0]) != HOST:
                raise PermissionError(f"Network access blocked: only {HOST} is allowed, not {args[0]}")
        elif event == "socket.getnameinfo":
            raise PermissionError("Network access blocked: reverse DNS lookups are not allowed")
        elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            sock, address = args[0], args[-1]
            if event == "socket.sendmsg" and address is None:
                return  # connected socket: its connect already passed this check
            if sock.family in (socket.AF_INET, socket.AF_INET6) and (
                not isinstance(address, tuple) or address[0] not in allowed_ips or address[1] != PORT
            ):
                raise PermissionError(f"Network access blocked: only {HOST} is allowed")

    socket.getaddrinfo = recording_getaddrinfo
    sys.addaudithook(hook)
