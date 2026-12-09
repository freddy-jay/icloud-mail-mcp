import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))

import pytest


@pytest.fixture(autouse=True)
def _no_real_claude_config(tmp_path, monkeypatch):
    """No test may touch the real Claude desktop config."""
    from icloud_mail_mcp import desktop_config
    monkeypatch.setattr(desktop_config, "CLAUDE_CONFIG_PATH", tmp_path / "claude_desktop_config.json")
