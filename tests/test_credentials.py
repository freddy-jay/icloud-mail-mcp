import json
import subprocess

import pytest

from icloud_mail_mcp import credentials
from icloud_mail_mcp.credentials import CredentialError, get_password, run_setup, store_password


class FakeRun:
    def __init__(self, returncode=0, stdout=""):
        self.calls = []
        self.returncode = returncode
        self.stdout = stdout

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.returncode and kwargs.get("check"):
            raise subprocess.CalledProcessError(self.returncode, args)
        return subprocess.CompletedProcess(args, self.returncode, self.stdout, "")


@pytest.fixture
def fake_run(monkeypatch):
    fake = FakeRun(stdout="pw\n")
    monkeypatch.setattr(credentials.subprocess, "run", fake)
    return fake


def test_read_command_shape(fake_run):
    get_password("me@icloud.com")
    args, _ = fake_run.calls[0]
    assert args == ["security", "find-generic-password", "-s", "icloud-mail-mcp", "-a", "me@icloud.com", "-w"]


def test_trailing_newline_stripped(fake_run):
    assert get_password("me@icloud.com") == "pw"


def test_missing_item(monkeypatch):
    monkeypatch.setattr(credentials.subprocess, "run", FakeRun(returncode=44))
    with pytest.raises(CredentialError, match="icloud-mail-mcp setup"):
        get_password("me@icloud.com")


def test_password_not_in_argv(fake_run):
    store_password("me@icloud.com", "s3cret-pw")
    args, kwargs = fake_run.calls[0]
    assert "s3cret-pw" not in " ".join(args)
    assert args[:2] == ["security", "add-generic-password"]
    assert args[-1] == "-w"
    assert kwargs["input"] == "s3cret-pw\ns3cret-pw\n"


def test_password_not_in_error(monkeypatch):
    monkeypatch.setattr(credentials.subprocess, "run", FakeRun(returncode=1))
    with pytest.raises(CredentialError) as e:
        store_password("me@icloud.com", "s3cret-pw")
    assert "s3cret-pw" not in str(e.value)
    assert e.value.__cause__ is None


def test_no_shell(fake_run):
    get_password("a@b.c")
    store_password("a@b.c", "x")
    for args, kwargs in fake_run.calls:
        assert isinstance(args, list)
        assert kwargs.get("shell") is not True


def test_setup_writes_config_once(monkeypatch, tmp_path, fake_run):
    cfg = tmp_path / "sub" / "config.toml"
    monkeypatch.setattr(credentials, "DEFAULT_CONFIG_PATH", cfg)
    monkeypatch.setattr("builtins.input", lambda _: "me@icloud.com")
    monkeypatch.setattr(credentials.getpass, "getpass", lambda _: "pw")
    run_setup()
    assert 'account = "me@icloud.com"' in cfg.read_text()
    assert cfg.stat().st_mode & 0o777 == 0o600
    assert cfg.parent.stat().st_mode & 0o777 == 0o700
    cfg.write_text("custom")
    run_setup()
    assert cfg.read_text() == "custom"


def test_setup_rejects_empty_password(monkeypatch, tmp_path, fake_run):
    monkeypatch.setattr(credentials, "DEFAULT_CONFIG_PATH", tmp_path / "c.toml")
    monkeypatch.setattr("builtins.input", lambda _: "me@icloud.com")
    monkeypatch.setattr(credentials.getpass, "getpass", lambda _: "")
    with pytest.raises(SystemExit):
        run_setup()
    assert fake_run.calls == []


def test_store_detaches_from_terminal(fake_run):
    # With a terminal attached, security prompts on /dev/tty and ignores stdin.
    store_password("a@b.c", "x")
    _, kwargs = fake_run.calls[0]
    assert kwargs.get("start_new_session") is True


def test_setup_offers_claude_registration(monkeypatch, tmp_path, fake_run):
    from icloud_mail_mcp import desktop_config
    monkeypatch.setattr(credentials, "DEFAULT_CONFIG_PATH", tmp_path / "c.toml")
    monkeypatch.setenv("UV", "/x/uv")
    answers = iter(["me@icloud.com", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(credentials.getpass, "getpass", lambda _: "pw")
    run_setup()
    data = json.loads(desktop_config.CLAUDE_CONFIG_PATH.read_text())
    assert data["mcpServers"]["icloud-mail"]["command"] == "/x/uv"


def test_setup_registration_declined(monkeypatch, tmp_path, fake_run):
    from icloud_mail_mcp import desktop_config
    monkeypatch.setattr(credentials, "DEFAULT_CONFIG_PATH", tmp_path / "c.toml")
    answers = iter(["me@icloud.com", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(credentials.getpass, "getpass", lambda _: "pw")
    run_setup()
    assert not desktop_config.CLAUDE_CONFIG_PATH.exists()


def test_password_from_env(monkeypatch, fake_run):
    monkeypatch.setenv("ICLOUD_MAIL_PASSWORD", "env-pw")
    assert get_password("me@icloud.com") == "env-pw"
    assert fake_run.calls == []  # Keychain not touched


def test_empty_env_password_ignored(monkeypatch, fake_run):
    monkeypatch.setenv("ICLOUD_MAIL_PASSWORD", "")
    assert get_password("me@icloud.com") == "pw"


def test_no_password_off_macos(monkeypatch, fake_run):
    monkeypatch.setattr(credentials, "MACOS", False)
    with pytest.raises(CredentialError, match="ICLOUD_MAIL_PASSWORD"):
        get_password("me@icloud.com")
    assert fake_run.calls == []


def test_setup_off_macos_explains_env(monkeypatch, tmp_path, fake_run):
    monkeypatch.setattr(credentials, "MACOS", False)
    monkeypatch.setattr(credentials, "DEFAULT_CONFIG_PATH", tmp_path / "c.toml")
    with pytest.raises(SystemExit) as e:
        run_setup()
    assert "ICLOUD_MAIL_ACCOUNT" in str(e.value) and "ICLOUD_MAIL_PASSWORD" in str(e.value)
    assert fake_run.calls == []
    assert not (tmp_path / "c.toml").exists()
