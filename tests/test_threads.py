from contextlib import contextmanager
from email.message import EmailMessage

import pytest

from icloud_mail_mcp.mail_reader import MailReader, SearchFilters
from icloud_mail_mcp.readonly_imap import AccessDenied, ImapError
from icloud_mail_mcp.settings import Limits


def mail(mid, frm, body, date, subject="Budget", reply_to=None, refs=()):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = frm, "me@icloud.com", subject, date
    m["Message-ID"] = mid
    if reply_to:
        m["In-Reply-To"] = reply_to
    if refs:
        m["References"] = " ".join(refs)
    m.set_content(body)
    return m.as_bytes()


class FakeMailbox:
    """Several folders; HEADER searches are evaluated on the stored headers."""

    def __init__(self, folders, denied=()):
        self.folders = folders  # name -> {uid: raw}
        self.denied = set(denied)
        self.current = None
        self.calls = []

    def list_folders(self):
        return [f for f in self.folders if f not in self.denied]

    def message_count(self, folder):
        return len(self.folders[folder])

    def examine(self, folder):
        self.calls.append(("examine", folder))
        if folder in self.denied:
            raise AccessDenied(folder)
        if folder not in self.folders:
            raise ImapError("no such folder")
        self.current = folder

    def uid_search(self, criteria):
        self.calls.append(("uid_search", criteria))
        box = self.folders[self.current]
        pairs = [(criteria[i + 1].lower(), criteria[i + 2].strip('"'))
                 for i, c in enumerate(criteria) if c == "HEADER"]
        if not pairs:
            return sorted(box)
        hits = []
        for uid, raw in box.items():
            head = raw.split(b"\n\n")[0].decode().lower()
            for field, value in pairs:
                for line in head.splitlines():
                    if line.startswith(field + ":") and value.lower() in line:
                        hits.append(uid)
        return sorted(set(hits))

    def uid_fetch(self, uids, item):
        self.calls.append(("uid_fetch", self.current, uids, item))
        box = self.folders[self.current]
        out = {}
        for u in uids:
            if u in box:
                out[u] = box[u].split(b"\n\n")[0] + b"\n\n" if "HEADER" in item else box[u]
        return out


def reader(box, max_results=25):
    @contextmanager
    def factory():
        yield box
    return MailReader(factory, Limits(max_results, 20000))


A = "<a@x.com>"
B = "<b@icloud.com>"
C = "<c@x.com>"
M1 = mail(A, "Ann <ann@x.com>", "Can you approve 300 EUR?", "Mon, 01 Dec 2026 10:00:00 +0000")
M2 = mail(B, "me@icloud.com", "Only 250.\n\nOn Mon, 1 Dec 2026, Ann wrote:\n> Can you approve 300 EUR?",
          "Mon, 01 Dec 2026 12:00:00 +0000", "Re: Budget", A, (A,))
M3 = mail(C, "Ann <ann@x.com>", "Ok, 250 it is.\n\n> Only 250.", "Tue, 02 Dec 2026 09:00:00 +0000",
          "Re: Budget", B, (A, B))
OTHER = mail("<z@y.com>", "Bob <bob@y.com>", "Lunch?", "Tue, 02 Dec 2026 11:00:00 +0000", "Lunch")


def box(**kw):
    return FakeMailbox({"INBOX": {10: M1, 12: M3, 13: OTHER}, "Sent Messages": {5: M2}}, **kw)


def test_thread_spans_inbox_and_sent_in_date_order():
    t = reader(box()).get_thread("INBOX", 12)
    assert [(m.folder, m.uid) for m in t.messages] == [("INBOX", 10), ("Sent Messages", 5), ("INBOX", 12)]
    assert t.subject == "Budget"
    assert t.participants == ["Ann <ann@x.com>", "me@icloud.com"]


def test_thread_bodies_have_quotes_removed():
    t = reader(box()).get_thread("INBOX", 12)
    assert [m.body for m in t.messages] == ["Can you approve 300 EUR?", "Only 250.", "Ok, 250 it is."]
    assert [m.quoted_removed for m in t.messages] == [False, True, True]


def test_thread_from_the_first_message():
    t = reader(box()).get_thread("INBOX", 10)
    assert [m.uid for m in t.messages] == [10, 5, 12]


def test_thread_search_uses_header_criteria_only():
    b = box()
    reader(b).get_thread("INBOX", 12)
    searches = [c[1] for c in b.calls if c[0] == "uid_search"]
    assert searches and all("HEADER" in s for s in searches)
    assert all(c[3] == "BODY.PEEK[]" or "HEADER" in c[3] for c in b.calls if c[0] == "uid_fetch")


def test_thread_skips_denied_sent_folder():
    t = reader(box(denied={"Sent Messages"})).get_thread("INBOX", 12)
    assert [m.uid for m in t.messages] == [10, 12]


