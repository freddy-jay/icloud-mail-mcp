"""List, search and read mail through a ReadOnlySession. Never touches imaplib."""

import email
import email.policy
import mimetypes
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Callable

from .readonly_imap import ReadOnlySession, quote
from .settings import Limits

HEADER_ITEM = "BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT)]"
FULL_ITEM = "BODY.PEEK[]"
# Fixed English names: strftime("%b") depends on the machine locale.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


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
            ))
        return summaries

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

    def get_message(self, folder: str, uid: int) -> Message:
        msg = self._fetch(folder, uid)
        body = _body(msg)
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
        )
