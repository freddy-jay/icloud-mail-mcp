import pytest

from icloud_mail_mcp.attachments import (
    MAX_IMAGE_BYTES,
    ImageData,
    TextData,
    UnsupportedAttachment,
    render,
)
from icloud_mail_mcp.mail_reader import AttachmentData

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20


def make_pdf(pages: list[str], encrypt: bool = False) -> bytes:
    """Smallest valid PDF with one text line per page (built by hand, no writer library)."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_ref = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_ref} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = b"%PDF-1.4\n"
    offsets = []
    for n, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    trailer = f"/Size {len(objects) + 1} /Root 1 0 R"
    if encrypt:
        trailer += " /Encrypt << /Filter /Standard /V 1 /R 2 /O <00> /U <00> /P -4 >>"
    out += f"trailer\n<< {trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def att(content_type, data, filename="file"):
    return AttachmentData(filename, content_type, data)


# Text

def test_plain_text():
    assert render(att("text/plain", "ciao è".encode()), 100) == TextData("ciao è", False)


def test_text_capped():
    assert render(att("text/csv", b"a" * 50), 10) == TextData("a" * 10, True)


def test_html_converted():
    r = render(att("text/html", b"<p>Hi</p><script>evil()</script>"), 100)
    assert r.text == "Hi"


@pytest.mark.parametrize("ctype", ["text/calendar", "application/json", "application/xml", "text/markdown"])
def test_text_like_types(ctype):
    assert render(att(ctype, b"data"), 100).text == "data"


def test_bad_utf8_replaced():
    assert render(att("text/plain", b"ok \xff"), 100).text == "ok �"


# PDF

def test_pdf_text_extracted():
    r = render(att("application/pdf", make_pdf(["Hello PDF", "Page two"])), 1000)
    assert "Hello PDF" in r.text and "Page two" in r.text
    assert r.truncated is False


def test_pdf_capped():
    r = render(att("application/pdf", make_pdf(["Hello PDF"])), 5)
    assert r.text == "Hello"
    assert r.truncated is True


def test_pdf_broken():
    with pytest.raises(UnsupportedAttachment, match="could not be read"):
        render(att("application/pdf", b"%PDF-1.4 garbage"), 100)


def test_pdf_encrypted():
    with pytest.raises(UnsupportedAttachment, match="encrypted"):
        render(att("application/pdf", make_pdf(["x"], encrypt=True)), 100)


# Images

@pytest.mark.parametrize("ctype,fmt", [("image/png", "png"), ("image/jpeg", "jpeg"),
                                       ("image/gif", "gif"), ("image/webp", "webp")])
def test_image(ctype, fmt):
    assert render(att(ctype, PNG), 100) == ImageData(PNG, fmt)


def test_image_too_large():
    with pytest.raises(UnsupportedAttachment, match="5 MB"):
        render(att("image/png", b"x" * (MAX_IMAGE_BYTES + 1)), 100)


# Other

@pytest.mark.parametrize("ctype", ["application/zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                   "image/svg+xml", "application/octet-stream", "audio/mpeg"])
def test_unsupported(ctype):
    with pytest.raises(UnsupportedAttachment, match="not supported"):
        render(att(ctype, b"x"), 100)
