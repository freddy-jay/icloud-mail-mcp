import locale
from contextlib import contextmanager
from datetime import date
from email.message import EmailMessage

import pytest

from icloud_mail_mcp.mail_reader import (
    Attachment,
    AttachmentData,
    FolderInfo,
    MailReader,
    MessageNotFound,
    SearchError,
    SearchFilters,
)
from icloud_mail_mcp.settings import Limits

from icloud_mail_mcp.mail_reader import HEADER_ITEM  # noqa: E402


class FakeSession:
    def __init__(self, messages=None, folders=None):
        self.messages = messages or {}   # uid -> bytes
        self.folders = folders or {"INBOX": 2, "Archive": 5}
        self.search_result = sorted(self.messages)
        self.calls = []

    def list_folders(self):
        self.calls.append(("list_folders",))
        return list(self.folders)

    def message_count(self, folder):
        self.calls.append(("message_count", folder))
        return self.folders[folder]

    def examine(self, folder):
        self.calls.append(("examine", folder))

    def uid_search(self, criteria):
        self.calls.append(("uid_search", criteria))
        return self.search_result

    def uid_fetch(self, uids, item):
        self.calls.append(("uid_fetch", uids, item))
        out = {}
        for u in uids:
            if u in self.messages:
                raw = self.messages[u]
                out[u] = raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n" if item == HEADER_ITEM else raw
        return out


def reader(session, max_results=25, max_body_chars=20000):
    @contextmanager
    def factory():
        yield session
    return MailReader(factory, Limits(max_results, max_body_chars))


def mail(subject="Hello", body="Plain body", html=None, attach=None, sender="Ann <ann@x.com>"):
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "me@icloud.com"
    m["Cc"] = "bob@x.com"
    m["Subject"] = subject
    m["Date"] = "Mon, 05 Jan 2026 10:00:00 +0100"
    if body is not None:
        m.set_content(body)
    if html is not None:
        if body is None:
            m.set_content(html, subtype="html")
        else:
            m.add_alternative(html, subtype="html")
    if attach:
        m.add_attachment(attach, maintype="application", subtype="pdf", filename="x.pdf")
    return m.as_bytes().replace(b"\n", b"\r\n")


def crit(filters):
    s = FakeSession()
    reader(s).search("INBOX", filters)
    return next(c[1] for c in s.calls if c[0] == "uid_search")


# Unit

def test_filters_to_criteria():
    assert crit(SearchFilters(from_="a@b.c")) == ["FROM", '"a@b.c"']
    assert crit(SearchFilters(to="t@x")) == ["TO", '"t@x"']
    assert crit(SearchFilters(subject="hi there")) == ["SUBJECT", '"hi there"']
    assert crit(SearchFilters(text="word")) == ["TEXT", '"word"']
    assert crit(SearchFilters(before=date(2026, 12, 1))) == ["BEFORE", "01-Dec-2026"]
    assert crit(SearchFilters(unread_only=True)) == ["UNSEEN"]
    assert crit(SearchFilters(from_="a", unread_only=True)) == ["FROM", '"a"', "UNSEEN"]


def test_empty_filters():
    assert crit(SearchFilters()) == ["ALL"]


def test_date_format():
    assert crit(SearchFilters(since=date(2026, 1, 5))) == ["SINCE", "05-Jan-2026"]


def test_plain_text_preferred():
    s = FakeSession({1: mail(body="the text", html="<p>the html</p>")})
    assert reader(s).get_message("INBOX", 1).body.strip() == "the text"


def test_html_fallback():
    s = FakeSession({1: mail(body=None, html="<p>Hi <b>there</b></p><script>x()</script><style>p{}</style>")})
    body = reader(s).get_message("INBOX", 1).body
    assert "Hi" in body and "there" in body
    assert "<" not in body and "x()" not in body and "p{}" not in body


def test_encoded_headers():
    raw = mail(subject="x").replace(b"Subject: x", b"Subject: =?utf-8?q?Caff=C3=A8?=")
    s = FakeSession({1: raw})
    assert reader(s).get_message("INBOX", 1).subject == "Caffè"
    assert reader(s).search("INBOX", SearchFilters())[0].subject == "Caffè"


def test_attachments_listed():
    s = FakeSession({1: mail(attach=b"%PDF" * 10)})
    m = reader(s).get_message("INBOX", 1)
    assert m.attachments == [Attachment(0, "x.pdf", "application/pdf", 40)]
    assert "%PDF" not in m.body


def test_list_folders_with_counts():
    assert reader(FakeSession()).list_folders() == [FolderInfo("INBOX", 2), FolderInfo("Archive", 5)]


# Integration contract

def test_search_uses_examine_and_uid_search():
    s = FakeSession({1: mail()})
    reader(s).search("Archive", SearchFilters())
    assert [c[0] for c in s.calls][:2] == ["examine", "uid_search"]
    assert s.calls[0] == ("examine", "Archive")


def test_summary_fetch_items():
    s = FakeSession({1: mail(), 2: mail()})
    reader(s).search("INBOX", SearchFilters())
    fetches = [c for c in s.calls if c[0] == "uid_fetch"]
    assert fetches == [("uid_fetch", [2, 1], HEADER_ITEM)]


