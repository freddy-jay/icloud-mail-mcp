import json
from pathlib import Path

import pytest

from icloud_mail_mcp import desktop_config
from icloud_mail_mcp.desktop_config import PROJECT_DIR, register, server_entry


def test_project_dir_is_repo_root():
    assert (PROJECT_DIR / "pyproject.toml").is_file()


def test_server_entry_uses_detected_paths(monkeypatch):
    monkeypatch.setenv("UV", "/some/bin/uv")
    assert server_entry() == {
        "command": "/some/bin/uv",
        "args": ["--directory", str(PROJECT_DIR), "run", "--offline", "icloud-mail-mcp"],
    }


def test_server_entry_falls_back_to_path_lookup(monkeypatch):
    monkeypatch.delenv("UV", raising=False)
    monkeypatch.setattr(desktop_config.shutil, "which", lambda name: "/found/uv")
    assert server_entry()["command"] == "/found/uv"


def test_server_entry_without_uv(monkeypatch):
    monkeypatch.delenv("UV", raising=False)
    monkeypatch.setattr(desktop_config.shutil, "which", lambda name: None)
    assert server_entry() is None


ENTRY = {"command": "/u", "args": ["x"]}


def test_register_new_file(tmp_path):
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    assert "added" in register(cfg, ENTRY)
    assert json.loads(cfg.read_text()) == {"mcpServers": {"icloud-mail": ENTRY}}


def test_register_keeps_other_settings_and_backs_up(tmp_path):
    cfg = tmp_path / "claude_desktop_config.json"
    original = {"preferences": {"a": 1}, "mcpServers": {"other": {"command": "o"}}}
    cfg.write_text(json.dumps(original))
    register(cfg, ENTRY)
    data = json.loads(cfg.read_text())
    assert data["preferences"] == {"a": 1}
    assert data["mcpServers"] == {"other": {"command": "o"}, "icloud-mail": ENTRY}
    assert json.loads(Path(str(cfg) + ".bak").read_text()) == original


def test_register_already_present(tmp_path):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text(json.dumps({"mcpServers": {"icloud-mail": ENTRY}}))
    assert "already" in register(cfg, ENTRY)
    assert not Path(str(cfg) + ".bak").exists()


def test_register_refuses_invalid_json(tmp_path):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text("{not json")
    with pytest.raises(ValueError):
        register(cfg, ENTRY)
    assert cfg.read_text() == "{not json"


@pytest.mark.parametrize("value", [None, [], "x"])
def test_register_refuses_bad_mcpservers(tmp_path, value):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text(json.dumps({"mcpServers": value}))
    with pytest.raises(ValueError):
        register(cfg, ENTRY)


def test_register_failed_write_keeps_original(tmp_path, monkeypatch):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text('{"preferences": {"a": 1}}')

    def boom(*a):
        raise OSError("disk full")
    monkeypatch.setattr(desktop_config.os, "replace", boom)
    with pytest.raises(OSError):
        register(cfg, ENTRY)
    assert cfg.read_text() == '{"preferences": {"a": 1}}'
    assert sorted(p.name for p in tmp_path.iterdir()) == ["claude_desktop_config.json", "claude_desktop_config.json.bak"]


def test_first_backup_is_kept(tmp_path):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text('{"first": true}')
    register(cfg, ENTRY)
    register(cfg, {"command": "/other", "args": []})
    assert json.loads(Path(str(cfg) + ".bak").read_text()) == {"first": True}


@pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
def test_offer_registration_interrupted(monkeypatch, capsys, error):
    monkeypatch.setenv("UV", "/x/uv")

    def raise_(_):
        raise error
    monkeypatch.setattr("builtins.input", raise_)
    desktop_config.offer_registration()
    assert "Skipped" in capsys.readouterr().out
    assert not desktop_config.CLAUDE_CONFIG_PATH.exists()
