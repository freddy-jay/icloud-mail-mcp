import ssl

import pytest

from fake_imap import FakeIMAP, FakeServer, factory
from icloud_mail_mcp.readonly_imap import (
    AccessDenied,
    ConnectionFailed,
    ImapError,
    LoginFailed,
    ReadOnlyViolation,
    open_session,
)
from icloud_mail_mcp.settings import FolderPolicy

ALL = FolderPolicy(frozenset(), frozenset())
NO_JUNK = FolderPolicy(frozenset(), frozenset({"Junk"}))


@pytest.fixture
def server():
    return FakeServer()


def session(server, policy=ALL):
    return open_session("me@icloud.com", "pw", policy, _imap_factory=factory(server))


def commands(server):
    return [line.split(" ")[0] if not line.startswith("UID") else " ".join(line.split(" ")[:2])
            for line in server.received]


# Unit

def test_allowlist_accepts_read_commands(server):
    server.messages = {1: b"Subject: hi\r\n\r\nbody"}
    with session(server) as s:
        s.list_folders()
        s.message_count("INBOX")
        s.examine("INBOX")
        s.uid_search(["ALL"])
        s.uid_fetch([1], "BODY.PEEK[]")
        FakeIMAP.last.noop()
    sent = commands(server)
    assert sent[0] == "CAPABILITY"
    # Newer imaplib asks for CAPABILITY again after LOGIN; it is a read command too.
    assert [c for c in sent if c != "CAPABILITY"] == ["LOGIN", "LIST", "STATUS", "EXAMINE",
                                                      "UID SEARCH", "UID FETCH", "NOOP", "LOGOUT"]


WRITE_COMMANDS = ["SELECT", "STORE", "COPY", "MOVE", "EXPUNGE", "DELETE", "APPEND",
                  "CREATE", "RENAME", "SUBSCRIBE", "UNSUBSCRIBE", "CLOSE", "AUTHENTICATE",
                  "SETACL", "SETQUOTA", "ENABLE"]


@pytest.mark.parametrize("name", WRITE_COMMANDS)
def test_allowlist_rejects_write_commands(server, name):
    with session(server):
        imap = FakeIMAP.last
        before = len(server.received)
        imap.state = "SELECTED"
        with pytest.raises(ReadOnlyViolation):
            imap._command(name, "x")
        assert len(server.received) == before


@pytest.mark.parametrize("sub", ["STORE", "COPY", "MOVE", "EXPUNGE"])
def test_uid_write_subcommands_rejected(server, sub):
    with session(server) as s:
        s.examine("INBOX")
        before = len(server.received)
        # Call the guarded send path directly: newer imaplib validates uid() arguments itself
        # and could fail first, which would not test the guard.
        with pytest.raises(ReadOnlyViolation):
            FakeIMAP.last._command("UID", sub, "1", "+FLAGS", "(\\Deleted)")
        assert len(server.received) == before


def test_select_without_readonly_blocked(server):
    with session(server):
        with pytest.raises(ReadOnlyViolation):
            FakeIMAP.last.select('"INBOX"')
    assert "SELECT" not in commands(server)


def test_literal_rejected(server):
    with session(server):
        imap = FakeIMAP.last
        imap.literal = b"x"
        with pytest.raises(ReadOnlyViolation):
            imap._command("NOOP")


@pytest.mark.parametrize("item", ["BODY.PEEK[]", "BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT)]"])
def test_fetch_items_accept_peek(server, item):
    server.messages = {1: b"x"}
    with session(server) as s:
        s.examine("INBOX")
        assert s.uid_fetch([1], item) == {1: b"x"}


@pytest.mark.parametrize("item", ["BODY[]", "BODY[TEXT]", "RFC822", "RFC822.TEXT", "RFC822.HEADER",
                                  "ENVELOPE FLAGS", "BODY.PEEK[] FLAGS", "(BODY[])", "body.peek[]"])
def test_fetch_items_reject_seen_setting(server, item):
    with session(server) as s:
        s.examine("INBOX")
        before = len(server.received)
        with pytest.raises(ReadOnlyViolation):
            s.uid_fetch([1], item)
        assert len(server.received) == before


@pytest.mark.parametrize("uids", [[0], [-1], [], ["1"], [True], [1.5]])
def test_uid_set_validation(server, uids):
    with session(server) as s:
        s.examine("INBOX")
        with pytest.raises(ReadOnlyViolation):
            s.uid_fetch(uids, "BODY.PEEK[]")


def test_uid_set_accepts_positive_ints(server):
    server.messages = {1: b"a", 2: b"b", 3: b"c"}
    with session(server) as s:
        s.examine("INBOX")
        assert s.uid_fetch([1, 2, 3], "BODY.PEEK[]") == {1: b"a", 2: b"b", 3: b"c"}
    assert "UID FETCH 1,2,3 (UID BODY.PEEK[])" in server.received


def test_uid_after_body_parsed(server):
    server.messages = {7: b"hello"}
    server.uid_after_body = True
    with session(server) as s:
        s.examine("INBOX")
        assert s.uid_fetch([7], "BODY.PEEK[]") == {7: b"hello"}


# Integration contract

def test_examine_not_select(server):
    with session(server) as s:
        s.examine("INBOX")
    assert 'EXAMINE "INBOX"' in server.received
    assert "SELECT" not in commands(server)


def test_status_count(server):
    with session(server) as s:
        assert s.message_count("INBOX") == 3
    assert 'STATUS "INBOX" (MESSAGES)' in server.received