def test_message_fetch_items():
    s = FakeSession({3: mail()})
    reader(s).get_message("INBOX", 3)
    assert [c for c in s.calls if c[0] == "uid_fetch"] == [("uid_fetch", [3], "BODY.PEEK[]")]


def test_summary_fields():
    s = FakeSession({1: mail(subject="One"), 2: mail(subject="Two")})
    res = reader(s).search("INBOX", SearchFilters())
    assert [r.uid for r in res] == [2, 1]
    assert res[0].subject == "Two"
    assert res[0].from_ == "Ann <ann@x.com>"
    assert res[0].to == "me@icloud.com"
    assert res[0].date == "2026-01-05T10:00:00+01:00"


def test_message_fields():
    m = reader(FakeSession({1: mail()})).get_message("INBOX", 1)
    assert (m.uid, m.from_, m.to, m.cc, m.subject) == (1, "Ann <ann@x.com>", "me@icloud.com", "bob@x.com", "Hello")
    assert m.truncated is False


# Boundary

def test_max_results_cap():
    s = FakeSession({u: mail() for u in range(1, 501)})
    res = reader(s, max_results=50).search("INBOX", SearchFilters())
    assert len(res) == 50
    assert res[0].uid == 500 and res[-1].uid == 451


def test_body_cap():
    m = reader(FakeSession({1: mail(body="x" * 100)}), max_body_chars=10).get_message("INBOX", 1)
    assert m.body == "x" * 10
    assert m.truncated is True


def test_unknown_uid():
    with pytest.raises(MessageNotFound):
        reader(FakeSession()).get_message("INBOX", 99)


def test_quote_escaping():
    assert crit(SearchFilters(subject='say "hi" \\ bye')) == ["SUBJECT", '"say \\"hi\\" \\\\ bye"']


def test_malformed_mime():
    raw = b"Subject: broken\r\nContent-Type: multipart/mixed; boundary=\"zz\"\r\n\r\n--zz\r\nno end"
    m = reader(FakeSession({1: raw})).get_message("INBOX", 1)
    assert m.subject == "broken"
    assert isinstance(m.body, str)


def test_no_matches():
    s = FakeSession()
    assert reader(s).search("INBOX", SearchFilters(from_="nobody")) == []
    assert not any(c[0] == "uid_fetch" for c in s.calls)


# Review Focus

def test_since_is_english_under_other_locale():
    old = locale.setlocale(locale.LC_TIME)
    try:
        locale.setlocale(locale.LC_TIME, "it_IT.UTF-8")
    except locale.Error:
        pytest.skip("it_IT locale not installed")
    try:
        assert crit(SearchFilters(since=date(2026, 1, 5))) == ["SINCE", "05-Jan-2026"]
    finally:
        locale.setlocale(locale.LC_TIME, old)


@pytest.mark.parametrize("field", ["from_", "to", "subject", "text"])
def test_non_ascii_filter_rejected(field):
    s = FakeSession()
    with pytest.raises(SearchError):
        reader(s).search("INBOX", SearchFilters(**{field: "perché"}))
    assert s.calls == []


def test_big_mailbox_fetches_only_newest():
    s = FakeSession()
    s.search_result = list(range(1, 50001))
    reader(s, max_results=25).search("INBOX", SearchFilters())
    fetch = next(c for c in s.calls if c[0] == "uid_fetch")
    assert fetch[1] == list(range(50000, 49975, -1))


# Behavior

def test_find_and_read():
    s = FakeSession({1: mail(subject="Invoice", body="Pay 10 EUR", sender="shop@x.com"),
                     2: mail(subject="Other")})
    s.search_result = [1]  # what the server returns for FROM "shop@x.com"
    r = reader(s)
    [hit] = r.search("INBOX", SearchFilters(from_="shop@x.com"))
    assert ("uid_search", ["FROM", '"shop@x.com"']) in s.calls
    msg = r.get_message("INBOX", hit.uid)
    assert msg.subject == "Invoice"
    assert "Pay 10 EUR" in msg.body


# Attachments

def two_attachments():
    m = EmailMessage()
    m["From"], m["Subject"] = "a@b.c", "files"
    m.set_content("see files")
    m.add_attachment(b"col1,col2", maintype="text", subtype="csv", filename="data.csv")
    m.add_attachment(b"\x89PNG", maintype="application", subtype="octet-stream", filename="pic.png")
    return m.as_bytes()


def test_attachment_index_and_type():
    m = reader(FakeSession({1: two_attachments()})).get_message("INBOX", 1)
    assert m.attachments == [Attachment(0, "data.csv", "text/csv", 9),
                             Attachment(1, "pic.png", "image/png", 4)]  # octet-stream guessed from name


def test_get_attachment():
    s = FakeSession({1: two_attachments()})
    a = reader(s).get_attachment("INBOX", 1, 0)
    assert a == AttachmentData("data.csv", "text/csv", b"col1,col2")
    assert [c for c in s.calls if c[0] == "uid_fetch"] == [("uid_fetch", [1], "BODY.PEEK[]")]


@pytest.mark.parametrize("index", [2, -1])
def test_get_attachment_bad_index(index):
    with pytest.raises(MessageNotFound, match="attachment"):
        reader(FakeSession({1: two_attachments()})).get_attachment("INBOX", 1, index)


def test_get_attachment_unknown_uid():
    with pytest.raises(MessageNotFound):
        reader(FakeSession()).get_attachment("INBOX", 9, 0)
