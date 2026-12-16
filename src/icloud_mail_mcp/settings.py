"""User settings. Read only; settings can only narrow what the tool may read."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "icloud-mail-mcp" / "config.toml"
SETUP_HINT = "Run: uv run icloud-mail-mcp setup"

STARTER_CONFIG = """\
account = "{account}"

[folders]
# Empty allow list means all folders. Deny wins over allow.
allow = []
deny  = ["Junk", "Deleted Messages"]

[limits]
max_results    = 25      # 1..200
max_body_chars = 20000   # 1..200000, also caps attachment text

[attachments]
# false removes the get_attachment tool: Claude then sees attachment names and sizes only.
enabled = true
"""

_RANGES = {"max_results": (1, 200, 25), "max_body_chars": (1, 200_000, 20_000)}


class SettingsError(Exception):
    pass


def _norm(name: str) -> str:
    # IMAP treats INBOX case-insensitively; every other name is exact.
    return "INBOX" if name.upper() == "INBOX" else name


@dataclass(frozen=True)
class FolderPolicy:
    allow: frozenset[str]
    deny: frozenset[str]

    def allows(self, name: str) -> bool:
        n = _norm(name)
        if n in {_norm(d) for d in self.deny}:
            return False
        return not self.allow or n in {_norm(a) for a in self.allow}


@dataclass(frozen=True)
class Limits:
    max_results: int
    max_body_chars: int


@dataclass(frozen=True)
class Settings:
    account: str
    folders: FolderPolicy
    limits: Limits
    attachments: bool = True


def _table(data: dict, key: str, allowed: set[str]) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise SettingsError(f"[{key}] must be a table")
    unknown = set(value) - allowed
    if unknown:
        raise SettingsError(f"Unknown key(s) in [{key}]: {sorted(unknown)}")
    return value


def _names(table: dict, key: str) -> frozenset[str]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SettingsError(f"folders.{key} must be a list of strings")
    return frozenset(value)


def _limit(table: dict, key: str) -> int:
    low, high, default = _RANGES[key]
    value = table.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise SettingsError(f"limits.{key} must be an integer from {low} to {high}")
    return value


ACCOUNT_ENV = "ICLOUD_MAIL_ACCOUNT"


def load_settings(path: Path | None = None) -> Settings:
    """Read the config file. Without one, ICLOUD_MAIL_ACCOUNT gives the account and the
    starter defaults apply (for Linux and containers). A config file always wins."""
    path = path or DEFAULT_CONFIG_PATH
    try:
        data = tomllib.loads(path.read_text())
    except FileNotFoundError:
        if not os.environ.get(ACCOUNT_ENV):
            raise SettingsError(f"No config file at {path}. {SETUP_HINT} (on Linux, set {ACCOUNT_ENV} instead)") from None
        data = tomllib.loads(STARTER_CONFIG.format(account="placeholder"))
        data["account"] = os.environ[ACCOUNT_ENV]  # set after parsing: never read as TOML
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise SettingsError(f"Invalid config file {path}: {e}") from None
    except OSError as e:
        raise SettingsError(f"Cannot read config file {path}: {e.strerror}") from None

    unknown = set(data) - {"account", "folders", "limits", "attachments"}
    if unknown:
        raise SettingsError(f"Unknown key(s): {sorted(unknown)}")
    account = data.get("account")
    if not isinstance(account, str) or not account.strip():
        raise SettingsError(f"Config needs account = \"you@icloud.com\". {SETUP_HINT}")
    if any(c.isspace() or c in '"\\' or not c.isprintable() for c in account.strip()):
        raise SettingsError("account must be a plain email address")

    folders = _table(data, "folders", {"allow", "deny"})
    limits = _table(data, "limits", set(_RANGES))
    attachments = _table(data, "attachments", {"enabled"}).get("enabled", True)
    if not isinstance(attachments, bool):
        raise SettingsError("attachments.enabled must be true or false")
    return Settings(
        account=account.strip(),
        folders=FolderPolicy(_names(folders, "allow"), _names(folders, "deny")),
        limits=Limits(_limit(limits, "max_results"), _limit(limits, "max_body_chars")),
        attachments=attachments,
    )
