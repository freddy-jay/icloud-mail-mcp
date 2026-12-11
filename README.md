# icloud-mail-mcp

Let the Claude desktop app **read** your iCloud mail on macOS. Read only: it cannot send, delete,
move, flag or mark mail as read.

> Not affiliated with Apple or Anthropic.

## How your mail is read

```mermaid
flowchart LR
    A["Apple iCloud<br/>imap.mail.me.com"] -- "IMAP over TLS<br/>read-only" --> B["icloud-mail-mcp<br/>on your Mac"]
    B -- "local pipe" --> C["Claude desktop"]
    C -- "TLS" --> D["Anthropic<br/>(Claude)"]
```

- The server runs on your Mac and talks only to Apple's mail server. Any other connection is blocked.
- Claude asks for mail through 5 tools: `list_folders`, `search_messages`, `get_message`, `get_thread`, `get_attachment`
  (text, PDF text, images).
- What Claude reads goes to Anthropic as part of your conversation. Nothing else leaves your Mac.
- Your app-specific password stays in the macOS Keychain. No mail is stored on disk.

Details: [PRIVACY.md](PRIVACY.md) (what goes where) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (how read-only is enforced).

## Install

Needs macOS, [Claude desktop](https://claude.ai/download) and [uv](https://docs.astral.sh/uv/) (`brew install uv`).

1. Download:

   ```bash
   git clone https://github.com/freddy-jay/icloud-mail-mcp.git
   cd icloud-mail-mcp
   uv sync
   ```

2. Create an app-specific password at [account.apple.com](https://account.apple.com)
   (Sign-In and Security > App-Specific Passwords).

3. Run setup. It asks for your iCloud address and the app-specific password (hidden),
   saves the password in the Keychain, and offers to add the server to Claude desktop
   (it finds the paths itself and backs up the Claude config first):

   ```bash
   uv run icloud-mail-mcp setup
   ```

4. Restart Claude desktop and ask: *"List my mail folders."*

## Settings

`~/.config/icloud-mail-mcp/config.toml` (restart Claude desktop after a change). Settings can only
narrow access.

```toml
[folders]
deny = ["Junk", "Deleted Messages"]   # or allow = ["INBOX"]

[limits]
max_results    = 25
max_body_chars = 20000

[attachments]
enabled = true
```

## Remove

Delete the `icloud-mail` entry from `~/Library/Application Support/Claude/claude_desktop_config.json`, then:

```bash
security delete-generic-password -s icloud-mail-mcp
rm -r ~/.config/icloud-mail-mcp
```

Revoke the app-specific password at [account.apple.com](https://account.apple.com).

## Development

```bash
uv run pytest -q
```

[MIT License](LICENSE)
