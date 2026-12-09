"""In-memory IMAP server behind the real imaplib code path. No network."""

import re

from icloud_mail_mcp.readonly_imap import _GuardedIMAP


class FakeServer:
    def __init__(self):
        self.folders = ['(\\HasNoChildren) "/" "INBOX"', '(\\HasNoChildren) "/" "Junk"',
                        '(\\HasNoChildren) "/" "Sent Messages"', '(\\Noselect \\HasChildren) "/" "Parent"']
        self.counts = {"INBOX": 3}
        self.uids = [1, 2, 3]
        self.messages = {}          # uid -> bytes payload
        self.uid_after_body = False  # iCloud style: UID comes after the literal
        self.login_ok = True
        self.received = []          # decoded command lines, tag stripped

    def respond(self, tag, line):
        self.received.append(line)
        cmd = line.split(" ")[0].upper()
        sub = line.split(" ")[1].upper() if cmd == "UID" else ""
        out = []
        if cmd == "CAPABILITY":
            out.append(b"* CAPABILITY IMAP4rev1")
        elif cmd == "LOGIN":
            if not self.login_ok:
                return [tag + b" NO [AUTHENTICATIONFAILED] Authentication failed."]
        elif cmd == "LIST":
            out += [b"* LIST " + f.encode() for f in self.folders]
        elif cmd == "STATUS":
            name = re.match(r'STATUS "(.*)" \(MESSAGES\)', line).group(1)
            out.append(f'* STATUS "{name}" (MESSAGES {self.counts.get(name, 0)})'.encode())
        elif cmd == "EXAMINE":
            out += [f"* {len(self.uids)} EXISTS".encode(), b"* OK [READ-ONLY] ok"]
            return out + [tag + b" OK [READ-ONLY] EXAMINE completed"]
        elif cmd == "UID" and sub == "SEARCH":
            out.append(b"* SEARCH " + " ".join(map(str, self.uids)).encode())
        elif cmd == "UID" and sub == "FETCH":
            uid_set = line.split(" ")[2]
            for n, uid in enumerate(int(u) for u in uid_set.split(",")):
                body = self.messages.get(uid)
                if body is None:
                    continue
                if self.uid_after_body:
                    out.append(f"* {n + 1} FETCH (BODY[] {{{len(body)}}}\r\n".encode() + body + f" UID {uid})".encode())
                else:
                    out.append(f"* {n + 1} FETCH (UID {uid} BODY[] {{{len(body)}}}\r\n".encode() + body + b")")
        elif cmd == "LOGOUT":
            out.append(b"* BYE logging out")
        return out + [tag + b" OK done"]


class FakeIMAP(_GuardedIMAP):
    """Real _GuardedIMAP and imaplib logic; only the socket is replaced."""

    server: FakeServer = None
    last = None

    def open(self, host="", port=993, timeout=None):
        self.host, self.port = host, port
        self._buf = b"* OK fake ready\r\n"
        FakeIMAP.last = self

    def send(self, data):
        m = re.match(rb"(\S+) (.*)\r\n$", data, re.S)
        tag, line = m.group(1), m.group(2).decode()
        self._buf += b"".join(r + b"\r\n" for r in self.server.respond(tag, line))

    def readline(self):
        i = self._buf.index(b"\r\n") + 2
        line, self._buf = self._buf[:i], self._buf[i:]
        return line

    def read(self, size):
        data, self._buf = self._buf[:size], self._buf[size:]
        return data

    def shutdown(self):
        pass


def factory(server):
    def make(host, port, ssl_context, timeout):
        FakeIMAP.server = server
        make.ssl_context = ssl_context
        make.host, make.port, make.timeout = host, port, timeout
        return FakeIMAP(host, port, ssl_context=ssl_context, timeout=timeout)
    return make
