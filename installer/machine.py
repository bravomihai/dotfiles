"""~/.config/dotfiles/config.toml: this machine's own choices, kept outside the repository.

The installer writes it (nobody has to create it first) and every run reads the profile from it,
so a commit can never move a machine to another profile or point auto-sync elsewhere.

    profile = "my-workstation"

    [autosync]
    enabled = true
    remote = "origin"
    branch = "stable"   # the branch CI fast-forwards to main once a commit passed
    notify = ""   # optional ntfy topic URL for phone notifications
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib

from catalog import NAME, ROOT

AUTOSYNC = {"enabled": True, "remote": "origin", "branch": "stable", "notify": ""}
REF = r"[A-Za-z0-9][A-Za-z0-9._/-]*"


def path(env=None):
    env = os.environ if env is None else env
    config = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME", "~")).expanduser() / ".config")
    return config / "dotfiles/config.toml"


def checkout_defaults(repo=ROOT):
    """Auto-sync follows what the checkout tracks now: its upstream remote and branch.
    A checkout that tracks nothing gets stable, the branch only tested commits reach."""
    def git(*args):
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    remote, _, branch = upstream.partition("/")
    return {"remote": remote or "origin", "branch": branch or AUTOSYNC["branch"]}


def load(env=None, repo=None):
    """The saved choices, with defaults for anything missing. Invalid values fail loudly.
    With repo, a missing remote or branch follows that checkout instead of origin/main."""
    target = path(env)
    data = tomllib.loads(target.read_text()) if target.is_file() else {}
    unknown = set(data) - {"profile", "autosync"} or set(data.get("autosync", {})) - AUTOSYNC.keys()
    if unknown:
        raise ValueError(f"{target}: unknown keys {sorted(unknown)}")
    profile = data.get("profile")
    if profile is not None and not (isinstance(profile, str) and re.fullmatch(NAME, profile)):
        raise ValueError(f"{target}: invalid profile")
    saved = data.get("autosync", {})
    found = checkout_defaults(repo) if repo and not {"remote", "branch"} <= saved.keys() else {}
    autosync = {**AUTOSYNC, **found, **saved}
    if not isinstance(autosync["enabled"], bool) or not isinstance(autosync["notify"], str):
        raise ValueError(f"{target}: invalid [autosync] values")
    for key in ("remote", "branch"):
        if not (isinstance(autosync[key], str) and re.fullmatch(REF, autosync[key])) or ".." in autosync[key]:
            raise ValueError(f"{target}: invalid autosync {key}")
    return {"profile": profile, "autosync": autosync, "saved": target.is_file()}


def render(config):
    lines = ["# This machine's dotfiles choices. Written by ./install.sh; edit freely, the repository never changes it.",
             "# --profile NAME switches the profile."]
    if config.get("profile"):
        lines.append(f"profile = {json.dumps(config['profile'])}")
    lines += ["", "[autosync]"]
    for key, value in config["autosync"].items():
        lines.append(f"{key} = {json.dumps(value)}")
    return "\n".join(lines) + "\n"


def save(config, env=None):
    """Write only what changed. TOML basic strings and booleans are valid JSON literals."""
    target = path(env)
    text = render(config)
    if target.is_file() and target.read_text() == text:
        return False
    if target.is_symlink():
        raise ValueError(f"Unexpected symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False) as stream:
        stream.write(text)
    os.replace(stream.name, target)
    return True