def test_thread_without_sent_folder():
    b = FakeMailbox({"INBOX": {10: M1, 12: M3}})
    assert [m.uid for m in reader(b).get_thread("INBOX", 12).messages] == [10, 12]


def test_single_message_thread():
    t = reader(box()).get_thread("INBOX", 13)
    assert [m.uid for m in t.messages] == [13]


def test_message_without_ids():
    raw = b"From: a@b.c\nSubject: x\n\nhello"
    t = reader(FakeMailbox({"INBOX": {1: raw}})).get_thread("INBOX", 1)
    assert [m.uid for m in t.messages] == [1]


def test_thread_capped_newest_kept():
    t = reader(box(), max_results=2).get_thread("INBOX", 12)
    assert [m.uid for m in t.messages] == [5, 12]
    assert t.truncated is True


def test_search_reports_thread_id_and_size():
    res = reader(box()).search("INBOX", SearchFilters())
    by_uid = {m.uid: m for m in res}
    assert by_uid[10].thread_id == by_uid[12].thread_id == A
    assert by_uid[10].thread_size == by_uid[12].thread_size == 2
    assert by_uid[13].thread_size == 1


def test_get_message_strips_quotes_by_default():
    m = reader(box()).get_message("INBOX", 12)
    assert (m.body, m.quoted_removed) == ("Ok, 250 it is.", True)


def test_get_message_keep_quoted():
    m = reader(box()).get_message("INBOX", 12, keep_quoted=True)
    assert "> Only 250." in m.body
    assert m.quoted_removed is False


def test_unknown_uid():
    from icloud_mail_mcp.mail_reader import MessageNotFound
    with pytest.raises(MessageNotFound):
        reader(box()).get_thread("INBOX", 99)


def test_thread_subject_keeps_fwd():
    raw = mail("<f@x.com>", "Dana <d@x.com>", "see below", "Mon, 01 Dec 2026 10:00:00 +0000", "Fwd: Invoice 5521")
    t = reader(FakeMailbox({"INBOX": {1: raw}})).get_thread("INBOX", 1)
    assert t.subject == "Fwd: Invoice 5521"


def test_thread_subject_drops_reply_prefix():
    t = reader(box(), max_results=1).get_thread("INBOX", 12)
    assert t.subject == "Budget"


def test_forward_not_stripped():
    # Outlook forwards look like a reply header block; a message that is not a reply is never cut.
    body = "FYI, see below.\n\nFrom: Ann <ann@x.com>\nSent: Monday\nTo: Bob\nSubject: Invoice\n\nThe invoice is 300 EUR."
    raw = mail("<f@x.com>", "Dana <d@x.com>", body, "Mon, 01 Dec 2026 10:00:00 +0000", "FW: Invoice")
    m = reader(FakeMailbox({"INBOX": {1: raw}})).get_message("INBOX", 1)
    assert "300 EUR" in m.body and m.quoted_removed is False


def test_forward_inside_thread_not_stripped():
    body = "See below.\n\nFrom: Ann <ann@x.com>\nSent: Monday\nTo: Bob\nSubject: Invoice\n\nThe invoice is 300 EUR."
    raw = mail("<f@x.com>", "Dana <d@x.com>", body, "Mon, 01 Dec 2026 10:00:00 +0000", "Fwd: Budget", A, (A,))
    m = reader(FakeMailbox({"INBOX": {1: raw}})).get_message("INBOX", 1)
    assert "300 EUR" in m.body


def test_gt_line_in_non_reply_kept():
    raw = mail("<n@x.com>", "Ann <ann@x.com>", "Approved.\n> Max 300 EUR", "Mon, 01 Dec 2026 10:00:00 +0000")
    m = reader(FakeMailbox({"INBOX": {1: raw}})).get_message("INBOX", 1)
    assert "Max 300 EUR" in m.body


def test_thread_dedups_same_message_in_two_folders():
    b = FakeMailbox({"INBOX": {10: M1, 12: M3}, "Sent Messages": {5: M2, 6: M3}})
    t = reader(b).get_thread("INBOX", 12)
    assert [(m.folder, m.uid) for m in t.messages] == [("INBOX", 10), ("Sent Messages", 5), ("INBOX", 12)]


def test_criteria_keep_own_id_with_many_references():
    from icloud_mail_mcp.mail_reader import _parse, _thread_criteria
    refs = [f"<r{i}@x.com>" for i in range(30)]
    raw = mail("<own@x.com>", "a@x.com", "hi", "Mon, 01 Dec 2026 10:00:00 +0000", "Re: x", refs[-1], refs)
    crit = _thread_criteria(_parse(raw))
    assert '"<own@x.com>"' in crit and '"<r29@x.com>"' in crit and '"<r0@x.com>"' in crit
