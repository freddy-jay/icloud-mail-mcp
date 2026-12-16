import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))

import pytest


@pytest.fixture(autouse=True)
def _no_real_claude_config(tmp_path, monkeypatch):
    """No test may touch the real Claude desktop config."""
    from icloud_mail_mcp import desktop_config
    monkeypatch.setattr(desktop_config, "CLAUDE_CONFIG_PATH", tmp_path / "claude_desktop_config.json")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Tests start without the Linux env settings and see the macOS code path, on any OS."""
    from icloud_mail_mcp import credentials
    monkeypatch.delenv("ICLOUD_MAIL_PASSWORD", raising=False)
    monkeypatch.delenv("ICLOUD_MAIL_ACCOUNT", raising=False)
    monkeypatch.setattr(credentials, "MACOS", True)
