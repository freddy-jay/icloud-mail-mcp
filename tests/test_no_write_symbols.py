"""Static checks on the source: no write paths, IMAP only in the guard module."""

import re
from pathlib import Path

SRC = Path(__file__).parent.parent / "src" / "icloud_mail_mcp"
FILES = {p.name: p.read_text() for p in SRC.glob("*.py")}


def test_source_found():
    assert "readonly_imap.py" in FILES


def test_no_write_calls():
    calls = r"imap\.(store|copy|move|expunge|append|delete|create|rename|subscribe|setacl|authenticate)\("
    names = r"[\"'](SELECT|STORE|COPY|MOVE|EXPUNGE|APPEND|DELETE|CREATE|RENAME|SUBSCRIBE)[\"']"
    pattern = re.compile(rf"smtplib|{calls}|{names}", re.I)
    hits = [(name, m.group(0)) for name, text in FILES.items() for m in pattern.finditer(text)]
    assert hits == []


def test_every_select_is_readonly():
    for name, text in FILES.items():
        for line in text.splitlines():
            if ".select(" in line:
                assert "readonly=True" in line, f"{name}: {line.strip()}"


def test_imaplib_and_ssl_only_in_guard():
    pattern = re.compile(r"^\s*(import|from)\s+(imaplib|ssl)\b", re.M)
    users = sorted(name for name, text in FILES.items() if pattern.search(text))
    assert users == ["readonly_imap.py"]
