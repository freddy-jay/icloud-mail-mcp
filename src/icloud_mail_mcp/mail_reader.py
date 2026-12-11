"""List, search and read mail through a ReadOnlySession. Never touches imaplib."""

import email
import email.policy
import mimetypes
import re
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Callable

from .quotes import strip_quoted
from .readonly_imap import ReadOnlySession, quote
from .settings import Limits

HEADER_ITEM = "BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES)]"
FULL_ITEM = "BODY.PEEK[]"
# Fixed English names: strftime("%b") depends on the machine locale.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
SENT_FOLDER = "Sent Messages"  # iCloud's name for sent mail
_MSG_ID = re.compile(r"<[!-;=?-~]+>")  # printable ASCII without < > or space
_MAX_THREAD_IDS = 20  # keeps the thread SEARCH command short
_FORWARD_SUBJECT = re.compile(r"^\s*(fwd?|fw|i|wg|tr|rv)\s*:", re.I)
_REPLY_PREFIX = re.compile(r"^\s*((re|r|aw|sv)\s*:\s*)+", re.I)  # reply prefixes only: "Fwd:" carries meaning


class MessageNotFound(Exception):
    pass


class SearchError(Exception):
    pass


@dataclass(frozen=True)
class FolderInfo:
    name: str
    count: int


@dataclass(frozen=True)
class SearchFilters:
    from_: str | None = None
    to: str | None = None
    subject: str | None = None
    text: str | None = None
    since: date | None = None
    before: date | None = None
    unread_only: bool = False


@dataclass(frozen=True)
class MessageSummary:
    uid: int
    date: str
    from_: str
    to: str
    subject: str
    thread_id: str = ""  # Message-ID of the first message in the conversation
    thread_size: int = 1  # messages in this result list with the same thread_id


@dataclass(frozen=True)
class Attachment:
    index: int
    filename: str
    content_type: str
    size: int


@dataclass(frozen=True)
class AttachmentData:
    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True)
class Message:
    uid: int
    date: str
    from_: str
    to: str
    cc: str
    subject: str
    body: str
    truncated: bool
    attachments: list[Attachment]
    quoted_removed: bool = False  # quoted earlier messages were cut from body
    folder: str = ""


@dataclass(frozen=True)
class Thread:
    subject: str
    participants: list[str]
    messages: list[Message]  # oldest first
    truncated: bool  # older messages were left out to respect max_results


