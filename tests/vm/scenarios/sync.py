"""Use only synthetic commits, keys and a bare remote inside this guest."""
from pathlib import Path
import tempfile

from common import cmd, HOME, install, note, profile_home, repair, sync


def run():
    for name in ("generic", "dutchman"):
        profile_home(name, repair)
    install("bash", "nvim", "--configs-only")
    with tempfile.TemporaryDirectory() as tmp:
        updates(Path(tmp))
    note("Manual repair, trust checks, pending actions, divergence and interrupted sync verified")


def updates(tmp):
    remote = tmp / "remote.git"
    for name in ("trusted", "unknown"):
        cmd("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp / name)
    # Trust comes from this machine's own signing key, the way a user's first install sets it up.
    cmd("git", "config", "--global", "gpg.format", "ssh")
    cmd("git", "config", "--global", "user.signingkey", tmp / "trusted.pub")
    install("autosync", "--configs-only")
    signers = HOME / ".config/dotfiles/allowed_signers"
    config = (HOME / ".config/dotfiles/config.toml").read_text()
    assert 'remote = "origin"' in config and 'branch = "main"' in config, config
    assert (tmp / "trusted.pub").read_text().split()[1] in signers.read_text()
    assert not Path(".git").exists() and not Path(".allowed_signers").exists()
    cmd("git", "init", "-b", "main")
    cmd("git", "init", "--bare", "-b", "main", remote)

    def git(*args, **kwargs):
        return cmd("git", *args, echo=False, **kwargs)

    for name, value in (("user.name", "Lab"), ("user.email", "lab@example.invalid"),
                        ("gpg.format", "ssh"), ("user.signingkey", tmp / "trusted")):
        git("config", name, value)
    git("add", "-A")
    git("commit", "-S", "-m", "test: seed lab")
    git("remote", "add", "origin", remote)
    git("push", "-u", "origin", "main")
    marker = Path(".git/dotfiles-sync-pending")
    target = HOME / ".config/bash/lab"

    def update(name, signer="trusted"):
        # Write the candidate tree in a separate index to keep the tested checkout clean.
        env = {"GIT_INDEX_FILE": str(tmp / "index")}
        git("read-tree", "HEAD", env=env)
        blob = git("hash-object", "-w", "--stdin", data=name)
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},modules/bash/home/.config/bash/lab", env=env)
        tree = git("write-tree", env=env)
        sign = ["-S"] if signer else []
        tip = git("-c", f"user.signingkey={tmp / signer}", "commit-tree", tree, "-p", "HEAD",
                  *sign, "-m", "test: " + name)
        # Each candidate replaces main in the guest-only remote, the branch config.toml follows.
        git("push", "--force", "origin", f"{tip}:refs/heads/main")
        return tip

    def auto(code, message):
        text = cmd("python3", "-IB", "installer/autosync.py", expected=(code,))
        assert message in text, text

    first = git("rev-parse", "HEAD")
    for key in ("", "unknown"):
        update(key or "unsigned", key)
        auto(1, "not signed")
        assert git("rev-parse", "HEAD") == first and not target.exists() and not marker.exists()
    tip = update("approved")
    dirty = Path("dirty")
    dirty.write_text("local")
    auto(1, "uncommitted")
    assert git("rev-parse", "HEAD") == first and dirty.read_text() == "local"
    dirty.unlink()
    # An edited generated file must block unattended changes, even after fast-forward.
    options = HOME / ".config/nvim/dotfiles_options.lua"
    original = options.read_bytes()
    options.write_text("personal")
    auto(1, "Local changes")
    assert marker.read_text().strip() == tip == git("rev-parse", "HEAD")
    assert options.read_text() == "personal" and not target.exists()
    options.write_bytes(original)
    auto(0, "retry after interrupted sync")
    assert target.read_text() == "approved" and not marker.exists()
    assert sync()["pending"]["packages"]  # Config-only setup deliberately lacks development packages.
    update("accepted")
    auto(0, "Manual installation needed")
    assert target.read_text() == "accepted"
    update("divergent")
    git("commit", "-S", "--allow-empty", "-m", "test: local work")
    before = git("rev-parse", "HEAD")
    auto(1, "unpushed")
    assert git("rev-parse", "HEAD") == before
