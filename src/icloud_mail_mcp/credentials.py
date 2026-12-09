"""App-specific password in the macOS login Keychain. The password never goes through Claude."""

import getpass
import os
import subprocess
import sys

from . import desktop_config
from .settings import DEFAULT_CONFIG_PATH, SETUP_HINT, STARTER_CONFIG

SERVICE = "icloud-mail-mcp"


class CredentialError(Exception):
    pass


def get_password(account: str) -> str:
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
            capture_output=True, text=True, check=True,
        )
    except subprocess.CalledProcessError:
        raise CredentialError(f"No password in Keychain for {account}. {SETUP_HINT}") from None
    return result.stdout.rstrip("\n")


def store_password(account: str, password: str) -> None:
    # With -w as the last argument, security reads the password (twice) from stdin,
    # so it never shows up in the process list. start_new_session detaches the child
    # from the terminal; otherwise security prompts on /dev/tty and ignores stdin.
    try:
        subprocess.run(
            ["security", "add-generic-password", "-U", "-s", SERVICE, "-a", account, "-w"],
            input=f"{password}\n{password}\n", capture_output=True, text=True, check=True,
            start_new_session=True,
        )
    except subprocess.CalledProcessError:
        raise CredentialError("Could not store the password in Keychain.") from None


def run_setup() -> None:
    """Interactive setup. The user runs this in a terminal, never Claude."""
    account = input("iCloud mail address: ").strip()
    password = getpass.getpass("App-specific password (input hidden): ").strip()
    if not account or not password:
        sys.exit("Address and password are both required.")
    store_password(account, password)
    print("Password stored in Keychain.")

    config = DEFAULT_CONFIG_PATH
    if config.exists():
        print(f"Config already exists, left unchanged: {config}")
    else:
        config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(config.parent, 0o700)
        fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(STARTER_CONFIG.format(account=account))
        print(f"Config written: {config}")
    desktop_config.offer_registration()
