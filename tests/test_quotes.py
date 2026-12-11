from icloud_mail_mcp.quotes import strip_quoted


def test_no_quote():
    assert strip_quoted("Hello\nSee you") == ("Hello\nSee you", False)


def test_gt_lines_removed():
    text = "Sure, Friday works.\n\n> Can you sign by Friday?\n> Ann"
    assert strip_quoted(text) == ("Sure, Friday works.", True)


def test_english_attribution():
    text = "Done.\n\nOn Mon, 1 Dec 2026 at 10:00, Ann <ann@x.com> wrote:\n> Please sign.\n"
    assert strip_quoted(text) == ("Done.", True)


def test_attribution_wrapped_on_two_lines():
    text = "Ok\n\nOn Mon, 1 Dec 2026 at 10:00, Ann Long-Name\n<ann@x.com> wrote:\n\nold text"
    assert strip_quoted(text) == ("Ok", True)


def test_italian_attribution():
    text = "Va bene.\n\nIl giorno lun 1 dic 2026 alle 10:00 Ann <ann@x.com> ha scritto:\nTesto vecchio"
    assert strip_quoted(text) == ("Va bene.", True)


def test_italian_apple_mail_attribution():
    text = "Perfetto.\n\nIl giorno 1 dic 2026, alle ore 10:00, Ann <ann@x.com> ha scritto:\n\n> vecchio"
    assert strip_quoted(text) == ("Perfetto.", True)


def test_outlook_header_block():
    text = ("Approved.\n\n________________________________\nFrom: Ann <ann@x.com>\n"
            "Sent: Monday, December 1, 2026 10:00\nTo: Bob\nSubject: Budget\n\nOld message")
    assert strip_quoted(text) == ("Approved.", True)


def test_outlook_block_without_separator():
    text = "Approved.\n\nFrom: Ann <ann@x.com>\nSent: Monday, December 1, 2026 10:00\nTo: Bob\n\nOld"
    assert strip_quoted(text) == ("Approved.", True)


def test_italian_outlook_block():
    text = "Ok.\n\nDa: Ann <ann@x.com>\nInviato: lunedì 1 dicembre 2026 10:00\nA: Bob\nOggetto: Budget\n\nVecchio"
    assert strip_quoted(text) == ("Ok.", True)


def test_original_message_marker():
    text = "FYI\n\n-----Original Message-----\nFrom: Ann\nold"
    assert strip_quoted(text) == ("FYI", True)


def test_forwarded_message_kept():
    # A forward carries content the sender wants read: never strip it.
    text = "See below\n\n---------- Forwarded message ---------\nFrom: Ann <ann@x.com>\nDate: Mon\n\nThe invoice is 300 EUR."
    assert strip_quoted(text) == (text, False)


def test_inline_reply_kept():
    # Answers between quoted lines need the questions to make sense: keep everything.
    text = "> Price?\n100 EUR\n> Date?\nFriday"
    assert strip_quoted(text) == (text, False)


def test_inline_reply_with_attribution_cuts_only_history():
    text = "> Price?\n100 EUR\n\nOn Mon, Ann wrote:\n> Price?\n> Date?"
    assert strip_quoted(text) == ("> Price?\n100 EUR", True)


def test_from_line_in_normal_text_kept():
    text = "From: my side, all good.\nSent: the files yesterday."
    assert strip_quoted(text) == (text, False)


def test_only_quote_keeps_original():
    # Never return an empty body: if everything looks quoted, keep it all.
    text = "> just a quote"
    assert strip_quoted(text) == (text, False)


def test_forward_with_gt_lines_kept():
    text = "FYI\n---------- Forwarded message ---------\nFrom: Ann\n\n> Pay 300 EUR to IBAN X"
    assert strip_quoted(text) == (text, False)
