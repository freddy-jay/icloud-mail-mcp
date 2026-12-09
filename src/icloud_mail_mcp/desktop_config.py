"""Register this server in the Claude desktop config, with paths detected on this Mac."""

import json
import os
import shutil
from pathlib import Path

CLAUDE_CONFIG_PATH = Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
SERVER_NAME = "icloud-mail"
PROJECT_DIR = Path(__file__).resolve().parents[2]  # src/icloud_mail_mcp/ -> project root


def server_entry() -> dict | None:
    """The mcpServers entry for this checkout, or None if uv cannot be found."""
    uv = os.environ.get("UV") or shutil.which("uv")  # `uv run` sets UV to its own path
    if not uv:
        return None
    return {"command": uv, "args": ["--directory", str(PROJECT_DIR), "run", "--offline", "icloud-mail-mcp"]}


def register(config_path: Path, entry: dict) -> str:
    """Add or update our entry and keep everything else.

    The first backup (<file>.bak) is never overwritten. The new file is written next to
    the old one and swapped in atomically, so a crash cannot leave a half-written config.
    Raises ValueError if the existing file is not a valid config; nothing is written then.
    """
    data = json.loads(config_path.read_text()) if config_path.exists() else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("mcpServers", {}), dict):
        raise ValueError("Claude desktop config has an unexpected format")
    servers = data["mcpServers"]
    if servers.get(SERVER_NAME) == entry:
        return "Claude desktop is already set up."
    backup = Path(str(config_path) + ".bak")
    if config_path.exists() and not backup.exists():
        shutil.copy2(config_path, backup)
    servers[SERVER_NAME] = entry
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(config_path) + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    try:
        os.replace(tmp, config_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return f"Server added to {config_path}. Restart Claude desktop."


def offer_registration() -> None:
    """Interactive step of `setup`: ask, then register. Prints the entry if it cannot write it."""
    entry = server_entry()
    if entry is None:
        print("uv not found on PATH: install uv, then run setup again.")
        return
    snippet = json.dumps({"mcpServers": {SERVER_NAME: entry}}, indent=2)
    try:
        answer = input(f"Add icloud-mail to Claude desktop ({CLAUDE_CONFIG_PATH})? [Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
        print()
    if answer not in ("", "y", "yes"):
        print(f"Skipped. To add it yourself, merge this into that file:\n{snippet}")
        return
    try:
        print(register(CLAUDE_CONFIG_PATH, entry))
    except (ValueError, OSError) as e:
        print(f"Could not update the Claude desktop config ({e}). Add this yourself:\n{snippet}")
