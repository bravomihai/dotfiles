"""Who may sign updates: ~/.config/dotfiles/allowed_signers, built once from this machine's own key.

The list never comes from the repository, so no commit can add a signer. The first install writes it
from `git config --global user.signingkey` (an SSH public key, a path to one, or a private key with a
.pub beside it). Without a signing key auto-sync stays off. Add more keys to the file by hand.
"""
import os
from pathlib import Path
import subprocess

TYPES = ("ssh-", "ecdsa-", "sk-ssh-", "sk-ecdsa-")
HINT = ("Auto-sync stays off: no SSH signing key in your Git config. Set one, then run ./install.sh again:\n"
        "  git config --global gpg.format ssh\n"
        "  git config --global user.signingkey ~/.ssh/id_ed25519.pub")


def path(env=None):
    env = os.environ if env is None else env
    config = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME", "~")).expanduser() / ".config")
    return config / "dotfiles/allowed_signers"


def git_config(key):
    proc = subprocess.run(["git", "config", "--global", "--get", key], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def public_key(value):
    """The `type base64` public key a user.signingkey value names, or None."""
    value = value.strip()
    if value.startswith("key::"):
        value = value[5:].strip()
    if not value:
        return None
    if not value.startswith(TYPES):
        candidate = Path(value).expanduser()
        if candidate.suffix != ".pub":
            candidate = candidate.with_name(candidate.name + ".pub")
        try:
            value = candidate.read_text().strip()
        except (OSError, ValueError):
            return None
    fields = value.split()
    if len(fields) < 2 or not fields[0].startswith(TYPES):
        return None
    return f"{fields[0]} {fields[1]}"


def machine_key():
    # Git signs with OpenPGP unless told otherwise; only SSH signatures can be checked against this list.
    if git_config("gpg.format") != "ssh":
        return None
    return public_key(git_config("user.signingkey"))


def line(key):
    return f'* namespaces="git" {key}\n'


def ensure(target=None):
    """Write the signer list once. Returns the file, or None when this machine has no signing key."""
    target = target or path()
    if target.is_file():
        return target
    key = machine_key()
    if not key:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x") as stream:
        stream.write("# Keys whose signed commits auto-sync may apply. Written once by ./install.sh; edit freely.\n")
        stream.write(line(key))
    return target
