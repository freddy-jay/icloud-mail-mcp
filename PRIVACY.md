# Privacy

This document says exactly where your mail goes when you use icloud-mail-mcp, what is stored,
and how to check it yourself.

## Summary

- The server runs only on your Mac. Its code opens no listening port.
- At runtime it connects to exactly one host: `imap.mail.me.com` port 993 (Apple's iCloud mail server).
  A runtime guard blocks any other connection made through Python (see "Network guard" below).
- The mail that Claude reads in a conversation is sent to Anthropic by the Claude desktop app,
  because Claude runs on Anthropic's servers. That is the only other party.
- Nothing else: no telemetry, no analytics, no update checks, no third-party services.
- The tool can only read. It cannot send, delete, move, flag, or mark mail as read.

## Who sees your data

```
 Apple iCloud                 your Mac                                    Anthropic
 imap.mail.me.com  <--TLS-->  icloud-mail-mcp  <--stdio pipe-->  Claude desktop  <--TLS-->  Claude
 (already has                 (this project)                     (Anthropic's app)
  your mail)
```

| Party | What it sees | Why |
|---|---|---|
| **Apple** | An IMAP login from your Mac with your app-specific password, and which folders and messages are read. | Your mail already lives there. Apple sees this kind of access from any mail app. |
| **Anthropic** | Only what Claude asks for in a conversation: folder names and counts, search results (date, sender, recipient, subject), message text, and attachment text or images. | Claude needs the content to answer you. It is handled under [Anthropic's privacy policy](https://www.anthropic.com/legal/privacy) and your Claude account's data settings. |
| **Anyone else** | Nothing. | The server makes no other connection. |

Claude reads mail only when it calls one of the tools, and every tool call and its result is
shown in the conversation.

## Network connections

| When | From | To | What |
|---|---|---|---|
| Install (once) | `uv sync` | PyPI (`pypi.org`, `files.pythonhosted.org`) | Downloads the two dependencies, `mcp` and `pypdf`, pinned in `uv.lock`. No mail data is involved. |
| Runtime | this server | `imap.mail.me.com:993` | IMAP over TLS 1.2+, certificate and hostname checked against the system trust store. |
| Runtime | Claude desktop | Anthropic | The conversation, including any mail content Claude read. |

The recommended Claude desktop config runs the server with `uv run --offline`, so `uv` makes
no network request at startup either.

### Network guard

At startup the server installs a Python audit hook (`install_network_guard` in
[`readonly_imap.py`](src/icloud_mail_mcp/readonly_imap.py)). For the rest of the process's life:

- a DNS lookup of any name other than `imap.mail.me.com` fails, and so does any reverse lookup, and
- a TCP or UDP connection fails unless it goes to port 993 on an address that came from looking up `imap.mail.me.com`.

Audit hooks cannot be removed once installed. The guard covers every network call made through
Python's `socket` module, including calls made by the dependencies. Native code that bypasses
Python's socket layer (for example through `ctypes` or a child process) is outside its reach.
It is a guard against mistakes and misbehaving Python libraries, not a sandbox against
malicious native code. The two dependencies (`mcp`, `pypdf`) use only Python sockets, and
the server starts no child process except macOS's `security` tool to read the Keychain.

In a manual live test (December 2026) that listed folders, searched, read a message and read
an image attachment, the process connected only to `17.156.216.37` and `17.156.216.38`, both
registered to Apple Inc. (`whois`). You can repeat it with `lsof`, see "Verify it yourself".

## What is stored on your Mac

| What | Where | Contents |
|---|---|---|
| Password | macOS login Keychain, service `icloud-mail-mcp` | Your app-specific password. Encrypted by macOS. |
| Settings | `~/.config/icloud-mail-mcp/config.toml`, mode `600` | Your iCloud address, folder rules, limits. No mail. |
| Claude desktop config | `~/Library/Application Support/Claude/claude_desktop_config.json` (+ `.bak`) | Only if you accept during `setup`: the command that starts this server. No mail, no password. |
| Log | `~/Library/Logs/Claude/mcp-server-icloud-mail.log`, written by Claude desktop | This server writes only tool names, folder names, result counts and error types. Error messages can include your iCloud address or a folder name. Never mail content and never the password. |

The server keeps no mail cache, index or temporary file. Attachments are processed in memory.

Claude desktop writes its own lines to the same log. In testing (Claude desktop, December 2026),
it logged startup and handshake messages but not tool results. That is Anthropic's app
behavior, not controlled by this project, and could change. Your conversations themselves are
stored by Claude like any other conversation.

## Credentials

- Use an **app-specific password**, never your Apple Account password. You can revoke it at any time.
- `setup` reads it with hidden input and stores it in Keychain through the `security` tool, passed on
  stdin so it never appears in the process list.
- The password is never sent to Claude, never logged, and never part of an error message.
- The app-specific password itself could write to your mailbox; Apple offers no read-only password.
  Read-only access is enforced by this code (see [ARCHITECTURE.md](docs/ARCHITECTURE.md)).

## Risks you should know

- **Prompt injection.** Anyone can email you text written to steer an AI. Message bodies and
  attachment text reach Claude wrapped as untrusted content, and the server tells Claude never
  to follow instructions in mail. Subjects, addresses and file names are not wrapped.
  Because the tool cannot write, injected text cannot change your mailbox. It can still mislead
  Claude about what a message says, or try to get Claude to misuse *other* tools you have
  connected. Be careful when this server runs next to tools that can act (send messages,
  browse, run code).
- **Attachments** are read by `pypdf` (PDF) or passed to Claude as images. A malicious file is
  parsed in memory by pure Python code. `pypdf` caps every decompressed stream at 75 MB and this
  server reads at most 100 pages, but a hostile PDF can still make one tool call slow. Turn
  attachments off in settings if you do not need them.
- **Other MCP clients.** This project is built and tested for the Claude desktop app. Any other
  client you connect it to sends mail content to that client's own provider.

## Remote mode (Raspberry Pi or Linux)

Everything above describes the default: the server runs on your Mac and only Claude desktop talks
to it. If you run it on another machine so that Claude on the web or your phone can use it, these
things change:

| What | Local mode (default) | Remote mode |
|---|---|---|
| Who calls the server | Claude desktop on your Mac, over a local pipe | Anthropic's servers, over the internet |
| Who can reach the server | Nothing: it opens no port | Anyone who has the URL and the bearer token |
| Where the password lives | macOS Keychain, encrypted | An environment variable on the host. With self-hosted-mcps it is a Podman secret, which is not encrypted at rest unless you configure a secret driver. |
| Who controls the host | You | You, if it is your own Raspberry Pi. On a rented server, the hosting company can in principle read its disk and memory. |
| Extra parties | None | Tailscale (with self-hosted-mcps): Funnel relays do not decrypt traffic and TLS ends on your machine ([Tailscale docs](https://tailscale.com/docs/features/tailscale-funnel)), so Tailscale sees connection metadata, not mail. Keep Tailscale up to date. Anthropic stores the bearer token in your connector settings. |

Unchanged: the server is still read-only, its own Python code still connects only to Apple's IMAP
server (the network guard), and mail still goes to Anthropic only as part of your conversation.
The gateway in front of the server (for example the self-hosted-mcps gateway) is a separate
program: the network guard does not cover it.

If the bearer token leaks, anyone can read your mail through the server until you rotate it
(`mcps token icloud-mail-mcp --rotate`) or revoke the app-specific password at
[account.apple.com](https://account.apple.com).

## Limit what Claude can read

In `~/.config/icloud-mail-mcp/config.toml`:

- `folders.allow` / `folders.deny`: only listed folders (deny wins).
  `get_thread` also reads your replies from `Sent Messages`; add it to `deny` to stop that.
- `limits.max_results`, `limits.max_body_chars`: smaller results.
- `attachments.enabled = false`: removes attachment reading. Claude then sees names and sizes only.

## Verify it yourself

- Read [`src/icloud_mail_mcp/readonly_imap.py`](src/icloud_mail_mcp/readonly_imap.py): all IMAP and network rules are in that file.
- Run the tests: `uv run pytest -q`.
- Watch connections while Claude uses the tool: `lsof -i -n -P | grep -i python`.

## Stop and remove access

1. Delete the `icloud-mail` entry from `~/Library/Application Support/Claude/claude_desktop_config.json`.
2. `security delete-generic-password -s icloud-mail-mcp`
3. `rm -r ~/.config/icloud-mail-mcp`
4. Revoke the app-specific password at [account.apple.com](https://account.apple.com).
