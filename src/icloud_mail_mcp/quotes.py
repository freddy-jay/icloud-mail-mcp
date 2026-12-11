"""Remove quoted earlier messages from a reply, so Claude reads each message's new text once.

Heuristic and conservative: forwarded content is never removed, and a body that would
become empty is returned unchanged.
"""

import re

# Reply attributions ("On ... wrote:"), possibly wrapped over two lines.
_ATTRIBUTION = re.compile(
    r"^(On .+ wrote:"                      # English
    r"|Il giorno .+ ha scritto:"            # Italian
    r"|Le .+ a [ée]crit\s?:"                # French
    r"|Am .+ schrieb .+:"                   # German
    r"|El .+ escribi[óo]:)\s*$",            # Spanish
    re.IGNORECASE,
)
_ORIGINAL = re.compile(r"^-{2,}\s*(Original Message|Messaggio originale|Message d'origine)\s*-{2,}\s*$", re.I)
_FORWARD = re.compile(r"^(-{2,}\s*Forwarded message|Begin forwarded message:|Inizio messaggio inoltrato:"
                      r"|-{2,}\s*Messaggio inoltrato)", re.I)
_SEPARATOR = re.compile(r"^\s*[_\-=]{8,}\s*$")
_HDR_FROM = re.compile(r"^(From|Da|De|Von):\s", re.I)
_HDR_DATE = re.compile(r"^(Sent|Date|Inviato|Data|Envoy[ée]|Gesendet):\s", re.I)
_HDR_TO = re.compile(r"^(To|A|À|An|Subject|Oggetto|Objet|Betreff):\s", re.I)


def _outlook_block(lines: list[str], i: int) -> bool:
    """From: ... followed by a date line and a To/Subject line within the next lines."""
    if not _HDR_FROM.match(lines[i]):
        return False
    window = lines[i + 1:i + 6]
    return any(_HDR_DATE.match(x) for x in window) and any(_HDR_TO.match(x) for x in window)


def _cut_index(lines: list[str]) -> int | None:
    """Line where quoted history starts, None if none, -1 if the text holds a forward (keep all)."""
    for i, line in enumerate(lines):
        stripped = line.strip()
        if _FORWARD.match(stripped):
            return -1  # forwarded content is meant to be read
        joined = stripped + (" " + lines[i + 1].strip() if i + 1 < len(lines) else "")
        if _ATTRIBUTION.match(stripped) or (
            stripped.lower().startswith(("on ", "il giorno ")) and _ATTRIBUTION.match(joined)
        ):
            return i
        if _ORIGINAL.match(stripped) or _outlook_block(lines, i):
            # Drop a separator line right above the block as well.
            return i - 1 if i > 0 and _SEPARATOR.match(lines[i - 1]) else i
    return None


def strip_quoted(text: str) -> tuple[str, bool]:
    """Return (text without quoted history, whether anything was removed)."""
    lines = text.splitlines()
    cut = _cut_index(lines)
    if cut == -1:
        return text, False
    if cut is not None:
        lines = lines[:cut]
    quoted = [line.lstrip().startswith(">") for line in lines]
    last_text = max((i for i, line in enumerate(lines) if line.strip() and not quoted[i]), default=-1)
    if not any(quoted[:last_text]):
        # Quotes only after the new text: history, drop it. Quotes between new text are an
        # inline reply: the answers need the questions, keep them.
        lines = [line for i, line in enumerate(lines) if not quoted[i]]
    result = "\n".join(lines).strip()
    if not result:
        return text, False
    if result == text.strip():
        return text, False
    return result, True