def test_uid_search_returns_ints(server):
    server.uids = [4, 9, 12]
    with session(server) as s:
        s.examine("INBOX")
        assert s.uid_search(["FROM", '"a@b.c"']) == [4, 9, 12]
    assert 'UID SEARCH FROM "a@b.c"' in server.received


def test_tls_context_settings(server):
    make = factory(server)
    with open_session("me@icloud.com", "pw", ALL, _imap_factory=make):
        pass
    ctx = make.ssl_context
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert (make.host, make.port) == ("imap.mail.me.com", 993)
    assert make.timeout


def test_context_manager_logs_out(server):
    with pytest.raises(RuntimeError):
        with session(server):
            raise RuntimeError("boom")
    assert server.received[-1] == "LOGOUT"


def test_folder_policy_filters_list(server):
    with session(server, NO_JUNK) as s:
        assert s.list_folders() == ["INBOX", "Sent Messages"]


# Boundary

@pytest.mark.parametrize("bad", ["x\r\nA1 STORE 1 +FLAGS (\\Deleted)", "x\nY", "x\rY"])
def test_crlf_injection_rejected(server, bad):
    with session(server) as s:
        s.examine("INBOX")
        before = len(server.received)
        with pytest.raises(ReadOnlyViolation):
            s.uid_search(["SUBJECT", bad])
        assert len(server.received) == before


def test_nul_rejected(server):
    with session(server) as s:
        s.examine("INBOX")
        with pytest.raises(ReadOnlyViolation):
            s.uid_search(["SUBJECT", "a\0b"])


def test_crlf_in_folder_rejected(server):
    with session(server) as s:
        with pytest.raises(ReadOnlyViolation):
            s.examine("INBOX\r\nA1 DELETE INBOX")


def test_denied_folder_examine(server):
    with session(server, NO_JUNK) as s:
        before = len(server.received)
        with pytest.raises(AccessDenied):
            s.examine("Junk")
        with pytest.raises(AccessDenied):
            s.message_count("Junk")
        assert len(server.received) == before


def test_folder_with_space_and_quote_is_quoted(server):
    with session(server) as s:
        s.examine('Foo "Bar"')
        s.examine("Sent Messages")
    assert 'EXAMINE "Foo \\"Bar\\""' in server.received
    assert 'EXAMINE "Sent Messages"' in server.received


def test_login_failure(server):
    server.login_ok = False
    with pytest.raises(LoginFailed) as e:
        with session(server):
            pass
    assert "pw" not in str(e.value).split()


def test_connection_failure():
    def broken(*a, **k):
        raise ssl.SSLError("bad cert")
    with pytest.raises(ConnectionFailed) as e:
        with open_session("me@icloud.com", "pw", ALL, _imap_factory=broken):
            pass
    assert e.value.kind == "SSLError"


def test_server_no_is_imap_error(server):
    def respond_no(tag, line, orig=server.respond):
        if line.startswith("EXAMINE"):
            server.received.append(line)
            return [tag + b" NO Mailbox does not exist"]
        return orig(tag, line)
    server.respond = respond_no
    with session(server) as s:
        with pytest.raises(ImapError):
            s.examine("Nope")


# Behavior

def test_read_message_stays_unread(server):
    server.messages = {1: b"Subject: hi\r\n\r\nbody"}
    with session(server) as s:
        s.examine("INBOX")
        s.uid_fetch([1], "BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT)]")
        s.uid_fetch([1], "BODY.PEEK[]")
    fetches = [line for line in server.received if line.startswith("UID FETCH")]
    assert fetches and all("BODY.PEEK[" in f and "BODY[" not in f for f in fetches)
    assert not any("STORE" in line or "SELECT" in line for line in server.received)


# Final review fixes

@pytest.mark.parametrize("item", ["(UID BODY[])", "(BODY[TEXT])", "(RFC822)", "(UID BODY.PEEK[] FLAGS)", "(UID BODY.PEEK[])\nX"])
def test_layer2_rejects_unsafe_fetch_items(server, item):
    with session(server) as s:
        s.examine("INBOX")
        before = len(server.received)
        with pytest.raises(ReadOnlyViolation):
            FakeIMAP.last._command("UID", "FETCH", "1", item)
        assert len(server.received) == before


def test_layer2_rejects_bad_uid_set(server):
    with session(server) as s:
        s.examine("INBOX")
        with pytest.raises(ReadOnlyViolation):
            FakeIMAP.last._command("UID", "FETCH", "1:*", "(UID BODY.PEEK[])")


def test_utf7_folder_names_decoded(server):
    server.folders = ['(\\HasNoChildren) "/" "INBOX"', '(\\HasNoChildren) "/" "Spam &AOg-"',
                      '(\\HasNoChildren) "/" "A&-B"']
    with session(server) as s:
        assert s.list_folders() == ["INBOX", "Spam è", "A&B"]


def test_utf7_deny_matches_unicode_name(server):
    server.folders = ['(\\HasNoChildren) "/" "Spam &AOg-"']
    policy = FolderPolicy(frozenset(), frozenset({"Spam è"}))
    with session(server, policy) as s:
        assert s.list_folders() == []
        with pytest.raises(AccessDenied):
            s.examine("Spam è")
        s.examine("Spam &AOg-")  # a literal name: encoded, so it cannot reach the denied folder
    assert 'EXAMINE "Spam &-AOg-"' in server.received


def test_utf7_folder_encoded_on_examine(server):
    with session(server) as s:
        s.examine("Spam è")
        s.examine("A&B")
    assert 'EXAMINE "Spam &AOg-"' in server.received
    assert 'EXAMINE "A&-B"' in server.received
