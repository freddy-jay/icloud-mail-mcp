# Architecture

## Goal

Let the Claude desktop app read a user's iCloud mail, and make it impossible for the tool to
change that mail. The read-only guarantee comes first; everything else is secondary.

## Modules

All code is in `src/icloud_mail_mcp/`.

| Module | Job |
|---|---|
| `readonly_imap.py` | **The trust boundary.** The only module that imports `imaplib`, `ssl` or `socket`. TLS connection, login, the read-only guard, folder policy, network guard. |
| `mail_reader.py` | Turns typed search filters into IMAP `SEARCH` criteria, parses MIME into plain text, lists and extracts attachments. Never touches `imaplib`. |
| `attachments.py` | Turns an attachment into text (text files, PDF via `pypdf`) or an image. Refuses everything else. |
| `settings.py` | Loads the user's TOML config. Settings can only narrow access. Any unknown key or bad value stops startup. |
| `credentials.py` | Keychain read/write through the macOS `security` tool. `setup` command. |
| `desktop_config.py` | Used only by `setup`: finds `uv` and the project folder on this Mac and adds the server to Claude desktop's config (with a backup). |
| `server.py` | MCP tools over stdio (`mcp` SDK). Wires the modules, wraps mail content as untrusted, turns every error into a short message. |

## Read-only guard

Two independent layers, both in `readonly_imap.py`:

1. **`ReadOnlySession`** exposes only `list_folders`, `message_count`, `examine`, `uid_search` and
   `uid_fetch`, and validates every argument: folder policy, UID lists of positive integers, fetch
   items limited to `BODY.PEEK[...]`.
2. **`_GuardedIMAP._command`** overrides `imaplib`'s single send path. It allows only
   `LOGIN CAPABILITY LIST STATUS EXAMINE NOOP LOGOUT`, `UID SEARCH`, and `UID FETCH` with a
   UID list and a `BODY.PEEK` item. It rejects CR, LF and NUL in any argument and refuses literals.
   This layer catches a write even if future code bypasses layer 1 and calls `imaplib` directly.

Why each rule matters:

- `SELECT` opens a folder read-write; `EXAMINE` opens it read-only. Only `EXAMINE` is allowed.
- `BODY[]` and `RFC822` set the `\Seen` flag; `BODY.PEEK[]` does not. Only `PEEK` is allowed.
- CR/LF in an argument could end the command and start a new one (`STORE`, `EXPUNGE`).

A static test (`tests/test_no_write_symbols.py`) also fails the build if write calls appear in the source.

## Network guard

`install_network_guard()` runs first in `main()`. A Python audit hook blocks DNS lookups of any
name but `imap.mail.me.com`, all reverse lookups, and TCP/UDP connections except to port 993 on an
address resolved from it. It cannot be removed and covers every call through Python's `socket`
module, including dependencies. Native code that skips Python's socket layer is out of its reach. See [PRIVACY.md](../PRIVACY.md).

## Data flow of one tool call

1. Claude desktop sends a tool call over stdio.
2. `server` reads the password from Keychain and opens a `ReadOnlySession`
   (TLS to `imap.mail.me.com:993`, certificate checked, `LOGIN`).
3. `mail_reader` runs `EXAMINE`, `UID SEARCH`, `UID FETCH ... BODY.PEEK[...]`.
4. The session logs out. No connection stays open between calls and nothing is cached.
5. `server` returns JSON (or an image) over stdio. Message bodies and attachment text are wrapped
   in `<untrusted-email-content>`, and the text cannot close the wrapper early.

## Tools

| Tool | Returns |
|---|---|
| `list_folders` | Folder names (Unicode, decoded from IMAP modified UTF-7) and message counts. |
| `search_messages` | Newest first (highest UID): uid, date, from, to, subject, thread_id, thread_size (results in this list from the same conversation). Filters: sender, recipient, subject, text, since, before, unread_only. |
| `get_message` | Headers, plain-text body (HTML converted), attachments as index, name, type, size. Quoted earlier messages are cut unless `keep_quoted` is true. |
| `get_thread` | The conversation a message belongs to, oldest first, from its folder and `Sent Messages` (skipped if your settings deny it). Found with `UID SEARCH HEADER` on Message-ID, In-Reply-To and References (iCloud has no server-side THREAD). Each body holds only that message's new text. Capped at `max_results` messages, newest kept. |
| `get_attachment` | Text for text files and PDFs, an image for PNG/JPEG/GIF/WebP up to 5 MB. Removed when `attachments.enabled = false`. |

All tools are marked `readOnlyHint=true`, `destructiveHint=false`.

## Decisions

- **IMAP, not Mail.app's local files.** Reading `~/Library/Mail` would need Full Disk Access for Claude desktop, a far broader grant, and its file format is undocumented and changes between macOS versions.
- **One session per tool call.** Simpler and nothing stays open; costs a TLS handshake per call.
- **No write code at all.** No setting can enable writes, because the code to do them does not exist.
- **Fail closed.** A typo in settings stops the server instead of silently widening access.
- **"Newest" means highest UID** (arrival order in the folder), not the `Date` header, which senders control.

## Known limits

- Search text must be ASCII (`imaplib` sends ASCII only). Dates, flags and folders are not affected.
- Quote removal is a heuristic (`quotes.py`): it cuts "On ... wrote:" blocks (English, Italian, French, German, Spanish), Outlook header blocks and trailing `>` lines. It runs only on replies (In-Reply-To set, subject not a forward). It never cuts forwarded content or inline replies, and never returns an empty body. A `>` line the sender typed at the end of a reply is cut. `quoted_removed` tells Claude when text was cut.
- Threads match only messages that carry the conversation's Message-IDs in their headers. A reply from a client that drops `References` and `In-Reply-To` is not found.
- `get_message` and `get_attachment` download the whole message. iCloud Mail limits message size to 20 MB, which bounds this.
- Office files (`docx`, `xlsx`), archives and SVG attachments are not read.
- PDF reading has no time limit. `pypdf` caps decompressed streams at 75 MB and at most 100 pages are read.
