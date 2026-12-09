# Security

## Reporting a vulnerability

Please report security issues privately through GitHub:
**Security > Report a vulnerability** on this repository. Do not open a public issue.

Most important to us: any way to change mail (write, flag, mark as read, move, delete, send),
any way to reach a host other than `imap.mail.me.com`, and any leak of the password or of mail
content to disk or logs.

## Security model

- Read-only by construction: no write code exists, and two guard layers block write IMAP
  commands and fetch items that would mark mail as read. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- Network: `imap.mail.me.com:993` only, enforced at runtime for all Python socket calls by an audit hook. See [PRIVACY.md](PRIVACY.md).
- TLS 1.2+ with certificate and hostname checks against the system trust store.
- The app-specific password lives in the macOS Keychain and is never logged or sent to Claude.
- Message bodies and attachment text are wrapped as untrusted content before they reach Claude.

## Out of scope

- Prompt injection that misleads Claude about mail content. This is mitigated, not solved; see [PRIVACY.md](PRIVACY.md).
- A compromised Mac or Claude desktop app, or malicious native code inside the process.
