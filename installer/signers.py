"""Who may sign updates: ~/.config/dotfiles/allowed_signers, the one source of trust for install and sync.

The installer creates it empty (only comments) when it is missing and never touches it again: the keys
are the user's to add. It never comes from the repository, so no commit can add a signer. The timer runs
independently of the signer list. Each invocation checks trust before fetching.
"""
import base64
import binascii
import os
from pathlib import Path

TYPES = ("ssh-", "ecdsa-", "sk-ssh-", "sk-ecdsa-")


def path(env=None):
    env = os.environ if env is None else env
    config = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME", "~")).expanduser() / ".config")
    return config / "dotfiles/allowed_signers"


def line(key):
    return f'* namespaces="git" {key}\n'


HEADER = """\
# Trusted signers for this machine's dotfiles auto-sync.
#
# Auto-sync only installs commits signed by one of the keys listed here. The installer never adds a key.
# Each sync attempt fails until you add a trusted key.
#
# One line per key: who (* for anyone), the namespace, then the public key as in its .pub file:
#   * namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... you@laptop
#
# Your public key is the .pub file next to the SSH key you sign commits with, for example
# `cat ~/.ssh/id_ed25519.pub`, or `git config --global user.signingkey` on the machine you commit from.
# A key kept in 1Password: open the SSH key item and copy its public key.
# The next scheduled run picks up changes to this file automatically.
"""

def create(target=None):
    """Create the list with only the comment header when it is missing; never touch an existing one."""
    target = target or path()
    if target.exists() or target.is_symlink():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x") as stream:
        stream.write(HEADER)
    return True


def keys(target=None):
    """The valid public keys in the signer list; empty when it is missing or holds none.

    A line is `principals [options] keytype base64 [comment]`, as git and ssh-keygen read it."""
    target = target or path()
    try:
        text = target.read_text()
    except (OSError, ValueError):
        return []
    found = []
    for raw in text.splitlines():
        fields = raw.split()
        if not fields or fields[0].startswith("#"):
            continue
        for i, field in enumerate(fields[1:-1], 1):
            if field.startswith(TYPES):
                try:
                    base64.b64decode(fields[i + 1], validate=True)
                except (binascii.Error, ValueError):
                    break
                found.append(f"{field} {fields[i + 1]}")
                break
    return found


def trusted(target=None):
    return bool(keys(target))


def hint(target=None):
    """How to allow signed updates on the next run."""
    target = target or path()
    state = "has no valid key" if target.exists() else "doesn't exist"
    return (f"Auto-sync needs a trusted key: {target} {state}. Add the public key that signs your commits,\n"
            "one line per key as in its .pub file. The next run reads this file automatically.\n"
            f"  {line('ssh-ed25519 AAAA…').strip()}")