def _imap_date(d: date) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def build_criteria(f: SearchFilters) -> list[str]:
    criteria: list[str] = []
    for key, value in (("FROM", f.from_), ("TO", f.to), ("SUBJECT", f.subject), ("TEXT", f.text)):
        if value is None:
            continue
        if not value.isascii():
            raise SearchError(f"{key} search supports ASCII text only for now")
        criteria += [key, quote(value)]
    if f.since:
        criteria += ["SINCE", _imap_date(f.since)]
    if f.before:
        criteria += ["BEFORE", _imap_date(f.before)]
    if f.unread_only:
        criteria.append("UNSEEN")
    return criteria or ["ALL"]


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("br", "p", "div", "tr", "li"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    lines = (line.strip() for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def _header(msg, name: str) -> str:
    try:
        return str(msg[name] or "")
    except Exception:
        return ""


def _iso_date(msg) -> str:
    raw = _header(msg, "Date")
    try:
        return parsedate_to_datetime(raw).isoformat()
    except (TypeError, ValueError, IndexError):
        return raw


def _body(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        content = part.get_content()
        return html_to_text(content) if part.get_content_type() == "text/html" else content
    except Exception:
        payload = msg.get_payload(decode=True)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""


def _content_type(part) -> str:
    ctype = part.get_content_type()
    if ctype == "application/octet-stream" and part.get_filename():
        return mimetypes.guess_type(part.get_filename())[0] or ctype
    return ctype


def _attachment_parts(msg) -> list:
    try:
        return list(msg.iter_attachments())
    except Exception:
        return []


def _payload(part) -> bytes:
    return part.get_payload(decode=True) or b""


def _attachments(msg) -> list[Attachment]:
    return [
        Attachment(i, part.get_filename() or "(unnamed)", _content_type(part), len(_payload(part)))
        for i, part in enumerate(_attachment_parts(msg))
    ]


def _ids(msg, name: str) -> list[str]:
    return _MSG_ID.findall(_header(msg, name))


def _thread_id(msg) -> str:
    """Message-ID of the conversation's first message, as far as this message knows."""
    for ids in (_ids(msg, "References"), _ids(msg, "In-Reply-To"), _ids(msg, "Message-ID")):
        if ids:
            return ids[0]
    return ""


def _thread_criteria(msg) -> list[str]:
    """IMAP SEARCH for every message that is, or refers to, a message in this conversation."""
    refs = _ids(msg, "References")
    # Own id, parent and root first, so a long References list cannot push them out.
    known = list(dict.fromkeys(_ids(msg, "Message-ID") + _ids(msg, "In-Reply-To") + refs[:1] + refs[::-1]))
    known = known[:_MAX_THREAD_IDS]
    terms = []
    for mid in known:
        terms.append(["HEADER", "Message-ID", quote(mid)])
        terms.append(["HEADER", "In-Reply-To", quote(mid)])
    if known:
        terms.append(["HEADER", "References", quote(_thread_id(msg))])
    return ["OR"] * (len(terms) - 1) + [x for t in terms for x in t]


def _sort_key(m: "Message") -> datetime:
    try:
        d = datetime.fromisoformat(m.date)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _parse(raw: bytes):
    return email.message_from_bytes(raw, policy=email.policy.default)


class MailReader:
    def __init__(
        self,
        session_factory: Callable[[], AbstractContextManager[ReadOnlySession]],
        limits: Limits,
    ):
        self._session = session_factory
        self._limits = limits

    def list_folders(self) -> list[FolderInfo]:
        with self._session() as s:
            return [FolderInfo(name, s.message_count(name)) for name in s.list_folders()]

    def search(self, folder: str, filters: SearchFilters) -> list[MessageSummary]:
        criteria = build_criteria(filters)
        with self._session() as s:
            s.examine(folder)
            uids = sorted(s.uid_search(criteria), reverse=True)[: self._limits.max_results]
            if not uids:
                return []
            headers = s.uid_fetch(uids, HEADER_ITEM)
        summaries = []
        for uid in uids:
            if uid not in headers:
                continue
            msg = _parse(headers[uid])
            summaries.append(MessageSummary(
                uid, _iso_date(msg), _header(msg, "From"), _header(msg, "To"), _header(msg, "Subject"),
                _thread_id(msg),
            ))
        sizes: dict[str, int] = {}
        for m in summaries:
            sizes[m.thread_id] = sizes.get(m.thread_id, 0) + 1
        return [
            MessageSummary(m.uid, m.date, m.from_, m.to, m.subject, m.thread_id, sizes[m.thread_id] if m.thread_id else 1)
            for m in summaries
        ]

    def _fetch(self, folder: str, uid: int):
        with self._session() as s:
            s.examine(folder)
            raw = s.uid_fetch([uid], FULL_ITEM).get(uid)
        if raw is None:
            raise MessageNotFound(f"No message with uid {uid} in {folder}")
        return _parse(raw)

    def get_attachment(self, folder: str, uid: int, index: int) -> AttachmentData:
        parts = _attachment_parts(self._fetch(folder, uid))
        if not 0 <= index < len(parts):
            raise MessageNotFound(f"Message {uid} has no attachment number {index}")
        part = parts[index]
        return AttachmentData(part.get_filename() or "(unnamed)", _content_type(part), _payload(part))

    def get_message(self, folder: str, uid: int, keep_quoted: bool = False) -> Message:
        return self._message(self._fetch(folder, uid), folder, uid, keep_quoted)

    def _message(self, msg, folder: str, uid: int, keep_quoted: bool = False) -> Message:
        body, removed = _body(msg), False
        # Only replies carry quoted history. A forward (or a new mail) is all content: never cut it.
        is_reply = bool(_ids(msg, "In-Reply-To")) and not _FORWARD_SUBJECT.match(_header(msg, "Subject"))
        if not keep_quoted:
            body = body.strip()
            if is_reply:
                body, removed = strip_quoted(body)
        cap = self._limits.max_body_chars
        return Message(
            uid=uid,
            date=_iso_date(msg),
            from_=_header(msg, "From"),
            to=_header(msg, "To"),
            cc=_header(msg, "Cc"),
            subject=_header(msg, "Subject"),
            body=body[:cap],
            truncated=len(body) > cap,
            attachments=_attachments(msg),
            quoted_removed=removed,
            folder=folder,
        )

    def get_thread(self, folder: str, uid: int) -> Thread:
        """The conversation this message belongs to, from its folder and the Sent folder, oldest first."""
        cap = self._limits.max_results
        found: dict[tuple[str, int], object] = {}
        with self._session() as s:
            s.examine(folder)
            raw = s.uid_fetch([uid], FULL_ITEM).get(uid)
            if raw is None:
                raise MessageNotFound(f"No message with uid {uid} in {folder}")
            start = _parse(raw)
            found[(folder, uid)] = start
            criteria = _thread_criteria(start)
            if criteria:
                folders = [folder]
                if folder != SENT_FOLDER and SENT_FOLDER in s.list_folders():
                    folders.append(SENT_FOLDER)
                for name in folders:
                    s.examine(name)
                    uids = sorted(u for u in s.uid_search(criteria) if (name, u) not in found)[-cap:]
                    if uids:
                        for u, data in s.uid_fetch(uids, FULL_ITEM).items():
                            found[(name, u)] = _parse(data)
        unique: dict[str, tuple] = {}
        for (name, u), msg in found.items():  # the same mail can sit in two folders: keep the first
            key = (_ids(msg, "Message-ID") or [f"{name}/{u}"])[0]
            unique.setdefault(key, (name, u, msg))
        messages = sorted(
            (self._message(msg, name, u) for name, u, msg in unique.values()),
            key=_sort_key,
        )
        truncated = len(messages) > cap
        messages = messages[-cap:]
        participants = list(dict.fromkeys(m.from_ for m in messages if m.from_))
        subject = _REPLY_PREFIX.sub("", messages[0].subject) if messages else ""
        return Thread(subject, participants, messages, truncated)
