import dataclasses
import os

import pytest

from icloud_mail_mcp.settings import (
    STARTER_CONFIG,
    FolderPolicy,
    Settings,
    SettingsError,
    load_settings,
)


def write(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text)
    return p


def test_defaults_applied(tmp_path):
    s = load_settings(write(tmp_path, 'account = "a@icloud.com"\n'))
    assert s.account == "a@icloud.com"
    assert s.folders.allow == frozenset()
    assert s.folders.deny == frozenset()
    assert s.limits.max_results == 25
    assert s.limits.max_body_chars == 20000


def test_allow_empty_means_all():
    assert FolderPolicy(frozenset(), frozenset()).allows("Anything")


def test_deny_wins():
    p = FolderPolicy(frozenset({"Work"}), frozenset({"Work"}))
    assert not p.allows("Work")


def test_allow_restricts():
    p = FolderPolicy(frozenset({"INBOX"}), frozenset())
    assert p.allows("INBOX")
    assert not p.allows("Sent Messages")


def test_inbox_case_insensitive():
    assert not FolderPolicy(frozenset(), frozenset({"inbox"})).allows("INBOX")
    assert FolderPolicy(frozenset({"Inbox"}), frozenset()).allows("INBOX")


def test_other_folders_case_sensitive():
    assert FolderPolicy(frozenset(), frozenset({"work"})).allows("Work")


def test_load_returns_frozen_settings(tmp_path):
    s = load_settings(write(tmp_path, 'account = "a@icloud.com"\n'))
    assert isinstance(s, Settings)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.account = "x"


def test_full_file(tmp_path):
    s = load_settings(write(tmp_path, '''
account = "a@icloud.com"
[folders]
allow = ["INBOX"]
deny = ["Junk"]
[limits]
max_results = 10
max_body_chars = 500
'''))
    assert s.folders.allow == frozenset({"INBOX"})
    assert s.folders.deny == frozenset({"Junk"})
    assert s.limits.max_results == 10
    assert s.limits.max_body_chars == 500


def test_missing_file(tmp_path):
    with pytest.raises(SettingsError, match="icloud-mail-mcp setup"):
        load_settings(tmp_path / "nope.toml")


def test_missing_account(tmp_path):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, "[limits]\nmax_results = 5\n"))


@pytest.mark.parametrize("text", [
    'account = "a@b.c"\n[limits]\nmax_resutls = 10\n',
    'account = "a@b.c"\nextra = 1\n',
    'account = "a@b.c"\n[folders]\nalow = []\n',
])
def test_unknown_key(tmp_path, text):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, text))


@pytest.mark.parametrize("text", [
    'account = "a@b.c"\n[limits]\nmax_results = 0\n',
    'account = "a@b.c"\n[limits]\nmax_results = 10000\n',
    'account = "a@b.c"\n[limits]\nmax_body_chars = 0\n',
    'account = "a@b.c"\n[limits]\nmax_body_chars = 200001\n',
])
def test_out_of_range(tmp_path, text):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, text))


@pytest.mark.parametrize("text", [
    'account = "a@b.c"\n[folders]\ndeny = "Junk"\n',
    'account = "a@b.c"\n[folders]\ndeny = [1]\n',
    'account = "a@b.c"\n[limits]\nmax_results = true\n',
    'account = 5\n',
    'account = ""\n',
    'account = "a@b.c"\nfolders = 3\n',
])
def test_wrong_type(tmp_path, text):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, text))


def test_invalid_toml(tmp_path):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, "account = \n"))


def test_user_narrows_to_inbox(tmp_path):
    s = load_settings(write(tmp_path, 'account = "a@b.c"\n[folders]\nallow = ["INBOX"]\n'))
    assert s.folders.allows("INBOX")
    for name in ["Sent Messages", "Archive", "Drafts", "Junk"]:
        assert not s.folders.allows(name)


def test_starter_config_is_valid(tmp_path):
    s = load_settings(write(tmp_path, STARTER_CONFIG.format(account="me@icloud.com")))
    assert s.account == "me@icloud.com"
    assert s.folders.deny == frozenset({"Junk", "Deleted Messages"})


def test_attachments_default_on(tmp_path):
    assert load_settings(write(tmp_path, 'account = "a@b.c"\n')).attachments is True


def test_attachments_can_be_turned_off(tmp_path):
    s = load_settings(write(tmp_path, 'account = "a@b.c"\n[attachments]\nenabled = false\n'))
    assert s.attachments is False


@pytest.mark.parametrize("text", ['[attachments]\nenabled = "no"\n', '[attachments]\nenable = false\n'])
def test_attachments_bad_value(tmp_path, text):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, 'account = "a@b.c"\n' + text))


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_unreadable_file_is_settings_error(tmp_path):
    p = write(tmp_path, 'account = "a@b.c"\n')
    p.chmod(0)
    try:
        with pytest.raises(SettingsError):
            load_settings(p)
    finally:
        p.chmod(0o600)


def test_non_utf8_file_is_settings_error(tmp_path):
    p = tmp_path / "config.toml"
    p.write_bytes(b'account = "\xff"\n')
    with pytest.raises(SettingsError):
        load_settings(p)


def test_account_from_env_without_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ICLOUD_MAIL_ACCOUNT", "me@icloud.com")
    s = load_settings(tmp_path / "missing.toml")
    assert s.account == "me@icloud.com"
    assert s.folders.deny == frozenset({"Junk", "Deleted Messages"})  # same defaults as setup writes
    assert s.limits.max_results == 25 and s.attachments is True


def test_config_file_wins_over_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ICLOUD_MAIL_ACCOUNT", "env@icloud.com")
    s = load_settings(write(tmp_path, 'account = "file@icloud.com"\n'))
    assert s.account == "file@icloud.com"


def test_env_account_is_not_parsed_as_toml(tmp_path, monkeypatch):
    # Would be valid TOML that raises max_results if it were pasted into the starter config.
    monkeypatch.setenv("ICLOUD_MAIL_ACCOUNT", 'x"\n[limits]\nmax_results = 200\n#')
    with pytest.raises(SettingsError, match="plain email address"):
        load_settings(tmp_path / "missing.toml")


def test_no_file_error_mentions_linux(tmp_path):
    with pytest.raises(SettingsError, match="ICLOUD_MAIL_ACCOUNT"):
        load_settings(tmp_path / "missing.toml")


def test_no_file_no_env_still_fails(tmp_path):
    with pytest.raises(SettingsError, match="No config file"):
        load_settings(tmp_path / "missing.toml")
